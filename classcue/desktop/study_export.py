"""Native-only study exports. HTTP still returns bytes; only the desktop owns filesystem access."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import secrets
import stat
from tempfile import TemporaryFile
from threading import Event, Lock
from typing import Annotated, BinaryIO, Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from classcue.desktop import windows
from classcue.desktop.bundle_format import MAX_FILE
from classcue.device_exchange.share import MAX_SHARE_BYTES
from classcue.storage.directories import validate_directory

_ID = re.compile(r"[0-9a-f]{32}")
_DIGEST = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
_ROW_ID = Annotated[int, Field(gt=0, le=2**53 - 1)]
_PREFERENCE = "study_export_directory"


class _Selection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    filename_stem: str = Field(max_length=8192)
    library_id: str = Field(min_length=1, max_length=100)


class _Single(_Selection):
    kind: Literal["single"]
    video_id: _ROW_ID
    snapshot_id: _DIGEST
    allow_omitting_questions: bool

    def download(self):
        return (f"/api/videos/{self.video_id}/study-share",
                self.model_dump(include={"library_id", "snapshot_id", "allow_omitting_questions"}),
                ".studyshare", MAX_SHARE_BYTES)


class _Folder(_Selection):
    kind: Literal["folder"]
    folder_id: _ROW_ID
    plan_hash: _DIGEST
    allow_partial: bool

    def scan(self):
        return {"folder_id": self.folder_id, "library_id": self.library_id, "scan_id": self.request_id}

    def download(self):
        return ("/api/study-bundles/export/download",
                {**self.scan(), "plan_hash": self.plan_hash, "allow_partial": self.allow_partial},
                ".studybundle", MAX_FILE)


def _stem(raw):
    # One filename component, never a path or extension. Cap UTF-8 bytes (also caps UTF-16 units).
    value = re.sub(r'[\x00-\x1f\x7f-\x9f<>:"/\\|?*\ud800-\udfff\u202a-\u202e\u2066-\u2069]', "_", raw)
    value = value.strip(" .").encode("utf-8")[:200].decode("utf-8", errors="ignore").rstrip(" .") or "课程"
    device = value.partition(".")[0].rstrip(" ").upper()
    if device in {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} or re.fullmatch(r"(?:COM|LPT)[0-9¹²³]", device):
        value = "_" + value
    return value


def _downloads():
    if os.name != "nt":  # Only used in headless desktop tests/development.
        return Path.home() / "Downloads"
    import ctypes as c
    from ctypes import wintypes as w
    ole, shell = c.WinDLL("ole32"), c.WinDLL("shell32")
    ole.CoInitializeEx.argtypes = [c.c_void_p, w.DWORD]
    ole.CoTaskMemFree.argtypes = [c.c_void_p]
    shell.SHGetKnownFolderPath.argtypes = [c.c_void_p, w.DWORD, w.HANDLE, c.POINTER(c.c_void_p)]
    guid = (c.c_byte * 16).from_buffer_copy(UUID("374de290-123f-4565-9164-39c4925e467b").bytes_le)
    path = c.c_void_p()
    initialized = ole.CoInitializeEx(None, 2)
    try:
        # An already-initialized MTA thread (RPC_E_CHANGED_MODE) can use its existing apartment.
        if (initialized not in (0, 1, -2147417850)
                or shell.SHGetKnownFolderPath(c.byref(guid), 0x4000, None, c.byref(path)) < 0 or not path):
            raise RuntimeError("未能读取 Windows 下载文件夹，请在设置中选择导出目录。")
        return Path(c.wstring_at(path))
    finally:
        ole.CoTaskMemFree(path)
        if initialized in (0, 1):
            ole.CoUninitialize()


def _directory(raw, project):
    path = validate_directory(raw)
    if not path.is_dir():
        raise RuntimeError("导出目录不在原位置或无法访问，请连接磁盘或在设置中重新选择。")
    if path.is_relative_to(project.resolve()):
        raise ValueError("请将学习包保存到程序安装目录以外，以免更新或卸载时丢失。")
    return path


@contextmanager
def _pinned(directory):
    """Keep the selected directory's identity during publication, even across a rename on POSIX."""
    if os.name != "nt":
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            yield fd
        finally:
            os.close(fd)
        return
    import ctypes as c
    from ctypes import wintypes as w
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    kernel.CreateFileW.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    # Directory handle with FILE_SHARE_READ | FILE_SHARE_WRITE, not FILE_SHARE_DELETE:
    # moving/replacing this folder while its temporary is open must not redirect the save.
    handle = kernel.CreateFileW(str(directory), 0, 3, None, 3, 0x02000000 | 0x00200000, None)
    if handle == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        yield None
    finally:
        kernel.CloseHandle(handle)


def _check_identity(directory, before, project, fd=None):
    if ((fd is not None and not os.path.samestat(before, os.fstat(fd)))
            or not os.path.samestat(before, _directory(str(directory), project).stat())):
        raise RuntimeError("导出目录已移动或被替换，请在设置中重新选择。")


