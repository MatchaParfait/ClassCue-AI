"""Actual external EXE/Setup tests on an isolated Windows desktop, never a personal session."""
import base64
from contextlib import closing
import ctypes
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
from uuid import uuid4
from zipfile import ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import pytest

from classcue.desktop import uninstall as core
from classcue.updates.security import digest, sign
from scripts.uninstall_exe import confirmation, function
from tests.test_complete_uninstall import _install_windows_fixture, put

ROOT = Path(__file__).resolve().parents[1]
HOSTED = os.name == "nt" and os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"


def test_uninstall_warning_names_only_copy_and_distinguishes_preservation():
    full = confirmation({"complete":True,"external":["X:/my courses"]})
    assert "唯一一份" in full and "备份" in full and "永久删除" in full
    assert "X:/my courses" in full
    keep = confirmation({"complete":False})
    assert "模型都保留" in keep and "永久" not in keep


@pytest.fixture(scope="module")
def external_bundle(tmp_path_factory):
    from scripts.build_uninstaller import build
    scratch = tmp_path_factory.mktemp("external-uninstall")
    key = Ed25519PrivateKey.generate()
    private = base64.b64encode(key.private_bytes_raw()).decode()
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    exe = build(ROOT, scratch / "artifact", preview_key=public)
    source = scratch / "payload"
    cfg = json.dumps({"repository": core.REPOSITORY,"public_key":public,"data_schema":1})
    put(source / "release_config.json", cfg.encode())
    for relative in ("scripts/uninstall_worker.ps1", "scripts/uninstall_entries.cs", "assets/desktop.ico"):
        put(source / relative, (ROOT / relative).read_bytes())
    put(source / "scripts/desktop_launcher.vbs", b"' Fixture: must never run\n")
    put(source / "scripts/Uninstall.exe", exe.read_bytes())
    put(source / "pyproject.toml", b'[project]\nversion = "1.2.0"\n')
    put(source / "uv.lock", b"version = 1\n")
    put(source / "frontend/dist/index.html",b"<h1>Uninstall fixture</h1>")

    files = {p.relative_to(source).as_posix(): digest(p) for p in source.rglob("*") if p.is_file()}
    marker = sign({"schema":1,"version":"1.2.0","repository":core.REPOSITORY,"data_schema":1,"files":files}, private)
    # Preflight the identical read/validation used by the frozen planner, not
    # just the builder, before spending time driving Windows UI.
    put(source / core.MARKER, json.dumps(marker).encode())
    assert core.read_record(source,core.MARKER,json.loads(cfg))["files"] == files
    zipped = scratch / "test.zip"
    with ZipFile(zipped, "w") as bundle:
        for p in source.rglob("*"):
            if p.is_file():
                bundle.write(p,p.relative_to(source).as_posix())
    return source, zipped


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
    ("zip","complete"), ("zip","preserve"), ("zip","cancel"), ("zip","migrated"),
    ("setup","complete"), ("setup","preserve"), ("setup","cancel"),
    ("setup","silent"), ("setup","legacy"), ("setup","corrupt"),
])
def test_real_external_uninstall(tmp_path, external_bundle, channel, action, capsys):
    import winreg
    source, zipped = external_bundle
    if channel == "setup":
        root = _install_windows_fixture(tmp_path, source)
    else:
        root = tmp_path / "中文 解压"
        with ZipFile(zipped) as package:
            package.extractall(root)
    control = WindowsDesktop()
    legacy_receipt = root / core.SETUP_RECORD
    reg_flags = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
    entry=None
    if channel == "setup":
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,core.REGKEY,0,reg_flags) as key:
            entry=winreg.QueryValueEx(key,"UninstallString")[0].strip('"')
        assert Path(entry) == root / "unins000.exe"
        if action == "legacy":
            legacy_receipt.unlink()
        elif action == "corrupt":
            legacy_receipt.write_bytes(b"bad receipt, not authorized for removal")
    settings = put(root/"data/desktop_settings.json", b"{}")
    library = put(root/"data/library/project.db")
    library.unlink()
    course = put(root/"data/library/videos/课程 副本.mp4")
    neighbor = put(root/"data/library/videos/我的 原件.mp4")
    personal = put(tmp_path/"外部 原片.mp4")
    export = put(root/"我的 导出.mp4")
    model = put(root/"models/外部共享 资料.bin")
    from classcue.video_transcription.models import MODELS
    selected_model=next(iter(MODELS.values()))
    target=root/"models/asr"/selected_model.id
    addressed=f"{selected_model.repositories[0][0]}/fixture.bin"
    library_model=put(target/addressed)
    put(target/"ready.json",json.dumps({"repositories":dict(selected_model.repositories),
        "files":{addressed:library_model.stat().st_size},"sha256":{addressed:digest(library_model)}}).encode())
    with closing(sqlite3.connect(library)) as db, db:
        db.execute("CREATE TABLE videos(video_path,content_hash)")
        db.executemany("INSERT INTO videos VALUES(?,?)",[(str(p), digest(p)) for p in (course, personal)])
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
        proc=control.spawn(command,tmp_path,env)
        if action == "silent":
            assert proc.wait(timeout=65)==0
        elif action == "legacy":
            hwnd,items=control.window("Windows 常规卸载",classic=True)
            yes=next(text.replace("&","") for _,text,kind in items
                     if "BUTTON" in kind.upper() and text.replace("&","") in {"Yes","是","是(Y)"})
            control.click(hwnd,yes)
            assert proc.wait(timeout=65)==0
        else:
            hwnd, items=control.window("彻底卸载 ClassCue-AI")
            assert "仅卸载程序，保留课程、设置和模型" not in {title for _,title,_ in items}
            if action == "corrupt":
                control.click(hwnd,"继续彻底卸载")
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
                with capsys.disabled():
                    print("ClassCue external uninstall: setup / corrupt receipt refused")
                return
            if action == "preserve":
                control.click(hwnd,"高级选项…")
                control.window("仅卸载程序，保留课程、设置和模型")
                control.click(hwnd,"仅卸载程序，保留课程、设置和模型")
                hwnd,_=control.window("模型都保留",classic=True)
            else:
                control.click(hwnd,"继续彻底卸载")
                hwnd,_=control.window("库内视频可能是唯一一份",classic=True)
            assert course.exists() and library.exists() and owned.exists()
            if action == "cancel":
                owner=control.owner_process(hwnd)
                try:
                    control.message(hwnd,7)
                    assert owner.wait(timeout=20)==2
                    if channel=="zip":
                        assert proc.wait(timeout=20)==2
                finally:
                    owner.close()
                assert not any(title=="卸载 ClassCue-AI" for _,title,_ in control.elements())
                assert owned.exists() and course.exists() and library.exists()
                assert not (root/core.PENDING).exists()
            else:
                late=put(root/"确认前后新放入的私人物品.txt")
                control.message(hwnd,6)
                hwnd,_=control.window("此安装已经卸载" if action in {"complete","migrated"} else "程序已经卸载",classic=True)
                assert late.is_file()
                assert not list((Path(env["LOCALAPPDATA"])/"ClassCue-AI-Uninstall").glob("ClassCue-Uninstall-*"))
                # The result is already committed and its helper files are
                # gone. Dismiss only this success notice; it is not consent.
                control.u.PostMessageW(w.HWND(hwnd),0x10,0,0)
                if control.u.IsWindow(w.HWND(hwnd)):
                    control.message(hwnd,1)
        if action != "cancel":
            assert not owned.exists()
            if action=="complete":
                assert not library.exists() and not course.exists() and not settings.exists() and not library_model.exists()
            elif action=="migrated":
                assert library.is_file() and course.is_file() and not library_model.exists()
                assert (root/"data/asr_storage.json").is_file()
                with closing(sqlite3.connect(uploaded)) as migrated:
                    assert Path(migrated.execute("SELECT video_path FROM videos WHERE content_hash=?", (digest(course),)).fetchone()[0]).read_bytes()==b"test"
                assert (uploaded.parent.parent/"config/desktop_settings.json").is_file()
            else:
                assert library.is_file() and course.is_file() and settings.is_file() and library_model.is_file()
            if action not in {"silent","legacy"}:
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
        assert neighbor.is_file() and personal.is_file() and export.is_file() and model.is_file()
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
