"""Clean synthetic installations only. Do not touch the current desktop or registry."""
import base64
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import subprocess
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from classcue.desktop import uninstall as u
from classcue.desktop import install_receipt
from classcue.updates.security import digest, sign


def put(path, data=b"test"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def install(tmp_path, monkeypatch):
    root = tmp_path / "安装 样例"
    key = Ed25519PrivateKey.generate()
    private = base64.b64encode(key.private_bytes_raw()).decode()
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    monkeypatch.setattr(u, "OFFICIAL_KEY", public)
    cfg = json.dumps({"repository": u.REPOSITORY, "public_key": public, "data_schema": 1})
    put(root / "release_config.json", cfg.encode())
    shipped = ["release_config.json", "pyproject.toml", "uv.lock", "scripts/desktop_launcher.vbs",
               "frontend/dist/index.html"]
    for name in shipped[1:]:
        put(root / name)
    icon = Path(__file__).resolve().parents[1] / "assets/desktop.ico"
    put(root / "assets/desktop.ico", icon.read_bytes()); shipped.append("assets/desktop.ico")
    hashes = {name: digest(root / name) for name in shipped}
    marker = sign({"schema": 1, "version": "1.2.0", "repository": u.REPOSITORY,
                   "data_schema": 1, "files": hashes}, private)
    put(root / u.MARKER, json.dumps(marker).encode())
    monkeypatch.delenv("CLASSROOM_DATA_ROOT", raising=False)
    return root


def test_tracks_owned_files_not_neighbors_and_protects_moved_video(install, tmp_path):
    root = install
    lib = root / "data/library"
    vid = put(lib / "videos" / sha256(b"test").hexdigest() / "course.mp4")
    original = put(tmp_path / "original.mp4")
    outside = put(vid.parent / "同目录未登记的视频.mp4")
    manual = put(lib / "videos/我的历史课件.mp4", b"my archive")
    wrong = put(lib / "videos" / ("e" * 64) / "我的另一份.mp4", b"not managed")
    nested = put(vid.parent / "其他子目录" / "个人.mp4")
    screenshot = put(lib / "question-captures" / ("b" * 32 + ".image"))
    slide = put(lib / "slides" / ("c" * 64) / "generation-xyz/known.jpg")
    (lib / "project.db").touch()
    with sqlite3.connect(lib / "project.db") as db:
        db.execute("CREATE TABLE videos(video_path,content_hash)")
        db.executemany("INSERT INTO videos VALUES(?,?)", [(str(p), digest(p)) for p in (vid, original, manual, wrong, nested)])
        db.execute("CREATE TABLE question_captures(id,image_hash)")
        db.execute("INSERT INTO question_captures VALUES(?,?)", ("b"*32, digest(screenshot)))
        db.execute("CREATE TABLE video_slides(image_path,image_hash)")
        db.execute("INSERT INTO video_slides VALUES(?,?)",
                   (slide.relative_to(lib/"slides").as_posix(), digest(slide)))
    put(root / "data/asr_storage.json", json.dumps({"log_dir": str(tmp_path/"my logs")}).encode())
    put(root / ".runtime/course_tools_auth.json")
    put(root / "notes.txt")
    put(root / ".venv/pyvenv.cfg")
    put(root / ".venv/private.md")
    put(root / ".runtime/updates/staging" / ("a"*32) / "private.md")
    result = u.build_plan(root)
    files = set(result["files"])
    assert {vid.relative_to(root).as_posix(), screenshot.relative_to(root).as_posix(),
            slide.relative_to(root).as_posix(), ".runtime/course_tools_auth.json", "data/library/project.db"} <= files
    assert outside.relative_to(root).as_posix() not in files and str(original) not in files
    preserve = {p.relative_to(root).as_posix() for p in (manual, wrong, nested)}
    assert preserve <= set(result["retained"]) and preserve.isdisjoint(files)
    assert "notes.txt" not in files and not any(x.startswith(".venv/") for x in files)
    assert result["trees"] == [] and str(tmp_path / "my logs") in result["external"]


def test_setup_proves_registration_files_instead_of_executing_them(install):
    with pytest.raises(ValueError, match="旧版 Setup"):
        u.build_plan(install, "1.0.0")
    a,b = (put(install / n) for n in ("unins000.exe", "unins000.dat"))
    data=put(install/"data/desktop_settings.json")
    put(install/u.SETUP_RECORD,b"malformed proof")
    with pytest.raises(ValueError,match="安装回执无效"):
        u.build_plan(install,"1.0.0",include_data=False)
    assert a.is_file() and b.is_file() and data.is_file()
    put(install / u.SETUP_RECORD, f"{digest(a)}\r\n{digest(b)}".encode())
    assert u.build_plan(install, "1.0.0")["files"]["unins000.dat"] == digest(b)
    a.write_bytes(b"new owner")
    with pytest.raises(ValueError, match="已改变"):
        u.build_plan(install, "1.0.0")


def test_untracked_or_replaced_at_receipt_path_is_preserved(install):
    known = put(install / ".runtime/venv/known.py")
    replaced = put(install / ".runtime/venv/replaced.py")
    install_receipt.capture(install, [".runtime/venv"])
    replaced.write_text("different")
    put(install / ".runtime/venv/user.txt")
    result = u.build_plan(install)
    assert known.relative_to(install).as_posix() in result["files"]
    assert ".runtime/venv/replaced.py" not in result["files"]
    assert ".runtime/venv/user.txt" not in result["files"]
    assert ".runtime/venv" not in result["trees"]


def test_workspace_tamper_and_link_fail_closed(install, tmp_path):
    (install / ".git").mkdir()
    with pytest.raises(ValueError, match="源码工作区"):
        u.build_plan(install)
    (install / ".git").rmdir()
    put(install / "uv.lock", b"modified")
    with pytest.raises(ValueError, match="已改动"):
        u.build_plan(install)
    put(install / "uv.lock")
    external = tmp_path / "other"
    external.mkdir()
    symlink = install / "data"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(symlink), str(external)], check=True, capture_output=True)
    else:
        symlink.symlink_to(external, target_is_directory=True)
    with pytest.raises(ValueError, match="联接"):
        u.build_plan(install)
    assert external.is_dir()