def _same_temp(name, fd, identity):
    try:
        current = os.stat(name, dir_fd=fd, follow_symlinks=False)
        return stat.S_ISREG(current.st_mode) and os.path.samestat(current, identity)
    except FileNotFoundError:
        return False


@dataclass
class _Stage:
    name: str | Path
    output: BinaryIO
    identity: os.stat_result
    published: bool = False


def _discard_temp(stage, dir_fd):
    if _same_temp(stage.name, dir_fd, stage.identity):
        os.unlink(stage.name, dir_fd=dir_fd)


@contextmanager
def _staging(directory, dir_fd):
    # Never remove a glob, a collision candidate, or a replacement at our former temp name.
    leaf = ".classcue-" + secrets.token_hex(16) + ".part"
    ref = directory / leaf if dir_fd is None else leaf
    fd = os.open(ref, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600, dir_fd=dir_fd)
    with os.fdopen(fd, "wb") as file:
        stage = _Stage(ref, file, os.fstat(fd))
        try:
            yield stage
        finally:
            # NT rename consumed the old name. Do not stat or unlink it after commitment.
            if not (stage.published and os.name == "nt"):
                if os.name == "nt":
                    file.close()
                # On POSIX keep the fd open until after unlink so its inode cannot be recycled.
                _discard_temp(stage, dir_fd)


def _publish(directory, dir_fd, temp, identity, stem, suffix):
    if not _same_temp(temp, dir_fd, identity):
        raise RuntimeError("导出临时文件已变化，未提交学习包。")
    for number in range(1, 10001):
        name = f"{stem}{'' if number == 1 else f' ({number})'}{suffix}"
        try:
            if os.name == "nt":
                # Windows rename fails if the destination exists, including on FAT/exFAT.
                os.rename(temp, directory / name)
            else:
                # POSIX rename replaces existing files. link publishes the completed inode exclusively.
                os.link(temp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd, follow_symlinks=False)
            return directory / name
        except FileExistsError:
            continue
        except PermissionError:
            if (directory / name).is_dir():  # Windows may report access denied on an existing directory.
                continue
            raise
    raise RuntimeError("同名文件过多，请选择其他导出目录。")


@contextmanager
def _package(origin, endpoint, payload, limit, check):
    # No renderer URL, environment proxy, redirects, or alternative generation path.
    with httpx.stream("POST", origin + endpoint, json=payload, headers={"Accept-Encoding": "identity"},
                      trust_env=False, follow_redirects=False, timeout=httpx.Timeout(1800, connect=5)) as response:
        check()
        if response.status_code != 200:
            detail = None
            error = bytearray()
            for block in response.iter_bytes(4096):
                error.extend(block)
                if len(error) >= 4096:
                    break
            try:
                detail = json.loads(error).get("detail")
            except (ValueError, AttributeError):
                pass
            raise RuntimeError(detail if isinstance(detail, str) else f"导出预检未通过（HTTP {response.status_code}），请重新预检。")
        length = response.headers.get("content-length", "")
        if (response.headers.get("content-type", "").split(";")[0] != "application/octet-stream"
                or not length.isascii() or not length.isdigit() or len(length) > 10 or not 0 < int(length) <= limit):
            raise RuntimeError("本机服务没有返回有效的学习包，未保存文件。")
        def blocks():
            written = 0
            for block in response.iter_bytes(256 * 1024):
                check()
                written += len(block)
                if written > int(length):
                    raise RuntimeError("学习包超出预期大小，未保存文件。")
                yield block
            if written != int(length):
                raise RuntimeError("学习包传输不完整，未保存文件。")
        yield blocks()


@dataclass
class _Task:
    stop: Event
    cancel_scan: tuple[str, dict] | None = None

    def check(self):
        if self.stop.is_set():
            raise RuntimeError("本次导出已取消，未保存学习包。")


