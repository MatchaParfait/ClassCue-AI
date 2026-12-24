"""Actual external EXE/Setup tests on an isolated Windows desktop, never a personal session."""
import base64
from contextlib import closing, contextmanager
import ctypes
from ctypes import wintypes as w
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import tomllib
from types import SimpleNamespace
from urllib.request import urlopen
from uuid import uuid4
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from classcue.desktop import uninstall as core
from classcue.updates.security import (
    MAX_PACKAGE, asset_url, canonical, config, digest, open_download, verify,
)
from scripts.release import UNINSTALL_ARTIFACT, verify_package
from scripts.uninstall_exe import confirmation, function, message
from tests.test_complete_uninstall import put
from tests.test_desktop_study_export import launch, pick as pick_export, spec as export_spec

ROOT = Path(__file__).resolve().parents[1]
HOSTED = os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"


def test_uninstall_confirmation_names_unique_original_and_specific_install():
    text = confirmation({"complete": True, "root": "C:/ClassCue", "external": ["X:/my courses"],
                         "changed": ["data/manual.mp4"]})
    assert all(term in text for term in ("C:/ClassCue", "默认", "移动到视频库", "唯一一份", "备份到安装目录以外",
                                         "永久删除", "X:/my courses", "data/manual.mp4"))
    assert "高级" not in text and "改选保留" not in text
    assert "默认项目视频库内" in text and "学习包和 PPT PDF" in text and "自选导出目录" in text
    with pytest.raises(ValueError):
        confirmation({"complete": False})


@pytest.mark.parametrize(("result", "consent"), [(6, True), (7, False), (2, False), (0, False)])
def test_only_explicit_yes_authorizes_uninstall(monkeypatch, result, consent):
    def box(_parent, _text, _title, flags):
        assert flags == 0x133  # Yes/No/Cancel, warning icon, initially No
        return result
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_a, **_k: SimpleNamespace(MessageBoxW=box), raising=False)
    assert message("fixture", confirm=True) is consent


# This fixture's versions are independent of the app checkout. Never tag or upload it.
QA_VERSION = "0.4.1"
LEGACY_VERSION = "0.4.0"
LEGACY_COMMIT = "b3f461c9c3867359cc0f7a0b9be163fab9aefec0"
LEGACY_ASSET = f"ClassroomVideoStudy-{LEGACY_VERSION}-windows-x64.zip"
# Exactly the public, immutable v0.4.0 asset. Its published manifest is also verified.
LEGACY_SHA256 = "907c019f8fa46d070b5e3e49a5afedfb42b6b1caed49c543764ec2331cdff33e"
LEGACY_SETUP = f"ClassCue-AI-{LEGACY_VERSION}-Windows-x64-Setup.exe"
LEGACY_SETUP_SHA256 = "8f4bb843075a09c19cd130d50c1d21aa306a9a8894bd66fb19c1f11cb5a01abc"


@dataclass(frozen=True)
class SignedBundle:
    package: Path
    setup: Path
    feed: dict
    public: str
    private: str = field(repr=False)


def copy_verified(response, destination, expected, maximum=MAX_PACKAGE):
    # Verify vendor installers and official ZIP bytes before executing or extracting anything.
    with response, destination.open("xb") as target:
        while block := response.read(1024 * 1024):
            assert target.tell() + len(block) <= maximum, destination.name
            target.write(block)
    assert digest(destination) == expected, destination.name


def set_trial_version(root):
    # Use a disposable checkout, never change the product's version or dependency pins.
    metadata = root / "pyproject.toml"
    project = tomllib.loads(metadata.read_text(encoding="utf-8"))["project"]
    for path in (metadata, root / "uv.lock"):
        text = path.read_text(encoding="utf-8")
        pattern = rf'(?m)^(name = "{re.escape(project["name"])}"\nversion = )"{re.escape(project["version"])}"$'
        result, count = re.subn(pattern, rf'\g<1>"{QA_VERSION}"', text)
        assert count == 1, path
        path.write_text(result, encoding="utf-8", newline="\n")


