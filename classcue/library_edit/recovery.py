"""Recover interrupted library file moves from validated paths and the SQLite commit marker.

依据已校验的路径和 SQLite 提交标记，恢复中断的视频库文件搬运。
"""

from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import shutil
import sqlite3
from typing import Callable, TYPE_CHECKING

from filelock import FileLock

from classcue.library_edit.windows_recycle import (
    recycle_directory, recycle_receipt_path, restore_directory, write_recycle_record,
)

if TYPE_CHECKING:
    from classcue.video_store import VideoStore


class FileRecovery:
    def __init__(self, store: VideoStore) -> None:
        self.store = store

    @staticmethod
    def _remove_empty_recycle_directories(directory: Path) -> None:
        if not directory.exists() or getattr(directory.lstat(), "st_file_attributes", 0) & 0x400:
            return
        empty_candidates = []
        for root, directories, _files in os.walk(directory, topdown=True, followlinks=False):
            directories[:] = [name for name in directories
                              if not getattr((Path(root) / name).lstat(), "st_file_attributes", 0) & 0x400
                              and not (Path(root) / name).is_symlink()]
            empty_candidates.append(Path(root))
        for path in reversed(empty_candidates):
            try:
                path.rmdir()
            except OSError:
                pass

    def _rollback_moved_files(self, moved: list[dict[str, object]], trash_directory: Path) -> list[str]:
        """Move trashed files back after a failed delete.

        Files whose original location is occupied by a new conflict, or whose
        move-back fails, stay in the trash directory: recovery material is
        never deleted and conflicts are never overwritten.  Returns the trash
        paths that had to be retained.
        """
        retained: list[str] = []
        for record in reversed(moved):
            if not record.get("moved"):
                continue
            source = Path(str(record["trash"]))
            destination = Path(str(record["original"]))
            if not source.exists():
                if not self.matches_trash_record(record, destination):
                    retained.append(str(source))
                continue
            if not self.matches_trash_record(record, source):
                retained.append(str(source))
                continue
            if destination.exists():
                retained.append(str(source))
                continue
            try:
                self.move(record, source, destination)
            except OSError:
                retained.append(str(source))
        if not retained:
            self._remove_empty_recycle_directories(trash_directory)
        return retained

    @staticmethod
    def validate_path(path: Path) -> None:
        if not path.is_absolute() or path.resolve() != path:
            raise ValueError("文件路径无效或位置已变化，原件与恢复记录已保留")

    def identity(self, source: Path) -> dict[str, object]:
        self.validate_path(source)
        if not source.is_file() or getattr(source.lstat(), "st_file_attributes", 0) & 0x400:
            raise ValueError("文件位置无效，未移动任何原件")
        return {"size": source.stat().st_size, "sha256": self.store.file_hash(source)}

    @staticmethod
    def has_identity(record: dict) -> bool:
        return type(record.get("size")) is int and bool(record.get("sha256"))

    def validate_file_pair(self, record: dict, directory: Path | None) -> tuple[Path, Path]:
        original = Path(record["original"])
        trash = Path(record["trash"])
        self.validate_path(original)
        self.validate_path(trash)
        if (directory is None or trash == directory or not trash.is_relative_to(directory)
                or original.is_relative_to(directory)):
            raise ValueError("删除恢复记录位置无效，未移动任何文件")
        return original, trash

    def move(self, record: dict, source: Path, destination: Path) -> None:
        self.validate_path(source)
        self.validate_path(destination)
        if os.path.lexists(destination) or not self.matches_trash_record(record, source):
            raise OSError("文件位置或内容已变化，原件和恢复记录已保留")
        destination.parent.mkdir(parents=True, exist_ok=True)
        self._move_without_overwrite(source, destination, record)

    def _move_without_overwrite(self, source: Path, destination: Path, record: dict) -> None:
        try:
            if os.name == "nt":
                source.rename(destination)
                return
            os.link(source, destination)
        except OSError as error:
            if error.errno != errno.EXDEV:
                raise
            with source.open("rb") as original, destination.open("xb") as copy:
                shutil.copyfileobj(original, copy)
                copy.flush()
                os.fsync(copy.fileno())
            shutil.copystat(source, destination)
            if not (self.matches_trash_record(record, destination) and self.matches_trash_record(record, source)):
                raise OSError("跨磁盘搬运时文件内容已变化，已保留两处文件")
        source.unlink()

    def plan_recycle_file(self, record: dict, source: Path, destination: Path, directory: Path) -> None:
        record.update(original=str(source.absolute()), trash=str(destination), moved=True)
        self.validate_file_pair(record, directory)
        record.update(self.identity(source.absolute()))

    def journal_path(self) -> Path:
        return self.store.path.parent / "video-library-recycle.json"

    def finish_attempt(self, record: dict) -> None:
        journal = self.journal_path()
        if record.get("direction") == "undo" and record.get("directory") and record.get("committed"):
            self._remove_empty_recycle_directories(Path(record["directory"]))
        if record.get("directory"):
            try:
                recycle_receipt_path(Path(record["directory"])).unlink(missing_ok=True)
            except OSError:
                pass
        try:
            journal.unlink(missing_ok=True)
        except OSError:
            write_recycle_record(journal, {"completed": True})

    def lock(self) -> FileLock:
        return FileLock(str(self.store.path.parent / "video-library-recycle.lock"), timeout=30)

    def save_attempt(self, attempt: dict) -> None:
        write_recycle_record(self.journal_path(), attempt)

    @staticmethod
    def mark_attempt_committed(connection: sqlite3.Connection, attempt: dict) -> None:
        # The lock permits one outstanding attempt per library. One row is
        # enough to disambiguate retries of the same historical operation.
        connection.execute("INSERT OR REPLACE INTO library_recycle_commit(slot, attempt_id) VALUES (1, ?)",
                           (attempt["attempt_id"],))

    def _read_pending_attempt(self) -> dict | None:
        journal = self.journal_path()
        if not journal.is_file():
            return None
        record = json.loads(journal.read_text(encoding="utf-8"))
        if not isinstance(record, dict):
            raise ValueError("删除恢复记录格式无效，原件与记录已保留")
        if record.get("completed"):
            journal.unlink(missing_ok=True)
            return None
        return record

    @staticmethod
    def check_surviving_file_references(
        connection: sqlite3.Connection, video_ids: list[int], planned: list[dict], slide_root: str | Path | None,
    ) -> None:
        if not planned:
            return
        deleting = set(video_ids)
        moving = {str(Path(item["original"]).resolve()).casefold(): Path(item["original"]).name for item in planned}

        def check(raw_path: str | None, root: Path | None = None) -> None:
            if not raw_path:
                return
            path = Path(raw_path).expanduser()
            if root is not None:
                path = root / path
            filename = moving.get(str(path.resolve()).casefold())
            if filename is not None:
                raise ValueError(f"其他视频仍使用文件“{filename}”，已保留文件和历史记录")

        for row in connection.execute("SELECT id, video_path, audio_path FROM videos"):
            if row["id"] not in deleting:
                check(row["video_path"])
                check(row["audio_path"])
        if slide_root is not None:
            root = Path(slide_root).expanduser().resolve()
            for row in connection.execute("SELECT video_id, image_path FROM video_slides"):
                if row["video_id"] not in deleting:
                    check(row["image_path"], root)

    def recover_locked(self, *, before_file_changes: Callable[[], None] | None = None) -> None:
        attempt = self._read_pending_attempt()
        if attempt is None:
            return
        if "attempt_id" not in attempt:
            self._recover_legacy_delete(attempt, before_file_changes=before_file_changes)
            return
        with self.store.connect() as connection:
            committed = connection.execute("SELECT attempt_id FROM library_recycle_commit WHERE slot = 1").fetchone()
        if committed is not None and committed["attempt_id"] == attempt["attempt_id"]:
            # Cleanup can run repeatedly after an already committed operation.
            self.finish_attempt({**attempt, "committed": True})
            return
        if attempt.get("files") and before_file_changes is not None:
            before_file_changes()
        if attempt.get("direction") == "undo" and attempt.get("files"):
            # A file returned by an interrupted undo may already be referenced
            # by a newly registered video. Lock the check and the move together.
            with self.store.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                returning = [item for item in attempt["files"]
                             if not item.get("already_restored") and os.path.lexists(item["original"])
                             and not os.path.lexists(item["trash"])]
                self.check_surviving_file_references(connection, [], returning, attempt.get("slide_root"))
                self._compensate_attempt(attempt)
        else:
            self._compensate_attempt(attempt)
        self.finish_attempt(attempt)

    def _compensate_attempt(self, attempt: dict) -> None:
        undo = attempt.get("direction") == "undo"
        if not undo and attempt.get("direction") != "recycle":
            raise ValueError("文件恢复记录方向无效，原件和恢复记录已保留")
        directory = Path(attempt["directory"]) if attempt.get("directory") else None
        if directory is not None:
            self.validate_path(directory)
        files = attempt["files"]
        if not isinstance(files, list) or any(not isinstance(item, dict) for item in files):
            raise ValueError("文件恢复清单无效，原件和恢复记录已保留")
        pairs = [(item, *self.validate_file_pair(item, directory)) for item in files]
        if not pairs:
            return
        if not undo and attempt.get("shell_started") and not os.path.lexists(directory):
            if not all(self.matches_trash_record(item, original) for item, original, _ in pairs):
                try:
                    restore_directory(attempt.get("windows_recycle") or {"original": str(directory)})
                except (OSError, ValueError) as error:
                    raise OSError("删除未完成，原件和恢复记录已保留；可先在 Windows 回收站还原对应文件夹") from error
        if undo and attempt.get("shell_pending") and not os.path.lexists(directory):
            # If the Shell has not moved the bundle, prove the files are still
            # there before clearing the attempt. Missing bytes need review.
            shell_path = attempt.get("windows_recycle", {}).get("path")
            if shell_path and all(
                not os.path.lexists(original) and self.matches_trash_record(item, Path(shell_path) / trash.relative_to(directory))
                for item, original, trash in pairs
            ):
                return
        retained = False
        for item, original, trash in reversed(pairs):
            if undo and item.get("already_restored"):
                # A partial undo from an older run can already own this path.
                source, destination = trash, original
            else:
                source, destination = (original, trash) if undo else (trash, original)
            if not os.path.lexists(source) and self.matches_trash_record(item, destination):
                continue
            if (undo and item.get("already_restored")) or os.path.lexists(destination) or not self.matches_trash_record(item, source):
                retained = True
                continue
            try:
                self.move(item, source, destination)
            except (OSError, ValueError):
                retained = True
        if retained:
            raise OSError("上次文件操作尚未恢复，原件和恢复记录已保留；请排除文件冲突后重试")
        if not undo:
            self._remove_empty_recycle_directories(directory)

    def _recover_legacy_delete(
        self, record: dict, *, before_file_changes: Callable[[], None] | None,
    ) -> None:
        directory, files = Path(record["directory"]), record["files"]
        if not isinstance(files, list) or any(not isinstance(item, dict) for item in files):
            raise ValueError("删除恢复文件清单无效，原件与记录已保留")
        if not directory.is_absolute() or directory.resolve() != directory:
            raise ValueError("删除恢复目录位置已变化，原件与恢复记录已保留")
        for item in files:
            if item.get("moved"):
                self.validate_file_pair(item, directory)
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT payload_json FROM recycle_bin WHERE operation_id = ?",
                (record["operation_id"],),
            ).fetchone()
        if row is not None and json.loads(row["payload_json"]).get("files") == files:
            self.finish_attempt(record)
            return
        moved = [item for item in files if item.get("moved")]
        if moved and before_file_changes is not None:
            before_file_changes()
        if (moved and not directory.exists()
                and not all(self.matches_trash_record(item, Path(item["original"])) for item in moved)):
            restore_directory(record.get("windows_recycle") or {"original": str(directory)})
        retained = self._rollback_moved_files(files, directory)
        if retained:
            raise OSError("上次删除尚未恢复，原件和恢复记录已保留；请排除文件冲突后重试")
        self.finish_attempt(record)

    def matches_trash_record(self, record: dict[str, object], destination: Path) -> bool:
        """Only a same-name file with the exact bytes preserved at delete time
        counts as recycle material that a failed undo left in place."""
        expected_size = record.get("size")
        expected_hash = record.get("sha256")
        if type(expected_size) is not int or not expected_hash:
            return False
        try:
            if (not destination.is_file() or destination.is_symlink()
                    or getattr(destination.lstat(), "st_file_attributes", 0) & 0x400
                    or destination.stat().st_size != expected_size):
                return False
            return self.store.file_hash(destination) == expected_hash
        except OSError:
            return False
