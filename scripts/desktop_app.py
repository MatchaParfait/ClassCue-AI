"""Native Windows entry point. All application services remain separately owned."""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
from pathlib import Path
import sys
from threading import Event, Lock, Thread
import time
from urllib.parse import urlsplit
from urllib.error import HTTPError

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from classcue.desktop.runtime import APP_NAME, Lifecycle, Services, SingleInstance
from classcue.desktop.startup import startup_background, startup_html, startup_transition_script
from scripts.desktop_transition import install_startup_transition, reload_window

PAGE_SCRIPT_TIMEOUT_SECONDS = 1


def background(function, *args, **kwargs):
    thread = Thread(target=function, args=args, kwargs=kwargs, daemon=True)
    thread.start()
    return thread


def load_window_url(window, url):
    # WebView2 ignores assigning the same Source; pywebview would clear its
    # ready events without receiving a new navigation completion.
    if window.get_current_url() == url:
        reload_window(window)
    else:
        window.load_url(url)


def navigate_review(lifecycle, ui, url):
    """Validate and hand navigation to the window before acknowledging IPC."""
    if (not lifecycle or not lifecycle.ready or lifecycle.unsaved_changes
            or lifecycle.starting or lifecycle.exiting or lifecycle.dialog
            or not ui or not ui.window or not ui.window.events.loaded.is_set()):
        return {"ok": False, "error": "桌面尚未就绪或有未保存的操作"}
    parsed, origin = urlsplit(url), urlsplit(lifecycle.services.origin)
    from urllib.parse import parse_qs
    if ((parsed.scheme, parsed.netloc) != (origin.scheme, origin.netloc)
            or parse_qs(parsed.query).get("library_id") != [ui.library_id]):
        return {"ok": False, "error": "视频库或服务身份不匹配"}
    try:
        load_window_url(ui.window, url)
        ui.current_url = url
        lifecycle.show()
    except Exception:
        logging.getLogger(__name__).exception("Desktop review navigation failed")
        return {"ok": False, "error": "桌面未能打开视频，请稍后重试"}
    return {"ok": True}


class WindowUI:
    def __init__(self):
        self.window = None
        try:
            from classcue.storage.app_storage import load_data_root
            from classcue.storage.directories import library_identity
            library_id = library_identity(PROJECT, load_data_root() / "project.db")
        except (OSError, ValueError):
            library_id = None
        self.boot_html = startup_html(PROJECT, scene_id=os.environ.pop("CLASSROOM_STARTUP_SCENE", None))
        self.library_id = library_id
        self.startup_view = None
        self.remove_startup_transition = None
        self.boot_origin = None
        self.current_url = None
        self.last_progress = None
        self.script_guard = Lock()
        self.script_running = False
        self.script_pending = {}

    def script(self, expression, *, notification=None):
        # WebView2 can stop completing script evaluations while the API and
        # native window remain alive. Keep one worker and the latest notifications.
        with self.script_guard:
            if self.script_running:
                if notification:
                    self.script_pending.pop(notification, None)
                    self.script_pending[notification] = expression
                return None
            self.script_running = True
        finished, result = Event(), []

        def evaluate():
            current = expression
            while True:
                try:
                    value = self.window.evaluate_js(current)
                    if not finished.is_set():
                        result.append(value)
                except Exception:
                    logging.getLogger(__name__).exception("Desktop page notification failed")
                with self.script_guard:
                    if not self.script_pending:
                        self.script_running = False
                        following = None
                    else:
                        key = next(iter(self.script_pending))
                        following = self.script_pending.pop(key)
                finished.set()
                if following is None:
                    return
                current = following

        background(evaluate)
        if finished.wait(PAGE_SCRIPT_TIMEOUT_SECONDS):
            return result[0] if result else None
        logging.getLogger(__name__).warning("Desktop page script timed out; native recovery remains available")
        return None

    def progress(self, message):
        self.last_progress = message
        if self.window.events.loaded.is_set():
            self.script(f"window.__classroomDesktopProgress?.({json.dumps(message)})", notification="progress")

    def error(self, message):
        self.current_url = None
        # Store the message for the loaded event instead of racing navigation.
        self.last_error = message
        self.window.load_html(self.boot_html)

    def open(self, origin):
        # Service preparation runs concurrently with WebView's first load.
        self.window.events.loaded.wait(15)
        view = self.script("window.__classroomDesktopView?.() ?? null")
        self.startup_view = {**view, "library_id": self.library_id} if isinstance(view, dict) else None
        if self.remove_startup_transition:
            self.remove_startup_transition()
        try:
            self.remove_startup_transition = install_startup_transition(
                self.window, startup_transition_script(PROJECT, self.boot_html, origin, self.startup_view))
        except (OSError, ValueError):
            self.remove_startup_transition = None
            logging.getLogger(__name__).warning("Startup artwork transition unavailable", exc_info=True)
        self.last_error = None
        url = origin + "/"
        load_window_url(self.window, url)
        self.current_url = url

    def navigation_loaded(self):
        if self.current_url and self.remove_startup_transition and self.window.get_current_url() == self.current_url:
            self.remove_startup_transition()
            self.remove_startup_transition = None

    def show(self):
        self.window.show()
        try:
            if ctypes.windll.user32.IsIconic(self.window.native.Handle.ToInt64()):
                self.window.restore()
        except Exception:
            self.window.restore()

    def hide(self):
        self.script("document.querySelectorAll('video,audio').forEach(media=>media.pause())", notification="pause")
        self.window.hide()

    def minimize(self):
        self.window.minimize()

    def dialog(self, value):
        self.script("window.dispatchEvent(new CustomEvent('classroom-desktop-dialog',"
                    f"{{detail:{json.dumps(value)}}}))", notification="dialog")

    def destroy(self):
        self.window.destroy()