@pytest.fixture(scope="module")
def external_bundle(tmp_path_factory):
    # Called only by HOSTED-gated tests. The entire build uses test trust, with
    # no tag, secrets or upload, and both channels are made from the same ZIP.
    assert HOSTED
    scratch = tmp_path_factory.mktemp("external-uninstall")
    source = scratch / "source"
    subprocess.run(["git", "worktree", "add", "--detach", str(source), "HEAD"],
                   cwd=ROOT, check=True, timeout=90)
    try:
        set_trial_version(source)
        key = Ed25519PrivateKey.generate()
        private = base64.b64encode(key.private_bytes_raw()).decode()
        public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
        cfg = {**config(source), "public_key": public}
        put(source / "release_config.json", canonical(cfg))
        npm = shutil.which("npm.cmd")
        assert npm, "Node.js and locked frontend dependencies must be installed by CI"
        npm_cli = Path(npm).parent / "node_modules/npm/bin/npm-cli.js"
        assert npm_cli.is_file()
        subprocess.run(["node", str(npm_cli), "--prefix", "frontend", "run", "build", "--", "--outDir",
                        str(source / "frontend/dist")], cwd=ROOT, check=True, timeout=240)
        env = {**os.environ, "RELEASE_SIGNING_KEY": private, "PYTHONUTF8": "1"}
        dist = scratch / "dist"
        subprocess.run([sys.executable, "scripts/release.py", "build", "--output", str(dist)],
                       cwd=source, check=True, env=env, timeout=480)
        package = dist / f"ClassCue-AI-{QA_VERSION}-Windows-x64-Portable.zip"
        assert list(dist.glob("*.zip")) == [package]
        inventory = verify_package(source, package)
        assert inventory["version"] == QA_VERSION
        assert UNINSTALL_ARTIFACT in inventory["files"]
        with ZipFile(package) as archive, archive.open(UNINSTALL_ARTIFACT) as binary:
            assert binary.read(2) == b"MZ" and archive.getinfo(UNINSTALL_ARTIFACT).file_size > 1_000_000
        descriptor = dist / "app-release.json"
        feed_path = scratch / "feed.json"
        subprocess.run([sys.executable, "scripts/release.py", "feed", "--release", str(descriptor),
                        "--output", str(feed_path)], cwd=source, check=True, env=env, timeout=60)
        feed = json.loads(feed_path.read_text(encoding="utf-8"))
        release = verify(feed, public)["release"]
        assert release == verify(json.loads(descriptor.read_text(encoding="utf-8")), public)["release"]
        assert (release["asset"], release["size"], release["sha256"]) == (
            package.name, package.stat().st_size, digest(package))
        assert release["url"] == asset_url(cfg["repository"], "v" + QA_VERSION, package.name)

        # Use the release workflow's pinned Inno installer and language file.
        tool = scratch / "innosetup-6.7.4.exe"
        language = scratch / "ChineseSimplified.isl"
        copy_verified(urlopen("https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe",
                              timeout=45), tool, "a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c")
        copy_verified(urlopen("https://raw.githubusercontent.com/jrsoftware/issrc/is-6_7_4/Files/Languages/Unofficial/ChineseSimplified.isl",
                              timeout=45), language, "7d544b9bb1d142cfa11f2e5d3cc8abe2e55f8e066c5124e3772675aa236e1278")
        compiler = scratch / "compiler" / "ISCC.exe"
        quiet = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
        subprocess.run([str(tool), *quiet, "/CURRENTUSER", "/DIR=" + str(compiler.parent)],
                       cwd=scratch, check=True, timeout=120)
        subprocess.run([sys.executable, "scripts/windows_setup.py", str(package), "--compiler", str(compiler),
                        "--messages", str(language), "--output", str(dist)],
                       cwd=source, check=True, timeout=180)
        setup = dist / f"ClassCue-AI-{QA_VERSION}-Windows-x64-Setup.exe"
        assert setup.is_file()
        return SignedBundle(package, setup, feed, public, private)
    finally:
        original_error = sys.exc_info()[1]
        try:
            subprocess.run(["git", "worktree", "remove", "--force", str(source)],
                           cwd=ROOT, check=True, timeout=90)
        except (OSError, subprocess.SubprocessError) as cleanup_error:
            if original_error is None:
                raise
            original_error.add_note(f"Isolated release build cleanup: {cleanup_error}")


@contextmanager
def legacy_source(path):
    # Hosted checkouts are shallow. Pin the exact historical code, not a moving ref.
    if subprocess.run(["git", "cat-file", "-e", f"{LEGACY_COMMIT}^{{commit}}"], cwd=ROOT,
                      capture_output=True).returncode:
        subprocess.run(["git", "fetch", "--no-tags", "--depth=1", "origin", LEGACY_COMMIT],
                       cwd=ROOT, check=True, timeout=90)
    subprocess.run(["git", "worktree", "add", "--detach", str(path), LEGACY_COMMIT],
                   cwd=ROOT, check=True, timeout=90)
    try:
        yield path
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(path)],
                       cwd=ROOT, check=True, timeout=90)


