"""Synthetic installation only; the Windows entry-point test never goes online or runs an uninstall."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

import pytest

from classcue.desktop import bootstrap_inventory as bi, bootstrap_provenance as bp, uninstall
from tests.test_complete_uninstall import install, put

ROOT = Path(__file__).resolve().parents[1]


def _record(root, key, phase, owner, rows):
    base, ledger = root / ".runtime" / key, root / bi.LEDGER
    ledger.mkdir(parents=True, exist_ok=True)
    file = ledger / f"{key}.{phase}.json"
    file.touch(exist_ok=False)
    payload = json.dumps({"schema": 1, "component": key, "installation": bi.stamp(root)[0],
                          "ledger": bi.stamp(ledger)[0], "self": bi.stamp(file)[0],
                          "directory": bi.stamp(base)[0], "owner": owner, "files": rows})
    file.write_text(json.dumps({"payload": payload, "checksum": hashlib.sha256(payload.encode()).hexdigest()}))
    return file


def stamp(file):
    return ":".join(map(str, bi.stamp(file)))


def test_individual_receipts_not_entire_roots_and_no_silent_data_delete(install, tmp_path):
    root = install
    base = root / ".runtime/venv"
    real = put(base / "pyvenv.cfg", b"home = C:/test/python\nuv = 0.13.15\nversion_info = 3.12.10\n")
    edited = put(base / "Lib/edited.py")
    swapped = put(base / "Lib/replaced.py")
    private = put(base / "Lib/private.py")
    external = put(tmp_path / "notes.txt")
    token = uuid4().hex
    owner = _record(root, "venv", "owner", token, {})
    rows = {p.relative_to(base).as_posix(): stamp(p) for p in (real, edited, swapped)}
    rows["../../notes.txt"] = stamp(external)
    batch = _record(root, "venv", uuid4().hex, token, rows)
    edited.write_text("my current edits")
    swapped.rename(tmp_path / "old.py")
    put(swapped, b"test")
    files, dirs = bi.inventory(root)
    assert files == {real, owner, batch} and dirs == {base}
    plan = uninstall.build_plan(root, include_data=True)
    rel = lambda p: p.relative_to(root).as_posix()
    assert all(rel(p) in plan["user_files"] and rel(p) in plan["files"] for p in (real, owner, batch))
    assert all(rel(p) not in plan["files"] for p in (edited, private, swapped))
    assert not plan["trees"] and rel(base) in plan["dirs"]
    silent = uninstall.build_plan(root, include_data=False)
    assert all(rel(p) not in silent["files"] for p in (real, owner, batch))
    # A correctly named but copied/pasted receipt or directory is not the original.
    batch.rename(tmp_path / "batch.json"); shutil.copy2(tmp_path / "batch.json", batch)
    assert bi.inventory(root)[0] == {owner}
    base.rename(tmp_path / "original-root"); shutil.copytree(tmp_path / "original-root", base)
    assert bi.inventory(root) == (set(), set())


def test_malformed_or_foreign_bootstrap_rows_dont_claim_anything(install):
    root = install
    base = root / ".runtime/bin"
    uv = put(base / "uv.exe", b"MZ"+b"\0"*58+bytes((64,0,0,0))+b"PE\0\0"); hand = put(base / "我的笔记.txt")
    token=uuid4().hex
    owner=_record(root, "bin", "owner", token, {})
    batch=_record(root, "bin", "done", token, {"uv.exe":stamp(uv), "我的笔记.txt":stamp(hand)})
    assert bi.inventory(root) == ({uv, owner, batch}, {base})
    batch.write_bytes(b'{')
    assert bi.inventory(root) == ({owner}, {base})
    owner.write_text("bad")
    assert bi.inventory(root) == (set(), set())


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell, Win32 identities and UV launcher entry point")
def test_bootstrap_windows_failure_retry_real_entrypoint(install, tmp_path, monkeypatch):
    root = install
    scripts = root / "scripts"; scripts.mkdir(exist_ok=True)
    for name in ("bootstrap.ps1", "bootstrap_receipts.ps1", "uninstall_entries.cs"):
        shutil.copyfile(ROOT / "scripts" / name, scripts / name)
    # This offline binary stands in only for uv/Python downloads; the product bootstrap,
    # native receipt writer, Python planner and filesystem operations below are real.
    fixture = tmp_path / "fixture.exe"
    source = tmp_path / "fixture.cs"
    source.write_text(r'''
using System;
using System.IO;
public class BootstrapFixture {
 public static int Main(string[] args) {
   if (args.Length == 0) return 10;
   if (args[0] != "sync") return 9;
   var v = Environment.GetEnvironmentVariable("UV_PROJECT_ENVIRONMENT");
   var p = Environment.GetEnvironmentVariable("UV_PYTHON_INSTALL_DIR");
   Directory.CreateDirectory(Path.Combine(v, "Scripts"));
   string py = Path.Combine(v, "Scripts", "python.exe");
   if (!File.Exists(py)) File.Copy(Environment.GetEnvironmentVariable("CLASSCUE_TEST_UV"), py);
   Directory.CreateDirectory(p);
   string pass = Environment.GetEnvironmentVariable("CLASSCUE_TEST_PASS");
   var lib = Path.Combine(p, "cpython-3.12.10-windows-x86_64-none", "Lib");
   Directory.CreateDirectory(lib);
   File.WriteAllText(Path.Combine(lib, "managed-"+pass+".py"), "from CPython");
   File.WriteAllText(Path.Combine(lib, "personal.py"), "hand-placed during sync");
   File.WriteAllText(Path.Combine(p, "my lecture notes.txt"), "hand-placed during sync");
   return pass=="one" ? 7 : 0;
 }
}
''', encoding="ascii")
    csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([str(csc), "/nologo", "/target:exe", f"/out:{fixture}", str(source)], check=True)
    wrapper = tmp_path / "offline.ps1"
    wrapper.write_text('''$ErrorActionPreference="Stop"
function Invoke-RestMethod { return '[IO.File]::Copy($env:CLASSCUE_TEST_UV, (Join-Path $env:UV_UNMANAGED_INSTALL "uv.exe"))' }
& $env:CLASSCUE_TEST_BOOT -PrepareOnly
''', encoding="utf-8-sig")
    env = dict(os.environ, CLASSCUE_TEST_BOOT=str(scripts/"bootstrap.ps1"), CLASSCUE_TEST_UV=str(fixture))
    def ps(args, **kw):
        return subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass",*args],
                              cwd=root, capture_output=True, text=True, errors="replace", timeout=90, **kw)
    # Cleanup alone cannot manufacture bin/venv or declare an existing project owned.
    cleaned=ps(["-File",str(scripts/"bootstrap.ps1"),"-CleanupOnly"],env=env)
    assert cleaned.returncode == 0, cleaned.stderr
    assert not (root/".runtime/bin").exists()
    ref=tmp_path/"reference-CPython"
    for phase in ("one","two"):
        put(ref/"Lib"/f"managed-{phase}.py", b"from CPython")
    catalog=tmp_path/"reference.json"; bp.write_reference(ref, catalog)
    monkeypatch.setattr(bp, "reference", lambda: frozenset(json.loads(catalog.read_bytes())["files"]))
    # Pre-existing user venv, even if empty, cannot be claimed by this installer.
    pre=root/".runtime/venv"; pre.mkdir(parents=True)
    first=ps(["-File",str(wrapper)],env=dict(env, CLASSCUE_TEST_PASS="one"))
    # The first intentional failure is the fixture uv's nonzero sync, NOT a failure
    # to load the native helper / get a DOS path / start the offline installer.
    diagnostic=first.stdout+"\n"+first.stderr
    assert "Cannot initialize first-launch inventory" not in diagnostic, diagnostic
    assert "Cannot track first-launch ownership" not in diagnostic, diagnostic
    assert first.returncode != 0 and "Python setup failed" in diagnostic, diagnostic
    base=root/".runtime/python"; uv=root/".runtime/bin/uv.exe"; lib=base/"cpython-3.12.10-windows-x86_64-none/Lib"; early=lib/"managed-one.py"
    first_files, first_dirs=bi.inventory(root)
    assert {uv, early} <= first_files and pre not in first_dirs, (first.stdout, first.stderr, first_files)
    private=put(base/"personal.py"); modified=early
    modified.write_bytes(b"hand edited after interruption")
    # Simulated hard exit in the previous stage, before a second file receipt existed:
    # its first sight on retry is untrusted even though its containing directory is ours.
    unproved=put(base/"unfinished-unknown.dll")
    second=ps(["-File",str(wrapper)],env=dict(env, CLASSCUE_TEST_PASS="two"))
    assert second.returncode != 0  # the synthetic interpreter refuses the later GTCRN check
    new=lib/"managed-two.py"
    files, dirs=bi.inventory(root)
    assert {uv,new} <= files and {private,unproved,modified,pre/"Scripts/python.exe",lib/"personal.py",base/"my lecture notes.txt"}.isdisjoint(files), (second.stdout, second.stderr, files)
    assert base in dirs and pre not in dirs
    assert "Python setup failed" not in second.stderr
    plan=uninstall.build_plan(root)
    assert new.relative_to(root).as_posix() in plan["files"] and ".runtime/bin/uv.exe" in plan["files"]
    assert ".runtime/python/personal.py" not in plan["files"] and ".runtime/venv/Scripts/python.exe" not in plan["files"]


def test_even_mid_install_files_require_trusted_wheel_or_reference(install, tmp_path, monkeypatch):
    import base64
    import csv
    root=install
    # Only the actual locked package can attest its files. This fixture tests the reader
    # directly; it does not modify a real installation's signed uv.lock or delete anything.
    (root/"uv.lock").write_text('[[package]]\nname="demo"\nversion="1.0"\n', encoding="utf-8")
    venv=root/".runtime/venv"; scope=venv/"Lib/site-packages"
    pkg=put(scope/"demo/main.py", b"actual installed bytes")
    manual=put(scope/"demo/handwritten.py", b"same extension, not from wheel")
    private=put(venv/"my notes.txt", b"lessons")
    fake=put(scope/"demo/other.py", b"wrong bytes")
    meta=put(scope/"demo-1.0.dist-info/METADATA", b"Metadata-Version: 2.1\nName: demo\nVersion: 1.0\n\n")
    record=scope/"demo-1.0.dist-info/RECORD"
    def wh(d):
        return "sha256="+base64.urlsafe_b64encode(hashlib.sha256(d).digest()).decode().rstrip("=")
    with record.open("w",encoding="utf-8",newline="") as fp:
        out=csv.writer(fp)
        for it, content in ((pkg,pkg.read_bytes()),(meta,meta.read_bytes()),(fake,b"installer bytes")):
            out.writerow((it.relative_to(scope).as_posix(), wh(content), str(len(content))))
        out.writerow((record.relative_to(scope).as_posix(), "", ""))
    nt=uuid4().hex; v_owner=_record(root,"venv","owner",nt,{})
    rows={p.relative_to(venv).as_posix():stamp(p) for p in (pkg,manual,private,fake,meta,record)}
    v_delta=_record(root,"venv","done",nt,rows)
    assert bi.inventory(root)[0] == {v_owner,v_delta,pkg,meta,record}

    python=root/".runtime/python"
    dist=python/"cpython-3.12.10-windows-x86_64-none"
    real=put(dist/"Lib/email/utils.py",b"from real distribution\r\n")
    stranger=put(dist/"Lib/email/my-notes.py",b"from real distribution\r\n")
    different=put(dist/"Lib/zipfile.py",b"modified code")
    put(tmp_path/"ref/Lib/email/utils.py",b"from real distribution\n")
    put(tmp_path/"ref/Lib/zipfile.py",b"upstream code")
    catalog=tmp_path/"catalog.json"
    bp.write_reference(tmp_path/"ref",catalog)
    marks=frozenset(json.loads(catalog.read_bytes())["files"])
    monkeypatch.setattr(bp,"reference",lambda:marks)
    owner=uuid4().hex
    _record(root,"python","owner",owner,{})
    _record(root,"python","done",owner,{f.relative_to(python).as_posix():stamp(f) for f in (real,stranger,different)})
    files,_=bi.inventory(root)
    assert real in files and {stranger,different,manual,private,fake}.isdisjoint(files)
    # No reference on the installed machine? Do not adopt even the familiar-looking name.
    monkeypatch.setattr(bp,"reference",lambda:frozenset())
    assert real not in bi.inventory(root)[0]


def test_known_activation_script_requires_pristine_template_in_our_venv(tmp_path):
    reference=tmp_path/"release/venv"; actual=tmp_path/"课堂 示例/.runtime/venv"
    rel="@venv/Scripts/activate"
    def script(base, extra=b""):
        return put(base/"Scripts/activate", b"VIRTUAL_ENV='"+str(base).encode()+b"'\nPROMPT=classroom-video-study\n"+extra)
    expected=bp._catalog_id(rel,script(reference))
    assert bp._catalog_id(rel,script(actual)) == expected
    assert bp._catalog_id(rel,script(actual,b"# my custom activation\n")) != expected


@pytest.mark.skipif(os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true"
                    or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted",
                    reason="real uv-managed Windows CPython and removal only on disposable hosted Windows")
def test_managed_windows_cpython_and_wheel_leave_no_known_payload(install, tmp_path, monkeypatch, capsys):
    import base64
    import csv
    import io
    import sys
    import time
    import tomllib
    import zipfile
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from classcue.updates.security import digest, sign
    from scripts.build_uninstaller import managed_reference

    root=install
    uv=shutil.which("uv")
    assert uv, "real uv CLI must be available on the Windows runner"
    catalog=tmp_path/"catalog.json"
    reference_distribution=managed_reference(tmp_path/"pristine", catalog, ROOT)
    marks=frozenset(json.loads(catalog.read_bytes())["files"])
    monkeypatch.setattr(bp,"reference",lambda:marks)  # in the release this same file lives in the frozen EXE
    wheel=tmp_path/"example_cue-1.0-py3-none-any.whl"
    di="example_cue-1.0.dist-info"
    payload={"example_cue/__init__.py":b"value = 123\n",f"{di}/METADATA":b"Metadata-Version: 2.1\nName: example-cue\nVersion: 1.0\n",
             f"{di}/WHEEL":b"Wheel-Version: 1.0\nGenerator: classcue-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    rows=io.StringIO(); writer=csv.writer(rows)
    for name,data in payload.items():
        writer.writerow([name,"sha256="+base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("="),len(data)])
    writer.writerow([f"{di}/RECORD","",""])
    payload[f"{di}/RECORD"]=rows.getvalue().encode()
    with zipfile.ZipFile(wheel,"w") as z:
        for n,b in payload.items(): z.writestr(n,b)
    project_name=tomllib.loads((ROOT/"pyproject.toml").read_text(encoding="utf-8"))["project"]["name"]
    (root/"pyproject.toml").write_text(f'[project]\nname="{project_name}"\nversion="1.0"\nrequires-python=">=3.12,<3.13"\n'
                                      'dependencies=["example-cue @ '+wheel.as_uri()+'"]\n',encoding="utf-8")
    (root/"uv.lock").unlink()  # synthetic placeholder only
    runtime=root/".runtime"; runtime.mkdir()
    scripts=root/"scripts"
    for name in ("bootstrap_receipts.ps1","uninstall_entries.cs"):
        shutil.copyfile(ROOT/"scripts"/name,scripts/name)
    shell=tmp_path/"install-real.ps1"
    shell.write_text('''
$ErrorActionPreference="Stop"
$ProjectRoot=$env:CC_TEST_PROJECT
$RuntimeRoot=Join-Path $ProjectRoot ".runtime"
. (Join-Path $ProjectRoot 'scripts/bootstrap_receipts.ps1')
$steps=@(Start-BootstrapInventory @('python','venv'))
& $env:CC_TEST_UV python install 3.12 --no-bin --no-registry --install-dir $env:UV_PYTHON_INSTALL_DIR
if ($LASTEXITCODE -ne 0) { throw 'real managed CPython installation failed' }
& $env:CC_TEST_UV lock --managed-python --offline --python 3.12 --project $ProjectRoot
if ($LASTEXITCODE -ne 0) { throw 'offline fixture lock failed' }
& $env:CC_TEST_UV sync --managed-python --frozen --offline --python 3.12 --no-install-project --project $ProjectRoot
if ($LASTEXITCODE -ne 0) { throw 'offline wheel install failed' }
[IO.File]::WriteAllText((Join-Path $env:UV_PROJECT_ENVIRONMENT 'Lib/site-packages/example_cue/personal.py'),'hand-placed')
[IO.File]::WriteAllText((Join-Path $env:UV_PYTHON_INSTALL_DIR 'lecture.txt'),'hand-placed')
Finish-BootstrapInventory $steps $true
''',encoding="utf-8-sig")
    env={k:v for k,v in os.environ.items() if not k.startswith("UV_")}
    env.update(CC_TEST_PROJECT=str(root),CC_TEST_UV=uv,UV_CACHE_DIR=str(tmp_path/"app-uv-cache"),UV_NO_CONFIG="1",
               UV_PYTHON_BIN_DIR=str(tmp_path/"app-bin"),UV_PYTHON_INSTALL_DIR=str(runtime/"python"),
               UV_PROJECT_ENVIRONMENT=str(runtime/"venv"))
    result=subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-File",str(shell)],
                          cwd=root,env=env,capture_output=True,text=True,errors="replace",timeout=360)
    assert result.returncode==0, (result.stdout, result.stderr)
    # Issue a fresh test-only signed fixture receipt for the synthetic pyproject/lock.
    key=Ed25519PrivateKey.generate()
    private=base64.b64encode(key.private_bytes_raw()).decode(); public=base64.b64encode(key.public_key().public_bytes_raw()).decode()
    cfg=json.loads((root/"release_config.json").read_bytes()); cfg["public_key"]=public
    (root/"release_config.json").write_text(json.dumps(cfg),encoding="utf-8")
    signed=json.loads((root/uninstall.MARKER).read_bytes())["payload"]
    for n in ["release_config.json","uv.lock","pyproject.toml"]: signed["files"][n]=digest(root/n)
    (root/uninstall.MARKER).write_text(json.dumps(sign(signed,private)),encoding="utf-8")
    monkeypatch.setattr(uninstall,"OFFICIAL_KEY",public)
    dist=runtime/"python"/reference_distribution.name; venv=runtime/"venv"
    targets={dist/"python.exe",dist/"python312.dll",dist/"Lib/encodings/__init__.py",
             venv/"Lib/site-packages/example_cue/__init__.py",venv/"pyvenv.cfg"}
    targets.update(venv/"Scripts"/leaf for leaf in ("activate", "activate.bat", "activate.csh", "activate.fish",
                                               "activate.nu", "activate.ps1", "activate.xsh", "activate_this.py"))
    assert all(f.is_file() for f in targets)
    private_files={runtime/"python/lecture.txt",venv/"Lib/site-packages/example_cue/personal.py"}
    plan=uninstall.build_plan(root)
    planned={root/name for name in plan["files"]}
    assert targets <= planned and private_files.isdisjoint(planned)
    # Exercise the same real PowerShell worker as the external uninstall matrix. No global install
    # is created. No developer's machine can execute this case.
    stage=tmp_path/"ClassCue-Uninstall-bootstrap-fixture"; stage.mkdir()
    for name in ("uninstall_worker.ps1","uninstall_entries.cs"):
        shutil.copyfile(ROOT/"scripts"/name,stage/name)
    wire=(json.dumps(plan,ensure_ascii=True)+"\n").encode("ascii")
    host=subprocess.Popen([sys.executable,"-c","import sys;sys.stdin.readline()"],stdin=subprocess.PIPE)
    helper=subprocess.Popen(["powershell.exe","-NoProfile","-STA","-ExecutionPolicy","Bypass","-File",
                             str(stage/"uninstall_worker.ps1"),str(host.pid),"-QuietResult"],stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,cwd=tmp_path)
    def wait_for(path):
        until=time.monotonic()+300
        while not path.is_file():
            if helper.poll() is not None:
                pytest.fail(f"Windows worker stopped: {helper.stderr.read()[-1800:]!r}")
            if time.monotonic()>until: pytest.fail("Windows cleanup timed out")
            time.sleep(.15)
    try:
        helper.stdin.write(wire); helper.stdin.flush(); wait_for(stage/"ready")
        (root/uninstall.PENDING).write_text(stage.name,encoding="ascii")
        helper.stdin.write(wire+b"CONFIRM\n"); helper.stdin.close(); wait_for(stage/"armed")
        host.stdin.close(); host.wait(timeout=10)
        assert helper.wait(timeout=360)==0, helper.stderr.read()[-1800:]
    finally:
        for proc in (host,helper):
            if proc.poll() is None: proc.terminate(); proc.wait(timeout=15)
    assert all(not p.exists() for p in targets)
    assert all(p.read_bytes()==b"hand-placed" for p in private_files)
    with capsys.disabled():
        leftovers=[p for base in (runtime/"python",venv) if base.exists() for p in base.rglob("*") if p.is_file()]
        uv_version=subprocess.check_output([uv, "--version"],text=True).strip()
        print(f"ClassCue Windows {uv_version}, {reference_distribution.name}: "
              "managed interpreter, DLL, stdlib, standard activation scripts and locked wheel physically removed; "
              f"two hand-placed files preserved; remaining {len(leftovers)} files, "
              f"{sum(p.stat().st_size for p in leftovers)} bytes. "
              f"Sample remaining: {[str(p.relative_to(runtime)) for p in leftovers[:12]]}")