@pytest.mark.skipif(os.name != "nt", reason="Win32 handle and junction semantics")
def test_windows_worker_compiles_protects_foreign_and_is_idempotent(tmp_path):
    helper = Path(__file__).resolve().parents[1] / "scripts/uninstall_entries.cs"
    fixture = tmp_path / "owned"
    fixture.mkdir()
    put(fixture / "owned.dat")
    put(fixture / "user.txt")
    other = put(tmp_path / "outside/keep.txt")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(fixture / "alias"), str(other.parent)],
                   check=True, capture_output=True)
    code = """
$ErrorActionPreference = 'Stop'
Add-Type -Path $env:CLASSCUE_HELPER
$root=$env:CLASSCUE_FIXTURE
$p=[ClassCueEntries]::PathIn($root,'owned.dat')
$id=[ClassCueEntries]::FileId($p)
[ClassCueEntries]::Verified($p,([ClassCueEntries]::Hash($p)),$id,$true)
[ClassCueEntries]::Verified($p,'',$id,$true)
$data = Join-Path $root 'user.txt'
$recorded = [ClassCueEntries]::Hash($data)
$dataId = [ClassCueEntries]::FileId($data)
[IO.File]::WriteAllText($data,'user changed after preview')
if ([ClassCueEntries]::UserFile($data,$recorded,$dataId,$true)) { throw 'Modified data not preserved' }
$refused=$false
try { [ClassCueEntries]::Visit([ClassCueEntries]::PathIn($root,'alias/keep.txt'),'',$false,$false,$true) }
catch { $refused=$true }
if (!$refused) { throw 'Followed a junction' }
$private = [IO.Directory]::CreateDirectory((Join-Path $root 'private')).FullName
[IO.File]::WriteAllText((Join-Path $private 'cache'),'x')
[IO.File]::WriteAllText((Join-Path $private 'rotated'),'old')
$items=[ClassCueEntries]::Snapshot($private,[ClassCueEntries]::FileId($private))
[IO.File]::Move((Join-Path $private 'rotated'),(Join-Path $private 'old-rotated'))
[IO.File]::WriteAllText((Join-Path $private 'rotated'),'new owner')
[IO.File]::WriteAllText((Join-Path $private 'placed-after-preview'),'keep')
foreach($x in $items) {
    $p=if ($x.Name) { [ClassCueEntries]::PathIn($private,$x.Name) } else { $private }
    [ClassCueEntries]::MemberAt($p,$x.Id,$x.Directory,$true)
}
if ([IO.File]::ReadAllText((Join-Path $private 'rotated')) -ne 'new owner') { throw 'Removed a replacement' }
if ([IO.File]::Exists((Join-Path $private 'cache')) -or ![IO.File]::Exists((Join-Path $private 'placed-after-preview'))) { throw "Inventory expanded or owned file not cleaned" }
[ClassCueEntries]::Visit($root,'',$false,$true,$true)
"""
    env = {**os.environ, "CLASSCUE_HELPER": str(helper), "CLASSCUE_FIXTURE": str(fixture)}
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", code],
                            env=env, timeout=45, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert not (fixture/"owned.dat").exists()
    assert (fixture/"user.txt").read_bytes() == b"user changed after preview" and other.read_bytes() == b"test"