@pytest.mark.skipif(not HOSTED, reason="build and upgrade isolated packages on disposable Windows")
def test_v040_source_built_with_test_identity_updates_and_retains_data(tmp_path, external_bundle, capsys):
    candidate = external_bundle
    release = verify(candidate.feed, candidate.public)["release"]
    legacy = tmp_path / LEGACY_ASSET
    copy_verified(open_download(asset_url(core.REPOSITORY, "v" + LEGACY_VERSION, LEGACY_ASSET)),
                  legacy, LEGACY_SHA256)
    public_inventory = verify_package(ROOT, legacy)
    assert public_inventory["version"] == LEGACY_VERSION and UNINSTALL_ARTIFACT not in public_inventory["files"]
    # The official ZIP is read-only throughout. Build separate, isolated client
    # and candidate packages, both using the test key from their first build.
    # No installed signature, inventory, trust setting, or verifier is replaced.
    with legacy_source(tmp_path / "test-client-source") as old:
        old_config = config(old)
        assert old_config == config(ROOT)
        put(old / "release_config.json", canonical({**old_config, "public_key": candidate.public}))
        with ZipFile(legacy) as archive:
            for name in public_inventory["files"]:
                if name.startswith("frontend/dist/"):
                    put(old / name, archive.read(name))
        built = tmp_path / "client-dist"
        subprocess.run([sys.executable, "scripts/release.py", "build", "--output", str(built)],
                       cwd=old, env={**os.environ, "RELEASE_SIGNING_KEY": candidate.private, "PYTHONUTF8": "1"},
                       check=True, timeout=240)
        client = built / LEGACY_ASSET
        client_inventory = verify_package(old, client)
        assert client_inventory["version"] == LEGACY_VERSION
        assert (client_inventory["files"]["classcue/updates/install.py"]
                == public_inventory["files"]["classcue/updates/install.py"])
        location = tmp_path / "现有 课程"
        with ZipFile(client) as archive:
            archive.extractall(location)
    settings = put(location / "data/desktop_settings.json", b'{"volume":73}')
    course = put(location / "data/library/videos/唯一一份.mp4")
    local_model = put(location / "models/private-model.bin")
    database = course.parents[1] / "project.db"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE retained(value)")
        db.execute("INSERT INTO retained VALUES ('course')")
    contents = {path: digest(path) for path in (settings, course, local_model, database)}

    updates = location / ".runtime" / "updates"
    updates.mkdir(parents=True)
    shutil.copyfile(candidate.package, updates / f"{QA_VERSION}-{release['sha256']}.zip")
    plan = {"id": uuid4().hex, "release": release, "version": QA_VERSION,
            "repository": core.REPOSITORY, "feed": candidate.feed, "database_path": str(database)}
    subprocess.run([sys.executable, "-c", """
import json
from pathlib import Path
import sys
from classcue.updates import install
root, plan = Path.cwd().resolve(), json.loads(sys.argv[1])
assert Path(install.__file__).resolve() == root / "classcue/updates/install.py"
staged, old, new = install.stage(root, plan)
install.apply(root, plan, staged, old, new)
""", json.dumps(plan)], cwd=location, check=True, timeout=180)

    installed = json.loads((location / core.MARKER).read_text(encoding="utf-8"))
    manifest = verify(installed, candidate.public)
    assert manifest["version"] == QA_VERSION
    artifact = location / UNINSTALL_ARTIFACT
    with ZipFile(candidate.package) as archive:
        assert artifact.read_bytes() == archive.read(UNINSTALL_ARTIFACT)
    assert digest(artifact) == manifest["files"][UNINSTALL_ARTIFACT]
    assert {path: digest(path) for path in contents} == contents
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT value FROM retained").fetchall() == [("course",)]
    with capsys.disabled():
        print(f"ClassCue signed release: {candidate.package.name} -> {candidate.setup.name}; "
              "official v0.4.0 ZIP verified read-only; test-identity v0.4.0 client staged and applied the new test package; data retained")


