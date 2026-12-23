"""Windows shortcuts, tray menu and per-user desktop preferences.
管理 Windows 快捷方式、托盘菜单和桌面偏好。
"""

import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile
from threading import Lock

from classcue.storage.directories import application_config_directory
from classcue.desktop.runtime import APP_NAME, read_json


def normalize_hotkey(value):
    value = str(value or "").upper().replace(" ", "")
    if not value:
        return ""
    if not re.fullmatch(r"CTRL\+(?:ALT|SHIFT)\+[A-Z0-9]", value):
        raise ValueError("快捷键请使用 Ctrl+Alt+字母/数字，或 Ctrl+Shift+字母/数字。")
    return value


_preferences_lock = Lock()


def _strict_preferences(project, path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("expected an object")
        return value
    except FileNotFoundError:
        if path.parent != project / "data":
            # A relocated config root was created by migration. Missing or unreadable is
            # not a fresh desktop install (e.g. USB drive disconnected).
            try:
                with os.scandir(path.parent) as entries:
                    next(entries, None)
            except OSError as exc:
                raise RuntimeError("已迁移的应用配置目录不在原位置或不可读取，请连接原磁盘。未使用默认导出目录。") from exc
        return {}
    except (ValueError, OSError) as exc:
        raise RuntimeError("无法读取桌面设置，未更改保存位置。请检查设置文件及其权限。") from exc


def preferences(project, *, strict=False):
    project = Path(project)
    path = application_config_directory(project) / "desktop_settings.json"
    return _strict_preferences(project, path) if strict else read_json(path, {})


def update_preferences(project, **changes):
    # Hotkeys, the close prompt and the export picker can run on different WebView threads.
    with _preferences_lock:
        project = Path(project)
        path = application_config_directory(project) / "desktop_settings.json"
        value = {**_strict_preferences(project, path), **changes}
        if path.parent == project / "data":
            path.parent.mkdir(parents=True, exist_ok=True)
        # Never recreate a disconnected external config tree to write replacement preferences.
        temp = None
        try:
            with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as output:
                temp = Path(output.name)
                json.dump(value, output, ensure_ascii=False)
            temp.replace(path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)


def save_close_behavior(project, value):
    if value not in {"ask", "background", "exit"}:
        raise ValueError("不支持的关闭窗口行为。")
    update_preferences(project, close_behavior=value)


def install_shortcuts(project, hotkey=None):
    project = Path(project).resolve()
    hotkey = normalize_hotkey(preferences(project).get("hotkey") if hotkey is None else hotkey)
    command = [
        "powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", str(project / "scripts" / "install_desktop_shortcuts.ps1"),
        "-ProjectRoot", str(project), "-AppName", APP_NAME, "-Hotkey", hotkey,
        "-LegacyAppName", "课堂重点复习",
    ]
    result = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW, timeout=20,
    )
    if result.returncode:
        raise RuntimeError("无法更新桌面/开始菜单快捷方式，请检查目录权限。")
    update_preferences(project, hotkey=hotkey, shortcuts_installed=True, shortcut_app_name=APP_NAME)
    return {"hotkey": hotkey, "shortcuts_installed": True}


class Tray:
    def __init__(self, project, *, show, settings, exit_app):
        import pystray
        from PIL import Image
        self.icon = pystray.Icon(
            "classroom-video-study", Image.open(Path(project) / "assets" / "desktop.ico"),
            APP_NAME, menu=pystray.Menu(
                pystray.MenuItem("打开主窗口", lambda *_args: show(), default=True),
                pystray.MenuItem("快捷键设置…", lambda *_args: settings()),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出", lambda *_args: exit_app()),
            ),
        )

    def start(self):
        self.icon.run_detached()
        self.icon.visible = True

    def stop(self):
        self.icon.stop()
