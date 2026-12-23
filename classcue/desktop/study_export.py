"""Native-only study exports. HTTP still returns bytes; only the desktop owns filesystem access."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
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

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from classcue.desktop import windows
from classcue.desktop.bundle_format import MAX_FILE
from classcue.device_exchange.share import MAX_SHARE_BYTES
from classcue.storage import study_exports as ownership
from classcue.storage.directories import library_identity, validate_directory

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


class _SlidePDF(_Selection):
    kind: Literal["slide_pdf"]
    video_id: _ROW_ID
    mode: Literal["preferred_pages", "timeline_states"]

    def download(self):
        # PDF was already a streamed GET. Never transfer it through the WebView.
        return (f"/api/videos/{self.video_id}/slides/export",
                {"mode": self.mode, "library_id": self.library_id}, ".pdf", 2**63 - 1)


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


@dataclass(frozen=True)
class _Library:
    directory: Path
    root_stat: os.stat_result
    database_stat: os.stat_result

    @classmethod
    def current(cls, project):
        # Check the selected root/DB without opening SQLite or making directories. An
        # absent mounted library must not be recreated by a seemingly harmless status read.
        from classcue.storage.application_data_migration import read_journal
        migration = read_journal(project) or {}
        if migration.get("status") in {"pending", "copying", "committed"}:
            raise RuntimeError("应用数据正在迁移，未更改学习包位置。请在迁移完成后重试。")
        directory = ownership.default_export_directory(project)
        root = validate_directory(str(directory.parent))
        try:
            root_stat = root.stat()
            database = (root / "project.db").lstat()
            if (not stat.S_ISDIR(root_stat.st_mode) or not stat.S_ISREG(database.st_mode)
                    or getattr(database, "st_file_attributes", 0) & 0x400):
                raise ValueError("invalid active database")
        except (OSError, ValueError) as exc:
            raise RuntimeError("当前课程数据目录或数据库不在原位置，请连接原磁盘后重试。不会新建视频库或改存其他位置。") from exc
        return cls(directory, root_stat, database)

    def match_service(self, project, state):
        db = self.directory.parent / "project.db"
        if (Path(state.get("data_root") or "") != db.parent or Path(state.get("database_path") or "") != db
                or library_identity(project, db) != state.get("library_id")):
            raise RuntimeError("当前服务与活动视频库不一致，请重启桌面应用并重新预检。")

    def check(self, project):
        now = self.current(project)
        if (now.directory != self.directory or not os.path.samestat(now.root_stat, self.root_stat)
                or not os.path.samestat(now.database_stat, self.database_stat)):
            raise RuntimeError("课程数据目录或数据库已变化，请重新预检。")


def _selected_directory(raw, project, library):
    path = validate_directory(raw)
    if not path.is_dir():
        raise RuntimeError("导出目录不在原位置或无法访问，请连接磁盘或在设置中重新选择。")
    # The exact dedicated leaf is a safe explicit choice too. Never allow the database root,
    # its other internal folders, or program/runtime paths to be used as general export folders.
    built_in = project.resolve() / "data/library" / library.directory.name
    if path not in {library.directory, built_in} and (
            path.is_relative_to(project.resolve()) or path.is_relative_to(library.directory.parent)):
        raise ValueError("请使用课程数据目录下专用的 exports 文件夹，或选择程序和课程数据目录以外的个人文件夹。")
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
    # Zero desired access opens a metadata-only handle; its share mode does not
    # pin the directory name. Request the narrow directory read right so Windows
    # enforces FILE_SHARE_READ | FILE_SHARE_WRITE (without FILE_SHARE_DELETE).
    file_list_directory = 0x0001
    handle = kernel.CreateFileW(str(directory), file_list_directory, 3, None, 3, 0x02000000 | 0x00200000, None)
    if handle == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        yield None
    finally:
        kernel.CloseHandle(handle)


def _check_identity(directory, before, fd=None):
    if ((fd is not None and not os.path.samestat(before, os.fstat(fd)))
            or not os.path.samestat(before, validate_directory(str(directory)).stat())):
        raise RuntimeError("导出目录已移动或被替换，请在设置中重新选择。")


@contextmanager
def _destination(project, library, directory, before, task, check_page):
    """Create at most the one active-library leaf, after the server accepts the export."""
    with ExitStack() as stack:
        check_page()
        library.check(project)
        task.check()
        created = False
        if before is None:
            if directory != library.directory:
                raise RuntimeError("自选导出目录不存在，不会重新创建。")
            parent_fd = stack.enter_context(_pinned(directory.parent))
            if parent_fd is not None and not os.path.samestat(library.root_stat, os.fstat(parent_fd)):
                raise RuntimeError("课程数据目录已变化。")
            library.check(project)
            task.check()
            check_page()
            try:
                os.mkdir(directory if parent_fd is None else directory.name, 0o700, dir_fd=parent_fd)
                created = True
            except FileExistsError:
                pass
            before = validate_directory(str(directory)).stat()
        fd = stack.enter_context(_pinned(directory))
        _check_identity(directory, before, fd)
        if created:
            try:
                ownership.record_default_directory(project, directory, directory_stat=before)
            except Exception:
                logging.getLogger(__name__).warning("Export directory ownership was not recorded", exc_info=True)
        yield before, fd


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
def _staging(directory, dir_fd, *, project=None, directory_stat=None):
    # Never remove a glob, a collision candidate, or a replacement at our former temp name.
    leaf = ".classcue-" + secrets.token_hex(16) + ".part"
    ref = directory / leaf if dir_fd is None else leaf
    fd = os.open(ref, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600, dir_fd=dir_fd)
    with os.fdopen(fd, "wb") as file:
        stage = _Stage(ref, file, os.fstat(fd))
        ticket = None
        try:
            if project is not None:
                ticket = ownership.record_stage(project, directory / leaf, directory_stat, stage.identity)
            yield stage
        finally:
            # NT rename consumed the old name. Do not stat or unlink it after commitment.
            if not (stage.published and os.name == "nt"):
                if os.name == "nt":
                    file.close()
                # On POSIX keep the fd open until after unlink so its inode cannot be recycled.
                _discard_temp(stage, dir_fd)
            if ticket is not None:
                ownership.retire_stage(ticket, project, directory / leaf, stage.identity)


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
def _package(origin, endpoint, payload, limit, check, *, pdf=False):
    # No renderer URL, environment proxy, redirects, or alternative generation path.
    method, arguments = ("GET", {"params": payload}) if pdf else ("POST", {"json": payload})
    with httpx.stream(method, origin + endpoint, **arguments, headers={"Accept-Encoding": "identity"},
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
        expected = "application/pdf" if pdf else "application/octet-stream"
        if (response.headers.get("content-type", "").split(";")[0] != expected
                or not length.isascii() or not length.isdigit() or len(length) > 19 or not 0 < int(length) <= limit):
            raise RuntimeError("本机服务没有返回有效的导出文件，未保存文件。")
        def blocks():
            written = 0
            for block in response.iter_bytes(256 * 1024):
                check()
                written += len(block)
                if written > int(length):
                    raise RuntimeError("导出文件超出预期大小，未保存文件。")
                yield block
            if written != int(length):
                raise RuntimeError("导出文件传输不完整，未保存文件。")
        yield blocks()


@dataclass
class _Task:
    stop: Event
    cancel_scan: tuple[str, dict] | None = None

    def check(self):
        if self.stop.is_set():
            raise RuntimeError("本次导出已取消，未保存文件。")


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

    def _selected(self, *, for_picker=False):
        raw = windows.preferences(self.services.project, strict=True).get(_PREFERENCE)
        if raw is not None and (not isinstance(raw, str) or not raw):
            if for_picker:
                return None  # A confirmed picker choice can repair only this malformed field.
            raise ValueError("已保存的导出路径无效，请在设置中重新选择。")
        return raw

    def _live_library(self):
        project = self.services.project
        library = _Library.current(project)
        library.match_service(project, self.services.status())
        return library

    def get_directory(self):
        raw = self._selected()
        return {"directory": raw if raw is not None else str(self._live_library().directory),
                "is_default": raw is None}

    def choose(self):
        from webview import FileDialog
        project = self.services.project
        raw = self._selected(for_picker=True)
        initial = Path(raw) if raw is not None else self._live_library().directory
        # Do not create the default leaf just to display a folder picker.
        if raw is None and not initial.is_dir():
            initial = initial.parent
        selected = self.window.create_file_dialog(FileDialog.FOLDER, directory=str(initial))
        self.check_page()
        if not selected:
            return {**self.get_directory(), "cancelled": True}
        path = _selected_directory(selected[0], project, self._live_library())
        try:
            with TemporaryFile(dir=path):
                pass
            windows.update_preferences(project, **{_PREFERENCE: str(path)})
        except OSError as exc:
            raise RuntimeError("无法保存导出设置。请检查所选文件夹和设置目录的写入权限。") from exc
        return {"directory": str(path), "is_default": False}

    def reset(self):
        project = self.services.project
        windows.preferences(project, strict=True)
        default = str(self._live_library().directory)
        windows.update_preferences(project, **{_PREFERENCE: None})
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
            kind = raw.get("kind") if isinstance(raw, dict) else None
            model = _Single if kind == "single" else _SlidePDF if kind == "slide_pdf" else _Folder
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
            selected = self._selected()
            library = _Library.current(project)
            info = services.status()  # Verifies the owned launcher/instance.
            library.match_service(project, info)
            if spec.library_id != info.get("library_id"):
                raise RuntimeError("视频库已变化，请重新预检。")
            origin = services.origin
            directory = library.directory if selected is None else _selected_directory(selected, project, library)
            try:
                before = validate_directory(str(directory)).stat()
            except FileNotFoundError:
                if selected is not None:
                    raise RuntimeError("自选导出目录不在原位置，不会改存或重新创建。") from None
                before = None
            fingerprint = sha256() if selected is None else None
            written = 0
            endpoint, payload, suffix, limit = spec.download()
            with self.lock:
                task.check()
                if isinstance(spec, _Folder):
                    task.cancel_scan = (origin, spec.scan())
            # Heavy hashing happens on the backend before headers are returned. Do not leave
            # a temp file or lock the user's folder while that cancellable scan is pending.
            stream = (_package(origin, endpoint, payload, limit, task.check, pdf=True) if isinstance(spec, _SlidePDF)
                      else _package(origin, endpoint, payload, limit, task.check))
            with stream as blocks, \
                    _destination(project, library, directory, before, task, self.check_page) as (before, fd):
                self.check_page()
                _check_identity(directory, before, fd)
                with _staging(directory, fd, project=project if selected is None else None, directory_stat=before) as stage:
                    output = stage.output
                    for block in blocks:
                        output.write(block)
                        written += len(block)
                        if fingerprint is not None:
                            fingerprint.update(block)
                    task.check()
                    output.flush()
                    os.fsync(output.fileno())
                    file_stat = os.fstat(output.fileno())
                    if os.name == "nt":
                        output.close()  # Windows rename requires the write handle to be closed.
                    self.check_page()
                    library.check(project)
                    _check_identity(directory, before, fd)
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
                    if fingerprint is not None:
                        # Still holding the directory identity; only this operation's immutable
                        # streamed bytes qualify. Never adopt a filename seen on disk.
                        ownership.record_default_export(project, path, directory_stat=before,
                            file_stat=file_stat, sha256=fingerprint.hexdigest(), size=written)
            return saved
        except Exception as exc:
            # After publication, a disconnected drive/proxy may still fail during context exit.
            # Reporting "not saved" would manufacture duplicates when the user retries.
            if saved is not None:
                logging.getLogger(__name__).warning("Study package saved; ownership recording or resource cleanup did not finish", exc_info=True)
                return saved
            if isinstance(exc, httpx.HTTPError):
                task.check()
                raise RuntimeError("导出文件传输失败，未保存文件。请检查本机服务后重试。") from exc
            if isinstance(exc, OSError):
                raise RuntimeError("无法保存导出文件，请检查导出目录是否可用、磁盘空间和写入权限。") from exc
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
            _check_identity(directory, before)
            with _pinned(directory) as fd:
                _check_identity(directory, before, fd)
                self.check_page()
                os.startfile(str(directory), "explore")
        except OSError as exc:
            raise RuntimeError("无法打开原保存位置，请确认磁盘已连接且目录可访问。") from exc
        return {"ok": True}