@pytest.mark.skipif(not HOSTED, reason="authentic previous Setup, only on disposable hosted Windows")
def test_unmodified_public_v040_installer_standard_uninstall_preserves_courses(tmp_path, capsys):
    import winreg
    from tests.update_release_qa import fixture_video

    root = tmp_path / "原版 0.4.0 安装"
    reg_flags = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
    with pytest.raises(FileNotFoundError):
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, core.REGKEY, 0, reg_flags)
    setup = tmp_path / LEGACY_SETUP
    copy_verified(open_download(asset_url(core.REPOSITORY, "v" + LEGACY_VERSION, LEGACY_SETUP)),
                  setup, LEGACY_SETUP_SHA256)
    quiet = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
    cleanup = None
    try:
        subprocess.run([str(setup), *quiet, "/DIR=" + str(root)], cwd=tmp_path, check=True, timeout=90)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, core.REGKEY, 0, reg_flags) as registry:
            entry = Path(winreg.QueryValueEx(registry, "UninstallString")[0].strip('"'))
            assert entry == root / "unins000.exe"
            assert Path(winreg.QueryValueEx(registry, "InstallLocation")[0]) == root
            assert winreg.QueryValueEx(registry, "DisplayVersion")[0] == LEGACY_VERSION
            cleanup = entry
        cfg = config(root)
        assert cfg == config(ROOT)
        inventory = core.read_record(root, core.MARKER, cfg)
        assert inventory["version"] == LEGACY_VERSION
        assert UNINSTALL_ARTIFACT not in inventory["files"] and not (root / core.SETUP_RECORD).exists()
        source = tmp_path / "课程原片.mp4"
        fixture_video(source)
        db = root / "data/library/project.db"
        command = """
from pathlib import Path
import sys
from classcue.video_store import VideoStore
from classcue.video_import import managed_library
root, source, db = Path.cwd(), Path(sys.argv[1]), Path(sys.argv[2])
assert Path(managed_library.__file__).resolve() == root / "classcue/video_import/managed_library.py"
store = VideoStore(db)
video_id, movie, existed, _ = managed_library.import_local_video(
    store, source, db.parent / "temporary_audio", project_root=root)
assert not existed and Path(store.get_video(video_id)["video_path"]) == movie
"""
        subprocess.run([sys.executable, "-c", command, str(source), str(db)], cwd=root, check=True, timeout=60)
        with closing(sqlite3.connect(db)) as cn:
            course = Path(cn.execute("SELECT video_path FROM videos").fetchone()[0])
        assert course.is_relative_to(db.parent / "videos") and digest(course) == digest(source)
        settings = put(root / "data/desktop_settings.json", b'{"volume":54}')
        model = put(root / "models/asr/owned-fixture.bin", b"only locally stored model")
        surviving = {p: digest(p) for p in (source, course, db, settings, model)}
        subprocess.run([str(entry), *quiet], cwd=tmp_path, check=True, timeout=90)
        cleanup = None
        # Inno exits its original process before the temporary helper has
        # finished deleting unins000.exe. Wait for the observable end state.
        deadline = time.monotonic() + 30
        def registration_exists():
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, core.REGKEY, 0, reg_flags):
                    return True
            except FileNotFoundError:
                return False
        dat = root / "unins000.dat"
        while (entry.exists() or dat.exists() or registration_exists()) and time.monotonic() < deadline:
            time.sleep(.1)
        assert not (root / "scripts/desktop_launcher.vbs").exists()
        assert not entry.exists() and not dat.exists() and not registration_exists()
        assert {p: digest(p) for p in surviving} == surviving
        with capsys.disabled():
            print("ClassCue authentic v0.4.0 Setup: HKCU original unins000.exe removed the program; "
                  "real imported MP4, external source, database, settings and model retained")
    finally:
        # Only the verified installation just created by this test, in its temp path.
        if cleanup is not None and cleanup.is_file():
            subprocess.run([str(cleanup), *quiet], cwd=tmp_path, timeout=90)