class NativeAPI:
    def __init__(self, lifecycle, ui):
        self._lifecycle, self._ui = lifecycle, ui
        self._video_drop = None
        self._video_drop_lock = Lock()
        self._study_exports = None
        self._study_exports_lock = Lock()

    def _check_export_page(self):
        # Unlike startup controls these capabilities never belong to the boot page.
        self._check_origin(allow_boot=False)
        if not self._lifecycle.ready or self._lifecycle.starting or self._lifecycle.exiting:
            raise RuntimeError("桌面服务尚未就绪，请稍后重试。")
        owned = urlsplit(self._lifecycle.services.origin)
        if owned.scheme != "http" or owned.hostname != "127.0.0.1" or not owned.port:
            raise PermissionError("仅能从本机桌面服务导出学习包。")

    def _exports(self):
        self._check_export_page()
        with self._study_exports_lock:
            if self._study_exports is None:
                from classcue.desktop.study_export import StudyExports
                self._study_exports = StudyExports(self._lifecycle.services, self._ui.window, self._check_export_page)
            return self._study_exports

    def get_study_export_directory(self):
        return self._exports().get_directory()

    def choose_study_export_directory(self):
        return self._exports().choose()

    def reset_study_export_directory(self):
        return self._exports().reset()

    def save_study_export(self, spec):
        return self._exports().save(spec)

    def cancel_study_export(self, request_id):
        return self._exports().cancel(request_id)

    def open_study_export_folder(self, receipt):
        return self._exports().open_folder(receipt)

    def bind_video_drop(self):
        self._check_origin()
        from classcue.desktop.video_drop import VideoDropBridge
        with self._video_drop_lock:
            if self._video_drop is None:
                self._video_drop = VideoDropBridge(self._ui.window, self._check_origin)
        return self._video_drop.bind()

    def unbind_video_drop(self, token):
        self._check_origin()
        if self._video_drop is not None:
            self._video_drop.unbind(token)

    def _check_origin(self, *, allow_boot=True):
        current = self._ui.window.get_current_url()
        origin = self._lifecycle.services.origin
        if current:
            parsed = urlsplit(current)
            if origin and f"{parsed.scheme}://{parsed.netloc}" == origin:
                return
        if allow_boot and not self._lifecycle.ready and current in {None, "about:blank", self._ui.boot_origin}:
            return
        raise PermissionError("桌面控制仅允许应用自己的页面调用。")

    def describe(self):
        self._check_origin()
        from classcue.desktop.windows import preferences
        return {
            "name": APP_NAME, "tray": self._lifecycle.tray_available,
            "dialog": self._lifecycle.dialog, "hotkey": preferences(PROJECT).get("hotkey", ""),
            "close_behavior": self._lifecycle.close_behavior,
        }

    def respond(self, action, remember=False):
        self._check_origin()
        self._lifecycle.respond(action, remember)
        if not self._lifecycle.allow_destroy:
            self._ui.dialog(self._lifecycle.dialog)
        return {"ok": True}

    def get_startup_view(self):
        self._check_origin()
        return self._ui.startup_view

    def clear_startup_view(self):
        self._check_origin()
        self._ui.startup_view = None
        return {"ok": True}

    def set_close_behavior(self, value):
        self._check_origin()
        self._lifecycle.set_close_behavior(value)
        return {"close_behavior": self._lifecycle.close_behavior}

    def set_unsaved_changes(self, value):
        self._check_origin()
        self._lifecycle.unsaved_changes = bool(value)
        return {"ok": True}

    def retry(self):
        self._check_origin()
        from classcue.storage.application_data_migration import read_journal
        migration = read_journal(PROJECT)
        if migration and migration.get("status") in {"pending", "copying", "committed"}:
            raise RuntimeError("应用数据正在迁移，请等待原重启流程完成。")
        background(self._lifecycle.start)
        return {"ok": True}

    def set_hotkey(self, hotkey):
        self._check_origin()
        from classcue.desktop.windows import install_shortcuts
        return install_shortcuts(PROJECT, hotkey)

    def hide_to_tray(self):
        self._check_origin()
        if not self._lifecycle.tray_available or not self._lifecycle.ready:
            raise RuntimeError("托盘或服务尚未就绪。")
        self._lifecycle.hidden = True
        self._ui.hide()
        return {"ok": True}

    def exit_application(self):
        self._check_origin()
        background(self._lifecycle.close_requested, exit_app=True)
        return {"ok": True}

    def open_logs(self):
        self._check_origin()
        from classcue.storage.directories import log_directory
        os.startfile(str(log_directory(PROJECT)))
        return {"ok": True}

    def open_video_library(self):
        """Explore the running library's effective directory; never take a path from the page."""
        self._check_origin()
        lifecycle = self._lifecycle
        if not lifecycle.ready or lifecycle.starting or lifecycle.exiting:
            raise RuntimeError("桌面服务尚未就绪，请稍后再打开视频库。")
        from contextlib import closing
        import sqlite3
        from classcue.desktop.runtime import http_json
        from classcue.storage.directories import validate_directory, video_directory

        services = lifecycle.services
        try:
            state = services.status()  # Checks the owned launcher and running library.
            settings = http_json(f"{services.origin}/api/settings/directories")
            if not state.get("library_id") or settings["library_id"] != state["library_id"]:
                raise RuntimeError("视频库身份已变化，请刷新设置后重试。")
            media_job = settings.get("migration_job") or {}
            data_move = settings["application_data"].get("migration") or {}
            if (media_job.get("status") in {"queued", "running"}
                    or data_move.get("status") in {"pending", "copying", "committed"}):
                raise RuntimeError("视频库目录正在迁移，请在迁移完成后打开。")
            path = validate_directory(settings["video_library_dir"])
            if path != video_directory(services.project, Path(state["data_root"])):
                raise RuntimeError("视频库目录已变化，请刷新设置后重试。")
            self._check_origin()
            if not path.exists():
                missing = "已登记的视频库文件夹不在原位置。请检查磁盘或恢复文件夹，不会重新创建空目录。"
                if state.get("video_count") != 0:
                    raise RuntimeError(missing)
                # The visible count excludes secondary-only videos. Confirm an
                # empty registry with a bounded existence check before mkdir.
                database = Path(state["database_path"])
                with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
                    if db.execute("SELECT 1 FROM videos LIMIT 1").fetchone() is not None:
                        raise RuntimeError(missing)
                # Only a genuinely empty library gets its missing leaf created;
                # never recreate a missing external drive or parent.
                path.mkdir(exist_ok=True)
            if not validate_directory(str(path)).is_dir():
                raise RuntimeError("视频库目录已不可用，请刷新设置后重试。")
            os.startfile(str(path), "explore")
        except (KeyError, OSError, ValueError, sqlite3.Error) as exc:
            raise RuntimeError("无法打开当前视频库，请确认目录可用且有访问权限。") from exc
        return {"ok": True}

    def install_update(self):
        self._check_origin()
        lifecycle = self._lifecycle
        with lifecycle.guard:
            if lifecycle.unsaved_changes or not lifecycle.ready or lifecycle.starting or lifecycle.exiting:
                raise RuntimeError("请先保存设置，并等待服务就绪。")
            lifecycle.exiting = True
        from classcue.desktop.runtime import http_json, read_json
        from classcue.updates.install import prepare_helper, spawn_helper
        from classcue.updates.center import updates_dir
        services = lifecycle.services
        process = None
        reserved = False
        try:
            # Validate launcher identity before the native-only reservation.
            services.status()
            http_json(f"{services.origin}/api/updates/prepare-install", method="POST",
                      payload={}, token=services.update_token, timeout=15)
            reserved = True
            directory = updates_dir(PROJECT)
            plan = read_json(directory / "install-plan.json")
            helper = prepare_helper(PROJECT, plan)
            process = spawn_helper(PROJECT, plan, helper)
            deadline = time.monotonic() + 120
            while read_json(directory / "helper-ready.json", {}).get("id") != plan["id"]:
                if process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("更新包预检未完成，请查看 .runtime/updates/worker-error.json。")
                time.sleep(.1)
            services.stop(cancel=False)
            lifecycle.destroy()
            return {"ok": True}
        except Exception as error:
            lifecycle.exiting = False
            if process is not None and process.poll() is None:
                # This is our staged helper, still waiting for this host's lock.
                process.terminate()
                process.wait(timeout=10)
            if reserved:
                try:
                    http_json(f"{services.origin}/api/updates/cancel-install", method="POST",
                              payload={}, token=services.update_token)
                except OSError:
                    background(lifecycle.start, "start")
            if isinstance(error, HTTPError):
                try:
                    detail = json.load(error).get("detail", "")
                except (ValueError, OSError):
                    detail = ""
                raise RuntimeError(detail or "更新准备失败，请完整退出并重新启动桌面程序后重试。") from error
            raise


