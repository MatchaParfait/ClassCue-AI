import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from scripts.prepare_desktop_host import prepare_host


ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows desktop host")


@pytest.fixture
def installation(tmp_path):
    project = tmp_path / "installation with spaces \u8bfe\u5802"
    (project / "scripts").mkdir(parents=True)
    (project / "assets").mkdir()
    for name in ("scripts/desktop_host.cs", "assets/desktop.ico", "pyproject.toml"):
        shutil.copy2(ROOT / name, project / name)
    return project


def test_host_embeds_python_and_preserves_worker_interpreter(installation):
    project = installation
    (project / "scripts/desktop_app.py").write_text(
        '''
import ctypes
import json
from pathlib import Path
import subprocess
import sys
import webview
import clr

image = ctypes.create_unicode_buffer(32768)
ctypes.windll.kernel32.GetModuleFileNameW(None, image, len(image))
child = subprocess.check_output(
    [sys.executable, "-c", "import sys; print(sys.prefix)"],
    text=True, creationflags=subprocess.CREATE_NO_WINDOW,
).strip()
Path("result.json").write_text(json.dumps({
    "image": image.value, "executable": sys.executable, "prefix": sys.prefix,
    "arguments": sys.argv[1:], "child_prefix": child,
}), encoding="utf-8")
sys.exit(17)
''', encoding="ascii",
    )
    host = prepare_host(project)
    first_modified = host.stat().st_mtime_ns
    assert prepare_host(project) == host
    assert host.stat().st_mtime_ns == first_modified
    result = subprocess.run(
        [str(host), "--desktop", "--action", "restart"],
        cwd=project.parent, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert result.returncode == 17
    captured = json.loads((project / "result.json").read_text(encoding="utf-8"))
    assert Path(captured["image"]) == host
    assert Path(captured["executable"]).resolve() == Path(sys.executable).with_name("pythonw.exe").resolve()
    assert Path(captured["prefix"]).resolve() == Path(sys.prefix).resolve()
    assert captured["child_prefix"] == captured["prefix"]
    assert captured["arguments"] == ["--action", "restart"]


def test_rebuild_repairs_binary_and_updates_source(installation):
    host = prepare_host(installation)
    host.write_bytes(b"damaged executable")
    prepare_host(installation)
    assert host.read_bytes().startswith(b"MZ")
    source = installation / "scripts/desktop_host.cs"
    source.write_text(source.read_text(encoding="utf-8") + "\n// build change\n", encoding="utf-8")
    previous = host.stat().st_mtime_ns
    time.sleep(.02)
    prepare_host(installation)
    assert host.stat().st_mtime_ns != previous
    (host.parent / "build.json").write_text("null", encoding="utf-8")
    prepare_host(installation)
    assert json.loads((host.parent / "build.json").read_text(encoding="utf-8"))["exe"]


def test_invalid_host_arguments_do_not_run_application(installation):
    host = prepare_host(installation)
    result = subprocess.run(
        [str(host), "--desktop", "--action", "unknown"],
        timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert result.returncode == 2


def test_hidden_shortcut_displays_preparation_window(installation):
    import ctypes
    from ctypes import wintypes

    shutil.copy2(ROOT / "scripts/desktop_launcher.vbs", installation / "scripts/desktop_launcher.vbs")
    bootstrap = (ROOT / "scripts/desktop_bootstrap.ps1").read_text(encoding="utf-8-sig")
    parameters, body = bootstrap.split("\n", 1)
    # Observe the real failure UI in the fixture copy, without changing application behavior.
    run_form = "    [Windows.Forms.Application]::Run($Form)"
    assert body.count(run_form) == 1
    body = body.replace(
        run_form,
        '''
    $Retry.Add_VisibleChanged({
        if ($script:StartupFailed -and $Retry.Visible) {
            [IO.File]::WriteAllText((Join-Path $PSScriptRoot "../close-ready.txt"),
                "$($Form.Handle.ToInt64())" + [Environment]::NewLine)
        }
    })
    $Form.Add_FormClosing({
        param($Sender, $CloseEvent)
        [IO.File]::WriteAllText((Join-Path $PSScriptRoot "../close-canceled.txt"), "$($CloseEvent.Cancel)")
    })
''' + run_form,
    )
    (installation / "scripts/desktop_bootstrap.ps1").write_text(
        parameters + '\n[IO.File]::WriteAllText((Join-Path $PSScriptRoot "../bootstrap.pid"), '
        '"$PID" + [Environment]::NewLine)\n' + body,
        encoding="utf-8-sig",
    )
    (installation / "scripts/prepare_desktop.ps1").write_text(
        '''
$Parent = [int][IO.File]::ReadAllText((Join-Path $PSScriptRoot "../bootstrap.pid"))
$Bootstrap = [Diagnostics.Process]::GetProcessById($Parent)
$Window = if ($Bootstrap.MainWindowTitle -ceq "ClassCue-AI") { $Bootstrap.MainWindowHandle.ToInt64() } else { 0 }
[IO.File]::WriteAllText((Join-Path $PSScriptRoot "../first-window.txt"), "$Window" + [Environment]::NewLine)
exit 1
''', encoding="ascii",
    )
    subprocess.run(
        ["wscript.exe", str(installation / "scripts/desktop_launcher.vbs")],
        check=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
    )

    def wait_for_number(name, deadline):
        record = installation / name
        while time.monotonic() < deadline:
            if record.exists():
                value = record.read_text(encoding="utf-8")
                if value.endswith("\n") and value[:-1].isdigit():
                    return int(value)
            time.sleep(.05)
        raise AssertionError(f"Startup did not write a complete {name}")

    pid = wait_for_number("bootstrap.pid", time.monotonic() + 15)
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.IsWindowVisible.restype = wintypes.BOOL
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.PostMessageW.restype = wintypes.BOOL
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100001, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        startup_deadline = time.monotonic() + 15
        first_window = wait_for_number("first-window.txt", startup_deadline)
        assert first_window, "The hidden launcher must show its preparation window before running preparation"

        # Preparation may still be running when the stub publishes the first handle.
        # Use the handle reported by the real failure UI, within the same startup budget.
        window = wait_for_number("close-ready.txt", startup_deadline)
        owner = wintypes.DWORD()
        if not user.GetWindowThreadProcessId(window, ctypes.byref(owner)):
            raise ctypes.WinError(ctypes.get_last_error())
        assert owner.value == pid and user.IsWindowVisible(window), "The preparation failure window is not visible"
        if not user.PostMessageW(window, 0x0010, 0, 0):  # WM_CLOSE
            raise AssertionError(f"Could not post WM_CLOSE: {ctypes.WinError(ctypes.get_last_error())}")
        result = kernel.WaitForSingleObject(handle, 5000)
        if result == 0xFFFFFFFF:  # WAIT_FAILED
            raise ctypes.WinError(ctypes.get_last_error())
        if result != 0:  # WAIT_OBJECT_0
            record = installation / "close-canceled.txt"
            canceled = record.read_text(encoding="utf-8") if record.exists() else "no FormClosing event"
            pytest.fail(f"The preparation window did not close after WM_CLOSE (close canceled: {canceled})")
    finally:
        if kernel.WaitForSingleObject(handle, 0) == 0x102:  # WAIT_TIMEOUT
            kernel.TerminateProcess(handle, 1)
            kernel.WaitForSingleObject(handle, 5000)
        kernel.CloseHandle(handle)


@pytest.mark.parametrize("action", ["activate", "restart"])
def test_existing_launcher_routes_to_host(installation, action):
    project = installation
    host = prepare_host(project)
    shutil.copy2(ROOT / "scripts/desktop_launcher.vbs", project / "scripts/desktop_launcher.vbs")
    (project / ".runtime/desktop_instance.json").write_text("{}", encoding="ascii")
    script = "desktop_activate.py" if action == "activate" else "desktop_app.py"
    (project / "scripts" / script).write_text(
        'import ctypes, json, sys\n'
        'from pathlib import Path\n'
        'image = ctypes.create_unicode_buffer(32768)\n'
        'ctypes.windll.kernel32.GetModuleFileNameW(None, image, len(image))\n'
        'Path("launch.json").write_text(json.dumps([image.value, sys.argv[1:]]))\n',
        encoding="ascii",
    )
    subprocess.run(
        ["cscript.exe", "//nologo", str(project / "scripts/desktop_launcher.vbs"), action],
        cwd=project.parent, capture_output=True, check=True, timeout=10,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    deadline = time.monotonic() + 10
    while not (project / "launch.json").exists() and time.monotonic() < deadline:
        time.sleep(.05)
    image, arguments = json.loads((project / "launch.json").read_text())
    assert Path(image) == host
    assert arguments == ([] if action == "activate" else ["--action", "restart"])


@pytest.mark.parametrize("arguments", [[], ["--activate"]])
@pytest.mark.parametrize("broken_runtime", ["missing_record", "missing_interpreter", "missing_library"])
def test_activation_recovers_stale_runtime_through_preparation(installation, arguments, broken_runtime):
    host = prepare_host(installation)
    runtime = host.parent / "python-runtime.txt"
    if broken_runtime == "missing_record":
        runtime.unlink()
    else:
        paths = runtime.read_text(encoding="utf-8").splitlines()
        paths[0 if broken_runtime == "missing_interpreter" else 1] = str(installation / "missing.exe")
        runtime.write_text("\n".join(paths) + "\n", encoding="utf-8")
    (installation / ".runtime/desktop_instance.json").write_text("{}", encoding="ascii")
    (installation / "scripts/desktop_bootstrap.ps1").write_text(
        '[IO.File]::WriteAllText((Join-Path $PSScriptRoot "../prepared.json"), \'{"prepared":true}\')',
        encoding="ascii",
    )
    result = subprocess.run([str(host), *arguments], timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode == 0
    prepared = installation / "prepared.json"
    deadline = time.monotonic() + 10
    while not prepared.exists() and time.monotonic() < deadline:
        time.sleep(.05)
    assert json.loads(prepared.read_text()) == {"prepared": True}


@pytest.mark.parametrize("action", ["exit", "restart"])
def test_stale_host_runtime_preserves_legacy_control_action(installation, action):
    host = prepare_host(installation)
    (host.parent / "python-runtime.txt").unlink()
    environment = installation / ".venv"
    (environment / "Scripts").mkdir(parents=True)
    shutil.copy2(Path(sys.executable).with_name("pythonw.exe"), environment / "Scripts/pythonw.exe")
    (environment / "pyvenv.cfg").write_text(f"home = {sys.base_prefix}\n", encoding="utf-8")
    (installation / "scripts/desktop_app.py").write_text(
        'import json, sys\nfrom pathlib import Path\n'
        'Path("control.json").write_text(json.dumps(sys.argv[1:]))\n',
        encoding="ascii",
    )
    result = subprocess.run(
        [str(host), "--desktop", "--action", action], timeout=10,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert result.returncode == 0
    record = installation / "control.json"
    deadline = time.monotonic() + 10
    while not record.exists() and time.monotonic() < deadline:
        time.sleep(.05)
    assert json.loads(record.read_text()) == ["--action", action]


def test_launcher_restart_without_instance_creates_visible_host_window(installation):
    import ctypes
    from ctypes import wintypes

    host = prepare_host(installation)
    shutil.copy2(ROOT / "scripts/desktop_launcher.vbs", installation / "scripts/desktop_launcher.vbs")
    (installation / "scripts/desktop_app.py").write_text(
        '''
import ctypes, json, os
from pathlib import Path
from ctypes import wintypes
import clr
clr.AddReference("System.Windows.Forms")
from System.Windows.Forms import Application, Form

user = ctypes.windll.user32
user.IsWindowVisible.argtypes = [wintypes.HWND]
form = Form()
state = {}
def shown(sender, event):
    state.update(pid=os.getpid(), visible=bool(user.IsWindowVisible(form.Handle.ToInt64())))
    form.Close()
form.Shown += shown
Application.Run(form)
Path("visibility.json").write_text(json.dumps(state))
''', encoding="ascii",
    )
    subprocess.run(
        ["cscript.exe", "//nologo", str(installation / "scripts/desktop_launcher.vbs"), "restart"],
        capture_output=True, check=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    record = installation / "visibility.json"
    deadline = time.monotonic() + 15
    while not record.exists() and time.monotonic() < deadline:
        time.sleep(.05)
    state = json.loads(record.read_text())
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, state["pid"])
    if handle:
        try:
            assert kernel.WaitForSingleObject(handle, 10000) == 0
        finally:
            kernel.CloseHandle(handle)
    assert state["visible"]
