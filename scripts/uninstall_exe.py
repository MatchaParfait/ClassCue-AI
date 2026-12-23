"""The external, offline Windows uninstall entry point (frozen into Uninstall.exe)."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import ctypes
from ctypes import wintypes as w
import json
from pathlib import Path
import os
import re
import subprocess
import sys

from classcue.desktop import uninstall as core

TITLE = "卸载 ClassCue-AI"
EXIT_CANCEL = 2
SYNCHRONIZE = 0x100000
QUERY_LIMITED = 0x1000
CLOSE = 0


def win32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def function(library, name, result, *args):
    f = getattr(library, name)
    f.restype, f.argtypes = result, args
    return f


class Process:
    def __init__(self, pid):
        k = win32()
        self.handle = function(k, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)(
            SYNCHRONIZE | QUERY_LIMITED, False, pid
        )
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        function(win32(), "CloseHandle", w.BOOL, w.HANDLE)(self.handle)

    def image(self):
        size = w.DWORD(32768)
        value = ctypes.create_unicode_buffer(size.value)
        if not function(win32(), "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD,
                        w.LPWSTR, ctypes.POINTER(w.DWORD))(self.handle, 0, value, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return Path(value.value)

    def parent(self):
        class Basic(ctypes.Structure):
            _fields_ = [("reserved", ctypes.c_void_p), ("peb", ctypes.c_void_p),
                        ("other", ctypes.c_void_p * 2), ("pid", ctypes.c_size_t),
                        ("parent_pid", ctypes.c_size_t)]
        info = Basic()
        query = function(ctypes.WinDLL("ntdll"), "NtQueryInformationProcess", ctypes.c_long,
                         w.HANDLE, w.ULONG, ctypes.c_void_p, w.ULONG, ctypes.c_void_p)
        if query(self.handle, 0, ctypes.byref(info), ctypes.sizeof(info), None) != 0 or not info.parent_pid:
            raise OSError("无法核对卸载进程的来源。")
        return int(info.parent_pid)

    def running(self):
        status = function(win32(), "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)(self.handle, 0)
        if status not in {0, 258}:
            raise ctypes.WinError(ctypes.get_last_error())
        return status == 258

    def created(self):
        values = [w.FILETIME() for _ in range(4)]
        times = function(win32(), "GetProcessTimes", w.BOOL, w.HANDLE, *([ctypes.POINTER(w.FILETIME)] * 4))
        if not times(self.handle, *(ctypes.byref(v) for v in values)):
            raise ctypes.WinError(ctypes.get_last_error())
        return str((values[0].dwHighDateTime << 32) | values[0].dwLowDateTime)

    def wait(self):
        if function(win32(), "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)(self.handle, 45000) != CLOSE:
            raise OSError("Windows 安装器还没有退出，未开始卸载。")


def inno_handoff(root, pid, event_name):
    if not re.fullmatch(r"Local\\ClassCue-Uninstall-\d+-\d+", event_name):
        raise ValueError("无效的 Windows 卸载交接。")
    with ExitStack() as stack:
        stage = stack.enter_context(Process(pid))
        original = stack.enter_context(Process(stage.parent()))
        if original.image() != root / "unins000.exe" or stage.image().is_relative_to(root):
            raise ValueError("卸载请求并非来自本副本的 Windows 安装器。")
        k = win32()
        get_event = function(k, "OpenEventW", w.HANDLE, w.DWORD, w.BOOL, w.LPCWSTR)
        close = function(k, "CloseHandle", w.BOOL, w.HANDLE)
        event = get_event(2, False, event_name)
        if not event:
            raise ctypes.WinError(ctypes.get_last_error())
        stack.callback(close, event)
        go_event = get_event(SYNCHRONIZE, False, event_name+"-go")
        if not go_event:
            raise ctypes.WinError(ctypes.get_last_error())
        stack.callback(close,go_event)
        if not function(k, "SetEvent", w.BOOL, w.HANDLE)(event):
            raise ctypes.WinError(ctypes.get_last_error())
        wait = function(k,"WaitForSingleObject",w.DWORD,w.HANDLE,w.DWORD)
        if wait(go_event, 30000) != CLOSE:
            raise OSError("未收到 Windows 安装器的交接确认。未开始卸载。")
        # No access to unins000.dat while Inno's second process still owns it.
        stage.wait()
        original.wait()


def message(text, *, confirm=False):
    user = ctypes.WinDLL("user32", use_last_error=True)
    box = function(user, "MessageBoxW", ctypes.c_int, w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT)
    # System font, no auto-yes, default button is No even for the recommended full mode.
    return box(None, text, TITLE, 0x134 if confirm else 0x30) == 6


def choose(root):
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    chooser = Path(sys._MEIPASS) / "uninstall_options.ps1"
    p = subprocess.run([str(ps), "-NoLogo", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                        "-File", str(chooser), str(root)], cwd=root.parent,
                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=1800)
    return {10: "complete", 11: "preserve", 12: None}[p.returncode]


def confirmation(plan):
    if not plan["complete"]:
        return ("仅移除本副本的程序、快捷方式和 Windows 卸载登记。课程数据库、已导入视频、设置、"
                "密钥和模型都保留，学习包也保留。\n\n确认继续？")
    where = "\n\n以下外置或自定义位置不会删除：\n" + "\n".join(plan["external"][:12]) if plan["external"] else ""
    changed = "\n\n下列文件已变化或无法核实，本次保留：\n" + "\n".join(plan["changed"][:12]) if plan.get("changed") else ""
    return ("将永久清除此副本的程序、课程数据库、已登记的托管视频、设置和密钥、确认属于本副本的模型、"
            "运行环境、缓存、日志、快捷方式和安装登记。\n\n"
            "本机按默认或手动选择的「移动到视频库」导入后，库内视频可能是唯一一份。请先另存备份，或改选保留资料。"
            "如果其他副本共用此处的模型或课程，也请先备份或改选高级保留。\n\n"
            "默认项目视频库内由本副本实际生成且未改动的学习包也会清理，请把需要的包先备份到项目外。\n"
            "自选导出目录中的文件、外部原片，以及外置、共享或无法核实归属的内容都会保留。"
            + where + changed + "\n\n已备份并确认永久删除？")


def close_running(root, *, include_settings=False):
    """Refuse to terminate apps. Treat an inaccessible active lock as busy."""
    k = win32()
    opening = function(k, "CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD,
                       ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE)
    closed = function(k, "CloseHandle", w.BOOL, w.HANDLE)
    active = "请先从托盘退出 ClassCue-AI，结束本软件的任务、更新或库访问，再运行卸载。"
    loc = core.clean_path(root / ".runtime/frontend_state.json")
    record = json.loads(loc.read_bytes()) if loc.is_file() else {}
    processes = {
        item["pid"]: item.get("created") for group in record.get("owned_processes",{}).values()
        for item in group
    }
    for pid in record.get("owned_pids",{}).values():
        processes.setdefault(pid,None)
    for pid, created in processes.items():
        if type(pid) is not int or pid <= 0:
            raise ValueError("不能核对本副本的服务身份。")
        try:
            with Process(pid) as saved:
                if saved.running() and (created is None or saved.created() == str(created)):
                    raise RuntimeError(active)
        except OSError as error:
            if getattr(error,"winerror",None) != 87:  # process no longer exists
                raise
    local = core.locations.read_configuration(root) if include_settings else {}
    alternate = record.get("data_root") or os.environ.get("CLASSROOM_DATA_ROOT") or local.get("library_data_dir")
    probes = [root / name for name in (".runtime/desktop_instance.lock",".runtime/frontend_start.lock",
                                      ".runtime/updates/install.lock","data/library/.project.db.backend.lock")]
    if alternate:
        db = Path(alternate)
        if not db.is_absolute():
            raise ValueError("不能核对外置库是否在使用。")
        probes.append(db / ".project.db.backend.lock")
    for probe in dict.fromkeys(probes):
        path = core.clean_path(probe)
        if not path.is_file():
            continue
        handle = opening(str(path), 0x80000000, 0, None, 3, 0x00200000, None)
        if handle in (None, ctypes.c_void_p(-1).value):
            raise OSError(active)
        closed(handle)


def run(argv):
    if os.name != "nt" or not getattr(sys, "frozen", False):
        raise RuntimeError("请从正式 Windows 包运行卸载入口。")
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--inno", type=int)
    parser.add_argument("--ready")
    args = parser.parse_args(argv)
    executable = core.clean_path(Path(sys.executable))
    if args.inno is not None:
        if args.inno <= 0 or not args.ready or executable.name != core.SETUP_BRIDGE:
            return EXIT_CANCEL
        root = executable.parent
        inno_handoff(root, args.inno, args.ready)
    else:
        if args.ready or executable.name != "Uninstall.exe" or executable.parent.name != "scripts":
            return EXIT_CANCEL
        root = executable.parents[1]
    if (root / core.PENDING).exists():
        raise ValueError("已有待处理的卸载。请在 %LOCALAPPDATA%\\ClassCue-AI-Uninstall 中打开对应的 Retry.cmd，不要重复运行。")
    version = core.setup_install(root)
    if args.inno is None and version is not None:
        raise ValueError("这是安装版。请从 Windows 设置或安装目录的 unins000.exe 启动。")
    if args.inno is not None and version is None:
        raise ValueError("当前 Windows 安装登记与此目录不匹配。")
    close_running(root)
    # PyInstaller sets a DLL search directory for the embedded interpreter.
    # System PowerShell must resolve its DLLs in the normal Windows locations.
    function(win32(), "SetDllDirectoryW", w.BOOL, w.LPCWSTR)(None)
    choice = choose(root)
    if choice is None:
        return EXIT_CANCEL
    full = choice == "complete"
    close_running(root, include_settings=full)
    plan = core.build_plan(root, version, include_data=full, include_models=full)
    # The PyInstaller child and its bootloader both use the installed EXE.
    # The detached worker waits for both handles, even after we exit.
    with Process(os.getpid()) as us, Process(us.parent()) as parent:
        launcher = us.parent() if parent.image() == executable else 0
        accepted = core.arm_external_uninstall(
            root, plan, lambda: message(confirmation(plan), confirm=True),
            launcher_parent=launcher, validate_idle=lambda: close_running(root, include_settings=full),
        )
    return 0 if accepted else EXIT_CANCEL


if __name__ == "__main__":
    try:
        sys.exit(run(sys.argv[1:]))
    except Exception as exc:
        if os.name == "nt":
            errors = "\n".join([str(exc), *getattr(exc, "__notes__", [])])
            message("未能完成卸载。若已有部分清理，请按重试提示处理。\n\n" + errors)
        else:
            raise
        sys.exit(1)