def main(action="activate"):
    if action != "exit" and (PROJECT / ".classcue-uninstall-pending").exists():
        return 1
    if os.name != "nt":
        raise RuntimeError("当前桌面入口面向 Windows；其他平台请使用网页入口。")
    from classcue.storage.directories import log_directory
    from scripts.launcher_process import BoundedLogStream, service_logger
    logger = service_logger(log_directory(PROJECT), "desktop")
    sys.stdout = BoundedLogStream(logger, logging.INFO)
    sys.stderr = BoundedLogStream(logger, logging.ERROR)
    ui, lifecycle = None, None
    tray = None

    def dispatch(command):
        if isinstance(command, dict):
            return navigate_review(lifecycle, ui, command["url"])
        if command == "status":
            return {
                "ready": bool(lifecycle and lifecycle.ready),
                "starting": lifecycle is None or lifecycle.starting,
                "exiting": bool(lifecycle and lifecycle.exiting),
                "visible": bool(lifecycle and not lifecycle.hidden),
                "window_ready": bool(ui and ui.window and ui.window.events.loaded.is_set()),
                "dialog": lifecycle.dialog if lifecycle else None,
                "tray": bool(lifecycle and lifecycle.tray_available),
                "unsaved_changes": bool(lifecycle and lifecycle.unsaved_changes),
                "pid": os.getpid(),
                "url": ui.current_url if ui else None,
            }
        if lifecycle is None:
            return {"ok": command == "activate"}
        if command == "activate":
            if ui.window is not None:
                background(lifecycle.show)
        elif command == "exit":
            background(lifecycle.close_requested, exit_app=True)
        elif command == "restart":
            background(lifecycle.restart_requested)
        return {"ok": True}

    instance = SingleInstance(PROJECT / ".runtime", dispatch)
    if not instance.acquire():
        try:
            instance.send(action)
            return 0
        finally:
            instance.close()
    if action == "exit":
        instance.close()
        from scripts import start_frontend
        os.environ["CLASSROOM_APP_NO_BROWSER"] = "1"
        return start_frontend.main("stop")

    try:
        # Secondary launches must not rotate artwork or prepare a second window.
        ui = WindowUI()
        from classcue.desktop.windows import preferences, save_close_behavior
        lifecycle = Lifecycle(Services(PROJECT), ui,
                              close_behavior=preferences(PROJECT).get("close_behavior", "ask"),
                              save_close_behavior=lambda value: save_close_behavior(PROJECT, value))
        import webview
        from classcue.desktop.windows import Tray, install_shortcuts, preferences
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ClassroomVideoStudy.Desktop")
        webview.settings.update(ALLOW_DOWNLOADS=True, ALLOW_FILE_URLS=False)
        if os.getenv("CLASSROOM_DESKTOP_DEBUG_PORT"):
            webview.settings["REMOTE_DEBUGGING_PORT"] = int(os.environ["CLASSROOM_DESKTOP_DEBUG_PORT"])
            webview.settings["OPEN_DEVTOOLS_IN_DEBUG"] = False
        window = webview.create_window(
            APP_NAME, html=ui.boot_html, js_api=NativeAPI(lifecycle, ui),
            width=1280, height=850, min_size=(800, 600), text_select=True,
            background_color=startup_background(ui.boot_html),
        )
        ui.window = window

        def on_loaded():
            ui.navigation_loaded()
            ui.current_url = window.get_current_url()
            if not lifecycle.ready:
                ui.boot_origin = window.get_current_url()
            if getattr(ui, "last_error", None):
                ui.script(f"window.__classroomDesktopProgress?.({json.dumps(ui.last_error)},true)",
                          notification="progress")
            elif not lifecycle.ready and ui.last_progress:
                ui.script(f"window.__classroomDesktopProgress?.({json.dumps(ui.last_progress)})",
                          notification="progress")

        def on_closing():
            if lifecycle.allow_destroy:
                return True
            background(lifecycle.close_requested)
            return False

        window.events.loaded += on_loaded
        window.events.closing += on_closing

        def run():
            nonlocal tray
            window.events.loaded.wait(15)
            try:
                tray = Tray(
                    PROJECT, show=lambda: background(lifecycle.show),
                    settings=lambda: lifecycle.prompt("hotkey", "设置启动或唤起应用的快捷键。"),
                    exit_app=lambda: background(lifecycle.close_requested, exit_app=True),
                )
                tray.start()
                lifecycle.tray_available = True
            except Exception:
                logger.exception("Tray unavailable; hiding the window is disabled")
            desktop_settings = preferences(PROJECT)
            if not desktop_settings.get("shortcuts_installed") or desktop_settings.get("shortcut_app_name") != APP_NAME:
                try:
                    install_shortcuts(PROJECT)
                except Exception:
                    logger.exception("Shortcut installation failed")

        # Prepare the API while WebView2 itself is initializing, not after its first load.
        background(lifecycle.start, "restart" if action == "restart" else "start")
        from classcue.desktop.install_receipt import desktop_profile
        webview.start(
            run, gui="edgechromium", private_mode=False,
            storage_path=str(desktop_profile(PROJECT)),
            icon=str(PROJECT / "assets" / "desktop.ico"),
        )
        return 0
    except Exception:
        logger.exception("Desktop host failed")
        ctypes.windll.user32.MessageBoxW(
            None, "桌面窗口未能打开。请通过桌面启动入口重试，并查看日志。\n"
            "需要 Windows WebView2 Runtime；网页启动入口仍可使用。",
            APP_NAME, 0x10,
        )
        return 1
    finally:
        if tray is not None:
            tray.stop()
        instance.close()
        sys.stdout.flush()
        sys.stderr.flush()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--action", choices=["activate", "exit", "restart"], default="activate")
    raise SystemExit(main(parser.parse_args().action))
