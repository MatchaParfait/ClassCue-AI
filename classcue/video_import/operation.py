"""Track video imports, cancellation, and ownership of temporary files.
记录视频导入的状态、取消请求和暂存文件归属。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import shutil
from threading import RLock
import time
from uuid import uuid4

from filelock import FileLock


class ImportCancelled(Exception):
    pass



class ImportOperation:
    def __init__(self, database: Path, library: Path, filename: str | None = None, *,
                 secondary_for: int | None = None):
        self.id = uuid4().hex
        self.database = database.absolute()
        self.library = library.absolute()
        self.secondary_for = secondary_for
        self.secondary_bound = False
        self.lock = RLock()
        self.status = "ready"
        self.cancel_requested = False
        self.committing = False
        self.video_id: int | None = None
        self.existed = False
        self.result: dict | None = None
        self.error: str | None = None
        self.finished_at: float | None = None
        self.created_at = time.monotonic()
        self.filename = filename
        self.acknowledged = False
        self._terminal = "failed"
        self._owned: dict[Path, tuple[int, int, int]] = {}
        self._cleanup_errors: list[dict] = []

    def start(self, filename: str | None = None) -> None:
        with self.lock:
            if self.status == "cancelled":
                raise ImportCancelled("导入已取消")
            if self.status != "ready":
                raise ValueError("该导入请求已经使用，请查询原操作结果")
            if filename:
                self.filename = filename
            self.status = "running"

    def checkpoint(self) -> None:
        with self.lock:
            if self.cancel_requested and not self.committing:
                raise ImportCancelled("导入已取消")

    def begin_commit(self) -> None:
        # The same lock orders cancellation against entry to the commit section.
        with self.lock:
            self.checkpoint()
            self.committing = True

    def cancel(self) -> dict:
        with self.lock:
            self.cancel_requested = True
            if self.status == "ready":
                self.status = "cancelled"
                self.finished_at = time.monotonic()
            elif self.status == "running":
                self.status = "cancelling"
            return self.snapshot()

    def own(self, path: Path, *, directory: bool = False, recursive: bool = True) -> None:
        path = path.absolute()
        if path.resolve() != path or not path.is_relative_to(self.library) or path == self.library:
            raise ValueError("导入暂存路径不在本次视频库内")
        stat = path.stat()
        with self.lock:
            self._owned[path] = (stat.st_dev, stat.st_ino, (1 if recursive else 2) if directory else 0)

    def keep(self, path: Path) -> None:
        with self.lock:
            self._owned.pop(path.absolute(), None)

    def committed(self, video_id: int, path: Path, existed: bool) -> None:
        with self.lock:
            self.video_id, self.existed = video_id, existed
            self.keep(path)
            self.keep(path.parent)

    def mark_secondary_bound(self) -> None:
        with self.lock:
            self.secondary_bound = True

    def file_hash(self, path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as source:
            while True:
                self.checkpoint()
                chunk = source.read(4 * 1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        self.checkpoint()
        return digest.hexdigest()

    def cleanup(self) -> None:
        errors = []
        # The worker has exited before cleanup; the library lock excludes another
        # process publishing or renaming a recording while ownership is checked.
        with FileLock(str(self.database.parent / "video-library.lock"), timeout=30):
            for path, identity in sorted(self._owned.items(), key=lambda item: len(item[0].parts), reverse=True):
                try:
                    if not path.exists() and not path.is_symlink():
                        self.keep(path)
                        continue
                    stat = path.lstat()
                    if (path.resolve() != path or path.is_symlink()
                            or (stat.st_dev, stat.st_ino) != identity[:2]):
                        raise ValueError("暂存文件身份已变化，未删除")
                    if identity[2] == 1:
                        shutil.rmtree(path)
                    elif identity[2] == 2:
                        path.rmdir()
                    else:
                        path.unlink()
                    self.keep(path)
                except (OSError, ValueError) as exc:
                    size = 0
                    try:
                        files = path.rglob("*") if identity[2] == 1 else [] if identity[2] == 2 else [path]
                        size = sum(item.stat().st_size for item in files if item.is_file() and not item.is_symlink())
                    except OSError:
                        pass
                    errors.append({"filename": path.name, "bytes": size, "error": str(exc)})
        with self.lock:
            self._cleanup_errors = errors

    def finish(self, result: dict | None = None, error: str | None = None) -> dict:
        with self.lock:
            self.result, self.error = result, error
            cancelled_before_completion = self.cancel_requested and not (
                self.secondary_for is not None and self.committing
            )
            self._terminal = "succeeded" if result else "cancelled" if cancelled_before_completion else "failed"
        try:
            self.cleanup()
        except (OSError, ValueError, TimeoutError) as exc:
            with self.lock:
                self._cleanup_errors = [{"filename": "导入暂存", "bytes": 0, "error": str(exc)}]
        with self.lock:
            self.status = "cleanup_failed" if self._cleanup_errors else self._terminal
            self.finished_at = time.monotonic()
            return self.snapshot()

    def retry_cleanup(self) -> dict:
        with self.lock:
            if self.status != "cleanup_failed":
                return self.snapshot()
            self.status = "cancelling"
        return self.finish(self.result, self.error)

    def acknowledge(self) -> dict:
        with self.lock:
            if self.status not in {"succeeded", "failed", "cancelled"}:
                raise ValueError("导入或清理尚未完成，请先核对结果")
            self.acknowledged = True
            return self.snapshot()

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "id": self.id, "status": self.status, "filename": self.filename,
                **({"secondary_for": self.secondary_for} if self.secondary_for is not None else {}),
                "cancel_requested": self.cancel_requested,
                "result": self.result, "error": self.error,
                "cleanup_errors": list(self._cleanup_errors),
                "remaining_bytes": sum(item["bytes"] for item in self._cleanup_errors),
            }


class VideoImports:
    def __init__(self):
        self.lock = RLock()
        self.operations: dict[str, ImportOperation] = {}

    def create(self, database: Path, library: Path, filename: str | None = None, *,
               secondary_for: int | None = None) -> ImportOperation:
        with self.lock:
            cutoff = time.monotonic() - 3600
            for key, operation in list(self.operations.items()):
                if ((operation.acknowledged and operation.finished_at is not None and operation.finished_at < cutoff
                     and operation.status in {"succeeded", "failed", "cancelled"})
                        or (operation.status == "ready" and operation.created_at < cutoff)):
                    del self.operations[key]
            if len(self.operations) >= 1000:
                raise ValueError("导入记录过多，请稍后重试")
            operation = ImportOperation(database, library, filename, secondary_for=secondary_for)
            self.operations[operation.id] = operation
            return operation

    def pending(self, database: Path, *, secondary_for: int | None = None) -> list[dict]:
        with self.lock:
            return [
                operation.snapshot() for operation in self.operations.values()
                if operation.database == database.absolute() and operation.secondary_for == secondary_for
                and not operation.acknowledged
            ]

    def get(self, identity: str, database: Path) -> ImportOperation:
        with self.lock:
            operation = self.operations.get(identity)
            if operation is None or operation.database != database.absolute():
                raise KeyError(identity)
            return operation

    def has_conflicts(self, current: ImportOperation | None = None) -> bool:
        with self.lock:
            return any(
                operation is not current and operation.status in {"running", "cancelling", "cleanup_failed"}
                for operation in self.operations.values()
            )