class StudyExports:
    def __init__(self, services, window, check_page):
        self.services, self.window, self.check_page = services, window, check_page
        self.lock = Lock()
        self.active: dict[str, _Task] = {}
        # Tiny session-local ledger: a queued WebView call cannot revive a cancelled/finished ID.
        self.finished: dict[str, bool] = {}  # True only if the completed file was published.
        self.receipts = {}

    def _allow_new_id(self):
        if len(self.finished) + len(self.active) >= 8192:
            # Do not evict a cancellation/receipt whose JS call may still arrive.
            raise RuntimeError("本次桌面会话已达到导出请求上限，请重启桌面应用。")

    def get_directory(self):
        raw = windows.preferences(self.services.project, strict=True).get(_PREFERENCE)
        if raw is not None and (not isinstance(raw, str) or not raw):
            raise ValueError("已保存的导出路径无效，请在设置中重新选择。")
        return {"directory": raw if raw is not None else str(_downloads()), "is_default": raw is None}

    def choose(self):
        from webview import FileDialog
        try:
            initial = self.get_directory()["directory"]
        except (OSError, RuntimeError, ValueError):
            initial = ""
        selected = self.window.create_file_dialog(FileDialog.FOLDER, directory=initial)
        self.check_page()
        if not selected:
            return {**self.get_directory(), "cancelled": True}
        path = _directory(selected[0], self.services.project)
        try:
            with TemporaryFile(dir=path):
                pass
            windows.update_preferences(self.services.project, **{_PREFERENCE: str(path)})
        except OSError as exc:
            raise RuntimeError("无法保存导出设置。请检查所选文件夹和设置目录的写入权限。") from exc
        return {"directory": str(path), "is_default": False}

    def reset(self):
        default = str(_downloads())
        windows.update_preferences(self.services.project, **{_PREFERENCE: None})
        return {"directory": default, "is_default": True}

    def cancel(self, key):
        if not isinstance(key, str) or not _ID.fullmatch(key):
            raise ValueError("无效的导出请求编号。")
        with self.lock:
            task = self.active.get(key)
            if task is None:
                if key in self.finished:
                    return {"cancelled": not self.finished[key]}
                self._allow_new_id()
                self.finished[key] = False  # Cancel-before-registration.
                return {"cancelled": True}
            task.stop.set()
            scoped = task.cancel_scan
        if scoped:
            try:
                httpx.post(scoped[0] + "/api/study-bundles/cancel", json=scoped[1],
                           follow_redirects=False, trust_env=False, timeout=3).raise_for_status()
            except httpx.HTTPError:
                logging.getLogger(__name__).warning("Unable to notify export scan; local publication is cancelled")
        return {"cancelled": True}

    def save(self, raw):
        try:
            model = _Single if isinstance(raw, dict) and raw.get("kind") == "single" else _Folder
            spec = model.model_validate(raw)
        except ValidationError:
            raise ValueError("导出参数或预检凭据无效，请重新预检。") from None
        key, task = spec.request_id, _Task(Event())
        with self.lock:
            if key in self.active or key in self.finished:
                raise RuntimeError("本次导出已取消或已处理，不会重复保存。")
            self._allow_new_id()
            self.active[key] = task
        saved = None
        try:
            services, project = self.services, self.services.project
            info = services.status()  # Verifies the owned launcher/instance.
            if spec.library_id != info.get("library_id"):
                raise RuntimeError("视频库已变化，请重新预检。")
            origin = services.origin
            directory = _directory(self.get_directory()["directory"], project)
            before = directory.stat()
            endpoint, payload, suffix, limit = spec.download()
            with self.lock:
                task.check()
                if isinstance(spec, _Folder):
                    task.cancel_scan = (origin, spec.scan())
            # Heavy hashing happens on the backend before headers are returned. Do not leave
            # a temp file or lock the user's folder while that cancellable scan is pending.
            with _package(origin, endpoint, payload, limit, task.check) as blocks, _pinned(directory) as fd:
                self.check_page()
                _check_identity(directory, before, project, fd)
                with _staging(directory, fd) as stage:
                    output = stage.output
                    for block in blocks:
                        output.write(block)
                    task.check()
                    output.flush()
                    os.fsync(output.fileno())
                    if os.name == "nt":
                        output.close()  # Windows rename requires the write handle to be closed.
                    self.check_page()
                    _check_identity(directory, before, project, fd)
                    receipt = secrets.token_urlsafe(32)
                    with self.lock:
                        # Linearization point: cancel wins OR a completed package and receipt win.
                        task.check()
                        path = _publish(directory, fd, stage.name, stage.identity, _stem(spec.filename_stem), suffix)
                        stage.published = True
                        self.receipts[receipt] = (directory, before)
                        self.finished[key] = True
                        self.active.pop(key)
                        saved = {"path": str(path), "receipt": receipt}
            return saved
        except Exception as exc:
            # After publication, a disconnected drive/proxy may still fail during context exit.
            # Reporting "not saved" would manufacture duplicates when the user retries.
            if saved is not None:
                logging.getLogger(__name__).warning("Study package saved; resource cleanup did not finish", exc_info=True)
                return saved
            if isinstance(exc, httpx.HTTPError):
                task.check()
                raise RuntimeError("学习包传输失败，未保存文件。请检查本机服务后重试。") from exc
            if isinstance(exc, OSError):
                raise RuntimeError("无法保存学习包，请检查导出目录是否可用、磁盘空间和写入权限。") from exc
            raise
        finally:
            with self.lock:
                self.active.pop(key, None)
                self.finished.setdefault(key, False)

    def open_folder(self, receipt):
        with self.lock:
            saved = self.receipts.get(receipt) if isinstance(receipt, str) else None
        if not saved:
            raise ValueError("无效或已失效的保存位置凭据，未打开任何目录。")
        directory, before = saved
        try:
            _check_identity(directory, before, self.services.project)
            with _pinned(directory) as fd:
                _check_identity(directory, before, self.services.project, fd)
                self.check_page()
                os.startfile(str(directory), "explore")
        except OSError as exc:
            raise RuntimeError("无法打开原保存位置，请确认磁盘已连接且目录可访问。") from exc
        return {"ok": True}