def assert_retry_busy(stage,marker):
    receipt=stage/"pending.bin"
    before, pending = receipt.read_bytes(), marker.read_bytes()
    retry=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-STA","-ExecutionPolicy","Bypass",
                          "-File",str(stage/"uninstall_worker.ps1"),"0","-QuietResult"],
                         cwd=stage.parent,capture_output=True,timeout=25)
    assert retry.returncode==3, retry.stderr
    assert receipt.read_bytes()==before and marker.read_bytes()==pending
    assert (stage/"Retry.cmd").is_file()


@pytest.mark.skipif(os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true"
                    or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted",
                    reason="isolated Windows GitHub-hosted runner only; never a user's desktop")
@pytest.mark.parametrize("channel", ["zip", "setup"])
def test_packaged_worker_exits_after_host_and_preserves_neighbor_files(tmp_path, install, channel, capsys):
    import shutil
    import sys
    import time
    root = install
    if channel == "setup":
        root = _install_windows_fixture(tmp_path, install)
    else:
        # Actual ZIP round trip with a signed synthetic payload, not the
        # separate release-tag job's production build/signing secrets.
        import zipfile
        archive = tmp_path / "classcue-fixture.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for entry in install.rglob("*"):
                if entry.is_file():
                    bundle.write(entry, entry.relative_to(install).as_posix())
        root = tmp_path / "便携版 解压"
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(root)
    from classcue.video_store import VideoStore
    library = root / "data/library/project.db"
    library.parent.mkdir(parents=True)
    store = VideoStore(library)
    with store.connect() as cn:
        assert cn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert cn.execute("SELECT count(*) FROM videos").fetchone()[0] == 0
    (root / ".runtime").mkdir(exist_ok=True)
    profile = install_receipt.desktop_profile(root)
    cache = put(profile / "EBWebView/Default/Cache/data")
    (library.parent / ".project.db.backend.lock").touch()
    def links():
        command = ("$s=New-Object -ComObject WScript.Shell; "
                   "@((Join-Path $s.SpecialFolders.Item('Desktop') 'ClassCue-AI.lnk'),"
                   "(Join-Path $s.SpecialFolders.Item('Programs') 'ClassCue-AI/ClassCue-AI.lnk'))"
                   " | ForEach-Object { Test-Path -LiteralPath $_ }")
        return subprocess.check_output(["powershell.exe","-NoProfile","-Command",command], text=True).split()
    if channel == "setup":
        assert links() == ["True", "True"]
    owned = root / "scripts/desktop_launcher.vbs"
    personal = put(root / "scripts/my export.txt")
    stage = tmp_path / "ClassCue-Uninstall-fixture"
    stage.mkdir()
    for name in ("uninstall_worker.ps1", "uninstall_entries.cs"):
        shutil.copyfile(Path(__file__).resolve().parents[1] / "scripts" / name, stage / name)
    marker = root / u.PENDING
    version = u.setup_install(root)
    assert version == ("1.2.0" if channel == "setup" else None)
    plan = u.build_plan(root, version)
    encoded = (json.dumps(plan, ensure_ascii=True) + "\n").encode("ascii")

    # This disposable stand-in models a desktop with files open until it exits.
    host = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.readline()"], stdin=subprocess.PIPE)
    try:
        helper = subprocess.Popen(["powershell.exe", "-NoLogo", "-NoProfile", "-STA", "-ExecutionPolicy",
                               "Bypass", "-File", str(stage / "uninstall_worker.ps1"), str(host.pid), "-QuietResult"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  cwd=tmp_path)
    except BaseException:
        host.terminate(); host.wait(timeout=10)
        raise

    def wait(check, secs=45):
        until = time.monotonic() + secs
        while not check():
            if helper.poll() is not None:
                pytest.fail(f"helper exited {helper.returncode}: {helper.stderr.read()[-1200:]!r}")
            if time.monotonic() >= until:
                helper.terminate(); helper.wait(timeout=10)
                pytest.fail(f"timed out waiting for Windows helper: {helper.stderr.read()[-1400:]!r}")
            time.sleep(.1)
    try:
        helper.stdin.write(encoded); helper.stdin.flush()
        wait((stage/"ready").exists)
        at_confirmation = put(profile / "placed-at-native-confirmation.txt")
        marker.write_text(stage.name, encoding="ascii")
        helper.stdin.write(encoded + b"CONFIRM\n"); helper.stdin.close()
        wait((stage/"armed").exists)
        assert_retry_busy(stage, marker)
        assert owned.is_file() and personal.is_file() and library.is_file() and cache.is_file()
        late = put(profile / "placed-after-confirmation.txt")  # must not enlarge the deletion plan
        host.stdin.close(); host.wait(timeout=5)
        wait(lambda: not marker.exists())
        assert not owned.exists() and personal.read_bytes() == b"test"
        assert not library.exists() and not cache.exists() and late.is_file() and at_confirmation.is_file()
        # Hosted runners may be in a non-visible Windows desktop. Only the
        # post-result notice is suppressed; no confirmation is auto-clicked.
        assert helper.wait(timeout=12) == 0, helper.stderr.read()
        assert not stage.exists()
        if channel == "setup":
            import winreg
            assert links() == ["False", "False"]
            with pytest.raises(FileNotFoundError):
                winreg.OpenKey(winreg.HKEY_CURRENT_USER, u.REGKEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
            assert not (root / "unins000.exe").exists() and not (root / u.SETUP_RECORD).exists()
        with capsys.disabled():
            print(f"ClassCue Windows uninstall verified: {channel} (database, profile, post-confirmation neighbor)")
    finally:
        for process in (host, helper):
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


def test_only_app_allocated_webview_profile_can_be_removed(install):
    runtime = install / ".runtime"
    runtime.mkdir()
    profile = install_receipt.desktop_profile(install)
    assert profile.parent == runtime / "webview" and "profile-" in profile.name
    assert install_receipt.desktop_profile(install) == profile
    put(profile / "browser-profile-data")
    put(profile.parent / "foreign-note")
    plan = u.build_plan(install)
    assert profile.relative_to(install).as_posix() in plan["trees"]
    assert ".runtime/webview" not in plan["trees"]
    assert ".runtime/webview/foreign-note" not in plan["files"]


def test_preexisting_webview_is_not_retroactively_claimed(install):
    old = install / ".runtime/webview"
    put(old / "unrelated")
    assert install_receipt.desktop_profile(install) == old
    plan = u.build_plan(install)
    assert ".runtime/webview" in plan["retained"]
    assert ".runtime/webview" not in plan["trees"]


def test_custom_data_inside_install_directory_is_still_preserved(install):
    custom = install / "my-library"
    put(custom / "private")
    put(install / "data/asr_storage.json", json.dumps({"application_data_root": str(custom)}).encode())
    plan = u.build_plan(install)
    assert str(custom) in plan["external"]
    assert not any(name.startswith("my-library") for name in plan["files"])


def test_missing_or_modified_marker_cannot_enable_uninstall(install):
    raw = json.loads((install / u.MARKER).read_bytes())
    raw["payload"]["version"] = "8.0.0"
    (install / u.MARKER).write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="签名"):
        u.build_plan(install)


def _install_windows_fixture(tmp_path, payload):
    """Build the actual .iss on a disposable GitHub-hosted Windows user; no
    production signing keys, publisher action, tag or Release is involved."""
    import hashlib
    from urllib.request import urlopen
    import shutil
    import winreg

    try:
        h = winreg.OpenKey(winreg.HKEY_CURRENT_USER, u.REGKEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except FileNotFoundError:
        pass
    else:
        winreg.CloseKey(h)
        pytest.skip("not a clean disposable Windows user")
    compiler = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Inno Setup 6/ISCC.exe"
    if not compiler.is_file():
        compiler = tmp_path / "compiler/ISCC.exe"
        installer = tmp_path / "innosetup-6.7.4.exe"
        with urlopen("https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe",
                     timeout=40) as response, installer.open("xb") as target:
            shutil.copyfileobj(response, target)
        # Same compiler digest as release.yml; never execute unverified code.
        assert hashlib.sha256(installer.read_bytes()).hexdigest() == (
            "a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c")
        subprocess.run([str(installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER",
                        "/DIR=" + str(compiler.parent)], check=True, timeout=75)
    script = tmp_path / "test-setup.iss"
    source = Path(__file__).resolve().parents[1] / "release/windows-setup.iss"
    script.write_text(source.read_text(encoding="utf-8"), encoding="utf-8-sig")
    out = tmp_path / "setup-output"; out.mkdir()
    bridge = payload / "scripts/Uninstall.exe"
    args = [str(compiler), "/DAppVersion=1.2.0", "/DPayload=" + str(payload),
            *([f"/DUninstallBridgeSHA={digest(bridge)}"] if bridge.is_file() else []),
            "/DOutput=" + str(out), "/DMessages=" + str(compiler.parent / "Default.isl"), str(script)]
    subprocess.run(args, check=True, timeout=60)
    root = tmp_path / "安装后 清理"
    subprocess.run([str(out / "ClassCue-AI-1.2.0-Windows-x64-Setup.exe"), "/VERYSILENT",
                    "/SUPPRESSMSGBOXES", "/NORESTART", "/DIR=" + str(root)], check=True, timeout=60)
    return root


def test_pending_migration_preserves_recovery_journal(install):
    journal = put(install / "data/storage_migration.json", b'{"phase":"committing"}')
    with pytest.raises(ValueError, match="迁移或升级"):
        u.build_plan(install)
    assert journal.is_file()

@pytest.mark.parametrize("name", u.RECOVERY_JOURNALS)
@pytest.mark.parametrize("raw", [b'{"source":"my-video.mp4"}', b"{damaged", b'{}',
                                 b'{"completed":1}', b'{"completed":true,"pending":"undo"}'])
def test_unresolved_video_edit_blocks_full_uninstall_but_never_reads_in_advanced_retention(install, name, raw):
    library = install / "data/library"
    journal = put(library / name, raw)
    intermediate = put(library / "videos/.rename-a.tmp", b"only surviving video bytes")
    with sqlite3.connect(library / "project.db") as db:
        db.execute("CREATE TABLE videos(video_path,content_hash)")
    with pytest.raises(ValueError, match="先回到应用完成恢复"):
        u.build_plan(install)
    assert intermediate.read_bytes() == b"only surviving video bytes" and journal.read_bytes() == raw
    plan = u.build_plan(install, include_data=False)
    assert not any(name.startswith("data/") for name in plan["files"])
    assert (library / "project.db").is_file()


@pytest.mark.parametrize("name", u.RECOVERY_JOURNALS)
def test_finalized_video_edit_cleanup_matches_only_completed_record_bytes(install, name):
    journal = put(install / "data/library" / name, b'{"completed": true}')
    assert u.build_plan(install)["files"][journal.relative_to(install).as_posix()] == digest(journal)


def test_explicit_model_cleanup_requires_content_receipts_and_preserves_changed_host(install):
    from classcue.video_transcription.models import MODELS
    model = next(iter(MODELS.values()))
    component = model.repositories[0][0]
    base = install / "models/asr" / model.id
    weight = put(base / component / "official.bin")
    foreign = put(base / component / "my-note.txt")
    changed = put(base / component / "replaced.bin")
    receipt = {"repositories": dict(model.repositories),
               "files": {f"{component}/{p.name}":4 for p in (weight, foreign, changed)},
               "sha256": {f"{component}/{weight.name}": digest(weight), f"{component}/{changed.name}":"0"*64}}
    marker = put(base / "ready.json", json.dumps(receipt).encode())
    host = put(install / ".runtime/desktop-host/ClassCue-AI.exe")
    host_record = put(host.parent / "build.json", json.dumps({"inputs":"a"*64,"exe":"e"*64}).encode())
    result = u.build_plan(install, include_models=True)
    rel = lambda p: p.relative_to(install).as_posix()
    assert result["files"][rel(weight)] == digest(weight)
    assert not {rel(foreign),rel(changed),rel(marker),rel(host),rel(host_record)}.intersection(result["files"])
    host_record.write_text(json.dumps({"inputs":"a"*64,"exe":digest(host)}))
    assert u.build_plan(install)["files"][rel(host)] == digest(host)

def test_recorded_update_artifacts_require_signed_bytes_and_preserve_foreign_neighbors(install):
    from hashlib import sha256
    tx = "f" * 32
    updates = install / ".runtime/updates"
    put(updates / "transaction.json", json.dumps({"id":tx,"status":"completed"}).encode())
    stage = updates/"staging"/tx
    put(stage/u.MARKER,(install/u.MARKER).read_bytes())
    put(stage/"pyproject.toml",(install/"pyproject.toml").read_bytes())
    foreign=put(stage/"uv.lock",b"modified by user")
    owner=put(updates/"helper"/tx/"pyproject.toml",(install/"pyproject.toml").read_bytes())
    neighbor=put(owner.parent/"personal.txt")
    key=put(install/"data/ai_keys/local-note.dpapi")
    archive=put(updates/("1.2.0-"+sha256(b"test").hexdigest()+".zip"))
    fake=put(updates/("1.2.0-"+"c"*64+".zip"))
    result=u.build_plan(install)
    rel=lambda p:p.relative_to(install).as_posix()
    assert {rel(stage/"pyproject.toml"),rel(stage/u.MARKER),rel(owner),rel(archive)} <= result["files"].keys()
    assert not {rel(foreign),rel(neighbor),rel(key),rel(fake)}.intersection(result["files"])


@pytest.mark.parametrize("accept", [True, False])
def test_external_orchestration_requires_confirmation_and_durable_frozen_plan(install, tmp_path, monkeypatch, accept):
    from types import SimpleNamespace as NS
    stage = tmp_path / "ClassCue-Uninstall-fixture"
    stage.mkdir()
    events = []
    def record_complete(payload):
        assert (install/u.PENDING).read_text() == stage.name
        assert payload.endswith(b"\nCONFIRM\n") and events[-1] == "native yes"
        events.append("arm")
        (stage/"armed").write_text("armed")
    fake_worker = NS(stdin=NS(write=record_complete, close=lambda:None), poll=lambda:0)
    def review(_root, _plan, state, **kwargs):
        events.append("frozen preview")
        state.worker = fake_worker
        state.workspace = stage
    def confirm():
        assert events[-1] == "frozen preview"
        assert not (install/u.PENDING).exists()
        events.append("native yes" if accept else "cancel")
        return accept
    if os.name != "nt":
        monkeypatch.setattr(u, "setup_install", lambda _:None)
    monkeypatch.setattr(u, "prepare_review", review)
    plan = u.build_plan(install, include_data=False)
    assert u.arm_external_uninstall(install,plan,confirm) is accept
    assert events == (["frozen preview","native yes","arm"] if accept else ["frozen preview","cancel"])
    assert (install/u.PENDING).exists() == accept
    assert (install/u.MARKER).is_file()


def test_advanced_retention_never_plans_course_settings_or_models(install):
    for path in ("data/library/project.db", "data/desktop_settings.json", "models/asr/weights.bin",
                 ".runtime/webview/session", "data/openai_compatible_api_key.dpapi"):
        put(install/path)  # even a malformed course DB must not be opened in preserve mode
    put(install / "data/asr_storage.json", b"corrupted user settings")
    put(install / "data/storage_migration.json", b"corrupted user journal")
    plan = u.build_plan(install, include_data=False)
    assert plan["complete"] is False
    assert not any(p.startswith(("data/","models/",".runtime/")) for p in plan["files"])
    assert set(plan["retained"]) == {"data","models",".runtime"}


def test_preview_modified_video_or_screenshot_stays_identified_as_retained(install):
    from contextlib import closing
    library=install/"data/library"
    video=put(library/"videos"/sha256(b"test").hexdigest()/"changed.mp4")
    capture=put(library/"question-captures"/("a"*32+".image"))
    with closing(sqlite3.connect(library/"project.db")) as db, db:
        db.execute("CREATE TABLE videos(video_path,content_hash)")
        db.execute("INSERT INTO videos VALUES(?,?)",(str(video),digest(video)))
        db.execute("CREATE TABLE question_captures(id,image_hash)")
        db.execute("INSERT INTO question_captures VALUES(?,?)",("a"*32,digest(capture)))
    video.write_bytes(b"new user edit")
    capture.write_bytes(b"new screenshot edit")
    expected={p.relative_to(install).as_posix() for p in (video,capture)}
    plan=u.build_plan(install)
    assert expected <= set(plan["retained"])
    assert expected == set(plan["changed"])
    assert expected.isdisjoint(plan["files"])


def test_real_application_data_move_preserves_original_media_and_locator(install,tmp_path):
    from contextlib import closing
    from classcue.storage import application_data_migration as migration
    from classcue.storage import directories
    library=install/"data/library"
    video=put(library/"videos/last-copy.mp4")
    capture=put(library/"question-captures"/("c"*32+".image"))
    slides=put(library/"slides"/("d"*64)/"slide.jpg")
    transfer=put(library/"device-transfers"/"pending.studyshare")
    db=library/"project.db"
    with closing(sqlite3.connect(db)) as cn, cn:
        cn.execute("CREATE TABLE videos(video_path,content_hash)")
        cn.execute("INSERT INTO videos VALUES(?,?)",(str(video),digest(video)))
        cn.execute("CREATE TABLE question_captures(id,image_hash)")
        cn.execute("INSERT INTO question_captures VALUES(?,?)",("c"*32,digest(capture)))
        cn.execute("CREATE TABLE video_slides(image_path,image_hash)")
        cn.execute("INSERT INTO video_slides VALUES(?,?)",(slides.relative_to(library/"slides").as_posix(),digest(slides)))
    destination=tmp_path/"new data"
    request=migration.plan(install,db,str(destination))
    migration.schedule(install,db,str(destination),request["plan_id"])
    new_db=migration.apply_pending(install,db)/"project.db"
    result=u.build_plan(install)
    assert str(library) in result["external"] and str(new_db) in result["external"]
    assert "data/asr_storage.json" not in result["files"] and "data/application_data_migration.json" not in result["files"]
    assert not any(name.startswith("data/library/") for name in result["files"])
    assert directories.library_scope(install,new_db)==str(library)
    assert directories.device_transfer_location(install,new_db)[0]==transfer.parent
    with closing(sqlite3.connect(new_db)) as cn:
        location=Path(cn.execute("SELECT video_path FROM videos").fetchone()[0])
        assert location==video and location.read_bytes()==b"test"
    assert capture.is_file() and slides.is_file() and transfer.is_file()


@pytest.mark.skipif(os.name != "nt",reason="native Windows receipt, markers and file handles")
@pytest.mark.parametrize("owned",[True,False])
def test_windows_preview_pipe_abrupt_eof_releases_own_pending_only(tmp_path,install,owned):
    import shutil
    import sys
    import time
    program=install/"scripts/desktop_launcher.vbs"
    library=put(install/"data/library/project.db",b"not inspected in retain mode")
    plan=u.build_plan(install,include_data=False)
    workspace=tmp_path/"ClassCue-Uninstall-eof-fixture"
    workspace.mkdir()
    unowned = put(workspace/"in-use",b"an ordinary user file, not a lock")
    outside = put(tmp_path/"outside"/"in-use",b"untouched outside")
    for name in ("uninstall_worker.ps1","uninstall_entries.cs"):
        shutil.copyfile(Path(__file__).resolve().parents[1]/"scripts"/name,workspace/name)
    host=subprocess.Popen([sys.executable,"-c","input()"],stdin=subprocess.PIPE)
    worker=None
    try:
        worker=subprocess.Popen(["powershell.exe","-NoProfile","-NonInteractive","-STA","-ExecutionPolicy","Bypass",
            "-File",str(workspace/"uninstall_worker.ps1"),str(host.pid),"-QuietResult"],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=tmp_path)
        worker.stdin.write((json.dumps(plan,ensure_ascii=True)+"\n").encode("ascii"))
        worker.stdin.flush()
        end=time.monotonic()+30
        while not (workspace/"ready").is_file() and worker.poll() is None and time.monotonic()<end:
            time.sleep(.08)
        assert (workspace/"Retry.cmd").is_file()
        token=workspace.name if owned else "ClassCue-Uninstall-other-transaction"
        u.publish_pending(install,token)
        assert_retry_busy(workspace,install/u.PENDING)
        worker.stdin.close()  # coordinator died after publication, before CONFIRM
        host.terminate(); host.wait(timeout=10)
        assert worker.wait(timeout=20)==0,worker.stderr.read()
        assert program.is_file() and library.is_file()
        assert list(workspace.iterdir()) == [unowned]
        assert unowned.read_bytes()==b"an ordinary user file, not a lock" and outside.read_bytes()==b"untouched outside"
        marker=install/u.PENDING
        if owned:
            assert not marker.exists()
        else:
            assert marker.read_text()==token
    finally:
        for proc in (host,worker):
            if proc is not None and proc.poll() is None:
                proc.terminate(); proc.wait(timeout=10)


@pytest.mark.skipif(os.name != "nt",reason="native recovery lock and DPAPI")
def test_windows_invalid_receipt_does_not_delete_unmanaged_workspace_or_outside(tmp_path):
    import shutil
    workspace=tmp_path/"ClassCue-Uninstall-invalid-receipt"
    workspace.mkdir()
    receipt=put(workspace/"pending.bin",b"an invalid receipt")
    unowned=put(workspace/"in-use",b"an ordinary user file, not a lock")
    outside=put(tmp_path/"outside"/"in-use",b"untouched outside")
    for name in ("uninstall_worker.ps1","uninstall_entries.cs"):
        shutil.copyfile(Path(__file__).resolve().parents[1]/"scripts"/name,workspace/name)
    result=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-STA","-ExecutionPolicy","Bypass",
                           "-File",str(workspace/"uninstall_worker.ps1"),"0","-QuietResult"],
                          cwd=tmp_path,capture_output=True,timeout=30)
    assert result.returncode==1 and b"Unprotect" in result.stderr, result.stderr
    assert receipt.read_bytes()==b"an invalid receipt"
    assert unowned.read_bytes()==b"an ordinary user file, not a lock" and outside.read_bytes()==b"untouched outside"


@pytest.mark.skipif(os.name != "nt",reason="native recovery receipt and directory identity")
def test_windows_interrupted_preview_cannot_resume_after_moving_its_recovery_directory(tmp_path,install):
    import shutil
    import sys
    import time
    scope=tmp_path/"original-recovery"
    stage=scope/"ClassCue-Uninstall-moved-fixture"
    stage.mkdir(parents=True)
    untouched=put(install/"user media.mp4")
    for name in ("uninstall_worker.ps1","uninstall_entries.cs"):
        shutil.copyfile(Path(__file__).resolve().parents[1]/"scripts"/name,stage/name)
    process=subprocess.Popen([sys.executable,"-c","input()"],stdin=subprocess.PIPE)
    worker=None
    try:
        command=["powershell.exe","-NoProfile","-NonInteractive","-STA","-ExecutionPolicy","Bypass","-File"]
        worker=subprocess.Popen([*command,str(stage/"uninstall_worker.ps1"),str(process.pid),"-QuietResult"],
                                cwd=tmp_path,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        worker.stdin.write((json.dumps(u.build_plan(install,include_data=False),ensure_ascii=True)+"\n").encode("ascii"))
        worker.stdin.flush()
        end=time.monotonic()+30
        while not (stage/"ready").is_file() and worker.poll() is None and time.monotonic()<end:
            time.sleep(.08)
        assert (stage/"Retry.cmd").is_file()
        u.publish_pending(install, stage.name)
        marker=(install/u.PENDING).read_bytes()
        protected=(stage/"pending.bin").read_bytes()
        worker.terminate(); worker.wait(timeout=10)
        # Relocating an interrupted uninstall folder is not supported.
        new_parent=tmp_path/"moved-recovery"
        scope.rename(new_parent)
        moved=new_parent/stage.name
        for recovery in (moved,stage):
            if recovery==stage:
                # Restore a backup copy to the old spelling, but a different
                # physical directory; the original identity is still required.
                shutil.copytree(moved,stage)
            restored=subprocess.run([*command,str(recovery/"uninstall_worker.ps1"),"0","-QuietResult"],
                                    cwd=tmp_path,capture_output=True,timeout=30)
            assert restored.returncode==1 and b"CC-RECOVERY-LOCATION" in restored.stderr, restored.stderr
            assert (install/u.PENDING).read_bytes()==marker and (recovery/"pending.bin").read_bytes()==protected
            assert (recovery/"Retry.cmd").is_file() and untouched.read_bytes()==b"test" and (install/u.MARKER).is_file()
    finally:
        for child in (process,worker):
            if child is not None and child.poll() is None:
                child.terminate(); child.wait(timeout=10)