class ProcessHandle:
    def __init__(self, handle, pid):
        self.k=ctypes.WinDLL("kernel32",use_last_error=True)
        self.handle,self.pid=handle,pid

    def wait(self, timeout):
        wait=function(self.k,"WaitForSingleObject",w.DWORD,w.HANDLE,w.DWORD)
        status=wait(self.handle,round(timeout*1000))
        if status==258:
            raise subprocess.TimeoutExpired(f"fixture Windows PID {self.pid}",timeout)
        if status!=0:
            raise ctypes.WinError(ctypes.get_last_error())
        result=w.DWORD()
        code=function(self.k,"GetExitCodeProcess",w.BOOL,w.HANDLE,ctypes.POINTER(w.DWORD))
        if not code(self.handle,ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        return result.value

    def poll(self):
        try:
            return self.wait(0)
        except subprocess.TimeoutExpired:
            return None

    def terminate(self):
        function(self.k,"TerminateProcess",w.BOOL,w.HANDLE,w.UINT)(self.handle,1)

    def close(self):
        function(self.k,"CloseHandle",w.BOOL,w.HANDLE)(self.handle)


class WindowsDesktop:
    """Message real controls only on our private, non-visible Win32 desktop."""
    def __init__(self):
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.name = "ClassCue-QA-" + uuid4().hex[:14]
        create = function(self.u, "CreateDesktopW", w.HANDLE, w.LPCWSTR, w.LPCWSTR,
                          ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p)
        self.handle = create(self.name, None, None, 0, 0x10000000, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self.typ = ctypes.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)

    def spawn(self, command, working, env):
        # CPython's subprocess.STARTUPINFO has no supported lpDesktop field.
        # Pass a native STARTUPINFOW, so these windows cannot appear elsewhere.
        class Startup(ctypes.Structure):
            _fields_=[("cb",w.DWORD),("lpReserved",w.LPWSTR),("lpDesktop",w.LPWSTR),("lpTitle",w.LPWSTR),
                      ("dwX",w.DWORD),("dwY",w.DWORD),("dwXSize",w.DWORD),("dwYSize",w.DWORD),
                      ("dwXCountChars",w.DWORD),("dwYCountChars",w.DWORD),("dwFillAttribute",w.DWORD),
                      ("dwFlags",w.DWORD),("wShowWindow",w.WORD),("cbReserved2",w.WORD),
                      ("lpReserved2",ctypes.c_void_p),("hStdInput",w.HANDLE),("hStdOutput",w.HANDLE),("hStdError",w.HANDLE)]
        class Launched(ctypes.Structure):
            _fields_=[("hProcess",w.HANDLE),("hThread",w.HANDLE),("pid",w.DWORD),("tid",w.DWORD)]
        startup=Startup()
        startup.cb=ctypes.sizeof(startup)
        startup.lpDesktop=self.name
        created=Launched()
        k=ctypes.WinDLL("kernel32",use_last_error=True)
        create=function(k,"CreateProcessW",w.BOOL,w.LPCWSTR,w.LPWSTR,ctypes.c_void_p,ctypes.c_void_p,w.BOOL,
                        w.DWORD,ctypes.c_void_p,w.LPCWSTR,ctypes.POINTER(Startup),ctypes.POINTER(Launched))
        command_line=ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
        environment=ctypes.create_unicode_buffer("\0".join(f"{key}={env[key]}" for key in sorted(env,key=str.casefold))+"\0\0")
        if not create(command[0],command_line,None,None,False,0x400,environment,str(working),ctypes.byref(startup),ctypes.byref(created)):
            raise ctypes.WinError(ctypes.get_last_error())
        function(k,"CloseHandle",w.BOOL,w.HANDLE)(created.hThread)
        return ProcessHandle(created.hProcess,created.pid)

    def owner_process(self, hwnd):
        pid=w.DWORD()
        self.u.GetWindowThreadProcessId(w.HWND(hwnd),ctypes.byref(pid))
        k=ctypes.WinDLL("kernel32",use_last_error=True)
        h=function(k,"OpenProcess",w.HANDLE,w.DWORD,w.BOOL,w.DWORD)(0x101000,False,pid.value)
        if not h:
            raise ctypes.WinError(ctypes.get_last_error())
        return ProcessHandle(h,pid.value)

    def elements(self, parent=None):
        result = []
        @self.typ
        def visit(hwnd, _):
            title=ctypes.create_unicode_buffer(4096)
            kind=ctypes.create_unicode_buffer(140)
            if parent is None:
                self.u.GetWindowTextW(w.HWND(hwnd),title,len(title))
            else:
                written=ctypes.c_size_t()
                fetch=function(self.u,"SendMessageTimeoutW",w.LPARAM,w.HWND,w.UINT,w.WPARAM,w.LPARAM,
                              w.UINT,w.UINT,ctypes.POINTER(ctypes.c_size_t))
                fetch(w.HWND(hwnd),0x000d,len(title),ctypes.addressof(title),2,600,ctypes.byref(written))
            self.u.GetClassNameW(w.HWND(hwnd),kind,len(kind))
            if self.u.IsWindowVisible(w.HWND(hwnd)):
                result.append((hwnd,title.value,kind.value))
            return True
        if parent is None:
            self.u.EnumDesktopWindows(w.HANDLE(self.handle),visit,0)
        else:
            self.u.EnumChildWindows(w.HWND(parent),visit,0)
        return result

    def window(self, text, *, classic=False, secs=55):
        until=time.monotonic()+secs
        recent=[]
        while time.monotonic()<until:
            recent=self.elements()
            for hwnd,title,kind in recent:
                if (title == "ClassCue-AI" or "卸载" in title or "Uninstall" in title) and (kind == "#32770") == classic:
                    children=self.elements(hwnd)
                    if any(text in label for _,label,_ in children):
                        return hwnd,children
            time.sleep(.12)
        pytest.fail(f"未在隔离桌面看到 {text}，最近标题和控件：{[(title, self.elements(hwnd)) for hwnd,title,_ in recent]!r}")

    def click(self, hwnd, label):
        item=next(((child,text) for child,text,kind in self.elements(hwnd)
                   if text.replace("&","")==label and "BUTTON" in kind.upper()), None)
        assert item, (label,self.elements(hwnd))
        child=item[0]
        identifier=self.u.GetDlgCtrlID(w.HWND(child)) & 0xffff
        assert self.u.PostMessageW(w.HWND(hwnd),0x111,identifier,w.LPARAM(child))

    def message(self, hwnd, identifier):
        assert self.u.PostMessageW(w.HWND(hwnd),0x111,identifier,0)

    def close(self):
        owners = {}
        for hwnd, _, _ in self.elements():
            try:
                proc=self.owner_process(hwnd)
                if proc.pid in owners:
                    proc.close()
                else:
                    owners[proc.pid]=proc
            except OSError:
                pass  # the observed fixture window has already closed
            self.u.PostMessageW(w.HWND(hwnd),0x10,0,0)
        for proc in owners.values():
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            finally:
                proc.close()
        self.u.CloseDesktop(w.HANDLE(self.handle))


@pytest.mark.skipif(not HOSTED, reason="disposable GitHub hosted Windows registry, desktop and installation only")
@pytest.mark.parametrize(("channel","action"), [
    ("zip","complete"), ("zip","no"), ("zip","close"), ("zip","migrated"),
    ("setup","complete"), ("setup","cancel"), ("setup","close"),
    ("setup","silent"), ("setup","quiet-entry"), ("setup","legacy"), ("setup","corrupt"),
])
def test_real_external_uninstall(tmp_path, external_bundle, channel, action, capsys, launch):
    import winreg
    candidate = external_bundle
    reg_flags = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
    if channel == "setup":
        with pytest.raises(FileNotFoundError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, core.REGKEY, 0, reg_flags)
        root = tmp_path / "安装后 清理"
        subprocess.run([str(candidate.setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                        "/DIR=" + str(root)], cwd=tmp_path, check=True, timeout=90)
        with ZipFile(candidate.package) as package:
            assert (root / UNINSTALL_ARTIFACT).read_bytes() == package.read(UNINSTALL_ARTIFACT)
        assert digest(root / UNINSTALL_ARTIFACT) == digest(root / ".classcue-inno-uninstall.exe")
    else:
        root = tmp_path / "中文 解压"
        with ZipFile(candidate.package) as package:
            package.extractall(root)
    control = WindowsDesktop()
    legacy_receipt = root / core.SETUP_RECORD
    entry=None
    if channel == "setup":
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,core.REGKEY,0,reg_flags) as key:
            entry=winreg.QueryValueEx(key,"UninstallString")[0].strip('"')
            quiet=winreg.QueryValueEx(key,"QuietUninstallString")[0]
        assert Path(entry) == root / "unins000.exe"
        if action == "legacy":
            legacy_receipt.unlink()
        elif action == "corrupt":
            legacy_receipt.write_bytes(b"bad receipt, not authorized for removal")
    settings = put(root/"data/desktop_settings.json", b"{}")
    # Run the actual default managed import on a generated course: the original
    # disappears and the uninstaller must handle the unique remaining file safely.
    from tests.update_release_qa import fixture_video
    from classcue.storage.directories import initialize_import_preference
    from classcue.video_import.managed_library import import_local_video
    from classcue.video_store import VideoStore
    library = root / "data/library/project.db"
    store = VideoStore(library)
    initialize_import_preference(root, library.parent)
    source = tmp_path / "课程 原片.mp4"
    fixture_video(source)
    original_digest = digest(source)
    primary_id, course, existed, notice = import_local_video(
        store, source, library.parent / "temporary_audio", project_root=root,
    )
    assert not existed and not notice and not source.exists()
    assert course.is_relative_to(library.parent / "videos") and digest(course) == original_digest
    assert Path(store.get_video(primary_id)["video_path"]) == course
    neighbor = put(root/"data/library/videos/我的 原件.mp4")
    wrong_folder = put(root/"data/library/videos"/("1"*64)/"历史目录.mp4", b"registered but not app-owned")
    manual = put(root/"data/library/videos/历史个人课件.mp4", b"an older linked recording")
    same_folder = put(course.parent/"同目录私人笔记.mp4", b"not a course")
    personal = put(tmp_path/"外部 原片.mp4")
    export = put(root/"我的 导出.mp4")
    # Both user-facing shares are generated by the actual backend through the desktop bridge;
    # the independently frozen EXE below must agree with these creation receipts.
    from tests.test_study_bundles import add as ready_video
    folder = store.create_folder("可导出的合成课程")
    share_video = ready_video(store, library.parent, folder, "分享测试.mp4", b"demo", ready=True)
    with launch(root, store, folder, share_video) as host:
        owned_share, owned_bundle = (Path(host.api.save_study_export(export_spec(host, kind))["path"])
                                     for kind in ("single", "folder"))
        edited_share = Path(host.api.save_study_export(export_spec(host, "single", stem="手工修订"))["path"])
        edited_share.write_text("已经自行编辑的学习包内容", encoding="utf-8")
        outside_exports = tmp_path / "对外分享"; outside_exports.mkdir()
        pick_export(host, outside_exports)
        external_share = Path(host.api.save_study_export(export_spec(host, "single"))["path"])
    untracked_share = put(owned_share.parent/"他人手放.studyshare", owned_share.read_bytes())
    before_export = {p: digest(p) for p in (owned_share, owned_bundle, untracked_share, edited_share, external_share)}
    model = put(root/"models/外部共享 资料.bin")
    from classcue.video_transcription.models import MODELS
    selected_model=next(iter(MODELS.values()))
    target=root/"models/asr"/selected_model.id
    addressed=f"{selected_model.repositories[0][0]}/fixture.bin"
    library_model=put(target/addressed)
    put(target/"ready.json",json.dumps({"repositories":dict(selected_model.repositories),
        "files":{addressed:library_model.stat().st_size},"sha256":{addressed:digest(library_model)}}).encode())
    # Historical external links never give the uninstaller ownership of the source.
    for linked in (personal, manual, wrong_folder):
        store.create_video(digest(linked), linked.name, str(linked), "unused.wav", 0,
                           linked.stat().st_size, linked.stat().st_mtime_ns)
    uploaded = None
    if action=="migrated":
        from classcue.storage import application_data_migration as migration
        target = tmp_path/"migrated data"
        preview=migration.plan(root,library,str(target))
        migration.schedule(root,library,str(target),preview["plan_id"])
        uploaded=migration.apply_pending(root,library)/"project.db"
        assert uploaded == target/"library/project.db"
    env = {**os.environ, "LOCALAPPDATA":str(tmp_path/"isolated-local")}
    Path(env["LOCALAPPDATA"]).mkdir()
    # No Python environment prepared by ClassCue, and no downloads in any action.
    assert not (root/".runtime/python").exists()
    owned = root / "scripts/desktop_launcher.vbs"
    proc=None
    try:
        if channel == "zip":
            command=[str(root/"scripts/Uninstall.exe")]
        else:
            command=[entry]
            if action == "silent":
                command += ["/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART"]
            elif action == "quiet-entry":
                # Exercise exactly the system-registered command, no extra parameters.
                assert quiet == f'"{entry}" /SILENT'
                command += quiet.removeprefix(f'"{entry}" ').split()
        proc=control.spawn(command,tmp_path,env)
        if action in {"silent", "quiet-entry"}:
            assert proc.wait(timeout=65)==0
        elif action == "legacy":
            hwnd,items=control.window("Windows 常规卸载",classic=True)
            yes=next(text.replace("&","") for _,text,kind in items
                     if "BUTTON" in kind.upper() and text.replace("&","") in {"Yes","是","是(Y)"})
            control.click(hwnd,yes)
            assert proc.wait(timeout=65)==0
        elif action == "corrupt":
            hwnd,items=control.window("Windows 安装回执无效",classic=True)
            owner=control.owner_process(hwnd)
            try:
                ok=next(text.replace("&","") for _,text,kind in items
                        if "BUTTON" in kind.upper() and text.replace("&","") in {"OK","确定"})
                control.click(hwnd,ok)
                assert owner.wait(timeout=20)==1
            finally:
                owner.close()
            assert owned.is_file() and course.is_file() and library.is_file() and not (root/core.PENDING).exists()
            assert legacy_receipt.read_bytes()==b"bad receipt, not authorized for removal"
            assert all(p.is_file() and digest(p) == expected for p, expected in before_export.items())
            with capsys.disabled():
                print("ClassCue external uninstall: setup / corrupt receipt refused")
            return
        else:
            # Wait directly for the final dialog. Any preliminary choice would block this test.
            hwnd,items=control.window("库内视频可能是唯一一份",classic=True)
            assert any(str(root) in label for _,label,_ in items)
            assert all("高级" not in label and "仅卸载程序" not in label for _,label,_ in items)
            send=function(control.u, "SendMessageW", w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
            default_id = send(hwnd, 0x0400, 0, 0) & 0xffff  # DM_GETDEFID
            assert default_id == 7  # IDNO
            if action == "complete":
                buttons = [label for _,label,kind in items if "BUTTON" in kind.upper()]
                warning = next(label for _,label,_ in items if "库内视频可能是唯一一份" in label)
                with capsys.disabled():
                    evidence = {"buttons": buttons, "default_id": default_id,
                                "warning": warning.replace(str(root), "<test install>")}
                    print(f"ClassCue {channel} native dialog: " + json.dumps(evidence, ensure_ascii=True))
            assert course.exists() and library.exists() and owned.exists()
            if action in {"no", "cancel", "close"}:
                owner=control.owner_process(hwnd)
                try:
                    if action == "close":
                        assert control.u.PostMessageW(w.HWND(hwnd),0x10,0,0)  # title-bar X
                    else:
                        control.message(hwnd,7 if action == "no" else 2)
                    assert owner.wait(timeout=20)==2
                    if channel=="zip":
                        assert proc.wait(timeout=20)==2
                finally:
                    owner.close()
                assert not any(title=="卸载 ClassCue-AI" for _,title,_ in control.elements())
                assert owned.exists() and library.exists() and digest(course) == original_digest
                assert settings.exists() and library_model.exists() and not (root/core.PENDING).exists()
                assert not list((Path(env["LOCALAPPDATA"])/"ClassCue-AI-Uninstall").glob("ClassCue-Uninstall-*"))
            else:
                late=put(root/"确认前后新放入的私人物品.txt")
                control.message(hwnd,6)
                hwnd,_=control.window("此安装已经卸载",classic=True)
                assert late.is_file()
                assert not list((Path(env["LOCALAPPDATA"])/"ClassCue-AI-Uninstall").glob("ClassCue-Uninstall-*"))
                # The result is already committed and its helper files are
                # gone. Dismiss only this success notice; it is not consent.
                control.u.PostMessageW(w.HWND(hwnd),0x10,0,0)
                if control.u.IsWindow(w.HWND(hwnd)):
                    control.message(hwnd,1)
        if action not in {"no", "cancel", "close"}:
            assert not owned.exists()
            if action=="complete":
                assert not library.exists() and not course.exists() and not settings.exists() and not library_model.exists()
            elif action=="migrated":
                assert library.is_file() and course.is_file() and not library_model.exists()
                assert (root/"data/asr_storage.json").is_file()
                with closing(sqlite3.connect(uploaded)) as migrated:
                    assert digest(Path(migrated.execute("SELECT video_path FROM videos WHERE content_hash=?", (original_digest,)).fetchone()[0])) == original_digest
                assert (uploaded.parent.parent/"config/desktop_settings.json").is_file()
            else:
                assert library.is_file() and course.is_file() and settings.is_file() and library_model.is_file()
            if action not in {"silent","quiet-entry","legacy"}:
                until=time.monotonic()+15
                while (root/core.PENDING).exists() and time.monotonic()<until:
                    time.sleep(.1)
                assert not (root/core.PENDING).exists()
            if channel=="setup":
                until=time.monotonic()+15
                while (Path(entry).exists() or (root/"unins000.dat").exists()) and time.monotonic()<until:
                    time.sleep(.1)
                assert not Path(entry).exists() and not (root/"unins000.dat").exists()
                with pytest.raises(FileNotFoundError):
                    winreg.OpenKey(winreg.HKEY_CURRENT_USER,core.REGKEY,0,reg_flags)
        for p, expected in before_export.items():
            if action == "complete" and p in (owned_share, owned_bundle):
                assert not p.exists()
            else:
                assert p.is_file() and digest(p) == expected
        assert all(p.is_file() for p in (neighbor, personal, manual, wrong_folder, same_folder, export, model))
        with capsys.disabled():
            print(f"ClassCue external uninstall: {channel} / {action} verified")
    finally:
        original_error=sys.exc_info()[1]
        try:
            control.close()
            if proc is not None:
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait(timeout=15)
                finally:
                    proc.close()
            # Only clean this fixture's installation, after its processes
            # have exited. Never conceal the primary assertion with cleanup.
            if channel=="setup" and Path(entry).is_file() and (root/"unins000.dat").is_file():
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,core.REGKEY,0,reg_flags) as key:
                        fixture_location=Path(winreg.QueryValueEx(key,"InstallLocation")[0])
                except FileNotFoundError:
                    pass
                else:
                    if fixture_location==root and not (root/core.PENDING).exists():
                        subprocess.run([entry,"/VERYSILENT","/SUPPRESSMSGBOXES","/NORESTART"],
                                       cwd=tmp_path,check=True,timeout=70)
        except Exception as cleanup_error:
            if original_error is None:
                raise
            original_error.add_note(f"Isolated Windows fixture cleanup: {cleanup_error}")
