"""Apply library edits, snapshots and their undo or redo transactions.

执行视频库编辑、数据快照及撤销或重做事务。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sqlite3
from typing import TYPE_CHECKING
import uuid

from filelock import FileLock

from classcue.windows_recycle import (
    recycle_directory, recycle_receipt_path, restore_directory, write_recycle_record,
)

if TYPE_CHECKING:
    from classcue.video_store import VideoStore


class LibraryEdits:
    def __init__(self, store: VideoStore) -> None:
        self.store = store
        self.path = store.path
        self.connect = store.connect

    _RECYCLE_CHILD_TABLES = (
        "study_sync_bases",
        "study_sync_receipts",
        "study_sync_schemes",
        "video_transcript_segments",
        "video_keyword_hits",
        "video_markers",
        "video_slides",
        "video_analysis_runs",
        "video_ai_chunks",
        "video_processing_metrics",
        "video_experiments",
        "video_share_imports",
        "video_secondary_views",
        "video_study_progress",
        "video_bookmarks",
        "question_analyses",
        "question_captures",
        "question_visuals",
        "bili_frames",
        "bili_study_runs",
        "bili_read_cache",
    )

    @staticmethod
    def _json_rows(connection: sqlite3.Connection, query: str, parameters: tuple = ()) -> list[dict[str, object]]:
        return [{key: row[key] for key in row.keys()} for row in connection.execute(query, parameters).fetchall()]

    @staticmethod
    def _insert_rows(connection: sqlite3.Connection, table: str, rows: list[dict[str, object]]) -> None:
        if not rows:
            return
        columns = list(rows[0])
        placeholders = ", ".join("?" for _ in columns)
        quoted = ", ".join(f'"{column}"' for column in columns)
        connection.executemany(
            f'INSERT INTO "{table}" ({quoted}) VALUES ({placeholders})',
            [tuple(row.get(column) for column in columns) for row in rows],
        )

    def _recycle_snapshot(
        self, connection: sqlite3.Connection, video_ids: list[int], folder_ids: list[int],
    ) -> dict[str, object]:
        videos = self._json_rows(
            connection,
            f"SELECT * FROM videos WHERE id IN ({','.join('?' for _ in video_ids)}) ORDER BY id",
            tuple(video_ids),
        ) if video_ids else []
        folders = self._json_rows(
            connection,
            f"SELECT * FROM video_folders WHERE id IN ({','.join('?' for _ in folder_ids)}) ORDER BY id",
            tuple(folder_ids),
        ) if folder_ids else []
        related: dict[str, list[dict[str, object]]] = {}
        for table in self._RECYCLE_CHILD_TABLES:
            if table == "video_secondary_views":
                slots = ",".join("?" for _ in video_ids)
                rows = self._json_rows(
                    connection,
                    f"SELECT * FROM {table} WHERE video_id IN ({slots}) OR secondary_video_id IN ({slots})",
                    tuple(video_ids) * 2,
                ) if video_ids else []
            elif table == "video_experiments":
                query = (
                    f"SELECT * FROM {table} WHERE video_id IN "
                    f"({','.join('?' for _ in video_ids)}) ORDER BY id"
                )
                rows = self._json_rows(connection, query, tuple(video_ids)) if video_ids else []
            else:
                query = (
                    f"SELECT * FROM {table} WHERE video_id IN "
                    f"({','.join('?' for _ in video_ids)})"
                )
                rows = self._json_rows(connection, query, tuple(video_ids)) if video_ids else []
            related[table] = rows
        experiment_ids = [str(row["id"]) for row in related["video_experiments"]]
        for table, column in (("llm_experiment_calls", "experiment_id"),
                              ("llm_experiment_steps", "experiment_id"),
                              ("llm_experiment_results", "experiment_id")):
            related[table] = self._json_rows(
                connection,
                f"SELECT * FROM {table} WHERE {column} IN ({','.join('?' for _ in experiment_ids)})",
                tuple(experiment_ids),
            ) if experiment_ids else []
        marker_ids = [int(row["id"]) for row in related["video_markers"]]
        for table in ("question_materials", "bili_marker_context"):
            related[table] = self._json_rows(
                connection,
                f"SELECT * FROM {table} WHERE marker_id IN ({','.join('?' for _ in marker_ids)})",
                tuple(marker_ids),
            ) if marker_ids else []
        run_ids = [str(row["id"]) for row in related["bili_study_runs"]]
        related["bili_run_trace"] = self._json_rows(
            connection,
            f"SELECT * FROM bili_run_trace WHERE run_id IN ({','.join('?' for _ in run_ids)})",
            tuple(run_ids),
        ) if run_ids else []
        return {"videos": videos, "folders": folders, "related": related}

    @staticmethod
    def _folder_tree(connection: sqlite3.Connection, folder_id: int) -> list[dict[str, object]]:
        return [{key: row[key] for key in row.keys()} for row in connection.execute(
            """
            WITH RECURSIVE tree(id, depth) AS (
                SELECT id, 0 FROM video_folders WHERE id = ?
                UNION ALL
                SELECT f.id, tree.depth + 1
                FROM video_folders f JOIN tree ON f.parent_id = tree.id
            )
            SELECT f.*, tree.depth FROM video_folders f JOIN tree ON tree.id = f.id
            ORDER BY tree.depth DESC, f.id
            """, (int(folder_id),),
        ).fetchall()]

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
                if not self._matches_trash_record(record, destination):
                    retained.append(str(source))
                continue
            if not self._matches_trash_record(record, source):
                retained.append(str(source))
                continue
            if destination.exists():
                retained.append(str(source))
                continue
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(source), str(destination))
            except OSError:
                retained.append(str(source))
        if not retained:
            LibraryEdits._remove_empty_recycle_directories(trash_directory)
        return retained

    def _move_file_into_trash(self, source: Path, destination: Path) -> dict[str, object]:
        """Move one managed file into the trash, recording its byte identity.

        The size and SHA-256 of the preserved bytes let a later undo decide
        whether a same-name file at the original location really is the
        recycle material rather than an unrelated external file.
        """
        # Read identity before moving: a failed read must not leave an
        # unrecorded moved file outside the caller's rollback list.
        identity = {
            "size": source.stat().st_size,
            "sha256": self.store.file_hash(source),
        }
        shutil.move(str(source), str(destination))
        return {
            "trash": str(destination),
            "moved": True,
            **identity,
        }

    def _folder_course_bindings(
        self, connection: sqlite3.Connection, folder_ids: list[int],
    ) -> list[dict[str, object]]:
        if not folder_ids:
            return []
        return self._json_rows(
            connection,
            f"SELECT id, folder_id FROM study_courses WHERE folder_id IN ({','.join('?' for _ in folder_ids)}) ORDER BY id",
            tuple(folder_ids),
        )

    def _recycle_journal(self) -> Path:
        return self.path.parent / "video-library-recycle.json"

    def _clear_recycle_journal(self, record: dict) -> None:
        journal = self._recycle_journal()
        try:
            journal.unlink(missing_ok=True)
        except OSError:
            write_recycle_record(journal, {"completed": True})
        try:
            recycle_receipt_path(Path(record["directory"])).unlink(missing_ok=True)
        except OSError:
            pass

    def _recover_pending_recycle(self) -> None:
        journal = self._recycle_journal()
        if not journal.is_file():
            return
        record = json.loads(journal.read_text(encoding="utf-8"))
        if not isinstance(record, dict):
            raise ValueError("删除恢复记录格式无效，原件与记录已保留")
        if record.get("completed"):
            journal.unlink(missing_ok=True)
            return
        directory, files = Path(record["directory"]), record["files"]
        if not isinstance(files, list) or any(not isinstance(item, dict) for item in files):
            raise ValueError("删除恢复文件清单无效，原件与记录已保留")
        if not directory.is_absolute() or directory.resolve() != directory:
            raise ValueError("删除恢复目录位置已变化，原件与恢复记录已保留")
        for item in files:
            if item.get("moved") and not Path(item["trash"]).is_relative_to(directory):
                raise ValueError("删除恢复记录位置无效，未移动任何文件")
        with self.connect() as connection:
            row = connection.execute(
                "SELECT payload_json FROM recycle_bin WHERE operation_id = ?",
                (record["operation_id"],),
            ).fetchone()
        if row is not None and json.loads(row["payload_json"]).get("files") == files:
            self._clear_recycle_journal(record)
            return
        moved = [item for item in files if item.get("moved")]
        if (moved and not directory.exists()
                and not all(self._matches_trash_record(item, Path(item["original"])) for item in moved)):
            restore_directory(record.get("windows_recycle") or {"original": str(directory)})
        retained = self._rollback_moved_files(files, directory)
        if retained:
            raise OSError("上次删除尚未恢复，原件和恢复记录已保留；请排除文件冲突后重试")
        self._clear_recycle_journal(record)

    def recover_pending_recycle(self) -> None:
        with FileLock(str(self.path.parent / "video-library-recycle.lock"), timeout=30):
            self._recover_pending_recycle()

    def _move_to_recycle_bin(
        self, kind: str, video_ids: list[int], folder_ids: list[int], trash_root: str | Path,
        slide_root: str | Path | None = None, *, redo_operation_id: str | None = None,
    ) -> dict[str, object]:
        with FileLock(str(self.path.parent / "video-library-recycle.lock"), timeout=30):
            self._recover_pending_recycle()
            return self._move_to_recycle_bin_locked(
                kind, video_ids, folder_ids, trash_root, slide_root,
                redo_operation_id=redo_operation_id,
            )

    def _move_to_recycle_bin_locked(
        self, kind: str, video_ids: list[int], folder_ids: list[int], trash_root: str | Path,
        slide_root: str | Path | None = None,
        *, redo_operation_id: str | None = None,
    ) -> dict[str, object]:
        operation_id = redo_operation_id or uuid.uuid4().hex
        trash_directory = Path(trash_root).expanduser().resolve() / (uuid.uuid4().hex if redo_operation_id else operation_id)
        windows_recycle = None
        pending = None
        moved: list[dict[str, object]] = []
        try:
            with self.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                if folder_ids:
                    snapshot = self._recycle_snapshot(connection, video_ids, folder_ids)
                else:
                    snapshot = self._recycle_snapshot(connection, video_ids, [])
                if not snapshot["videos"] and not snapshot["folders"]:
                    raise ValueError("要删除的内容不存在")
                label = (snapshot["folders"][-1]["name"] if snapshot["folders"]
                         else snapshot["videos"][0]["filename"])
                label = "".join("_" if char in '<>:"/\\|?*' or ord(char) < 32 else char
                                for char in label).strip(" .")[:60]
                trash_directory = trash_directory.with_name(
                    f"ClassCue - {label or 'video'} - {trash_directory.name}")
                if redo_operation_id:
                    latest = connection.execute(
                        "SELECT * FROM library_redo_history ORDER BY sequence DESC LIMIT 1"
                    ).fetchone()
                    if latest is None or latest["operation_id"] != redo_operation_id:
                        raise ValueError("重做记录已更新，请刷新后重试")
                    expected = json.loads(latest["payload_json"])
                    if self._folder_course_bindings(connection, folder_ids) != expected.get("course_bindings", []):
                        raise ValueError("文件夹的课程绑定已变化，无法重做删除；原记录已保留")
                    # Reopening a legacy library fills previously absent stat
                    # metadata. File byte identities are checked separately.
                    current_videos = {item["id"]: item for item in snapshot["videos"]}
                    for item in expected["snapshot"]["videos"]:
                        for field in ("source_size", "source_mtime_ns"):
                            if not item.get(field) and item["id"] in current_videos:
                                item[field] = current_videos[item["id"]].get(field)
                    if snapshot != expected["snapshot"]:
                        raise ValueError("恢复后的内容已被修改，无法重做删除；原记录已保留")
                    if folder_ids:
                        expected_ids = set(folder_ids)
                        current_ids = {item["id"] for folder_id in folder_ids
                                       for item in self._folder_tree(connection, folder_id)}
                        current_videos = {row["id"] for row in connection.execute(
                            f"SELECT id FROM videos WHERE library_folder_id IN ({','.join('?' for _ in folder_ids)})",
                            tuple(folder_ids),
                        )}
                        if current_ids != expected_ids or current_videos != set(video_ids):
                            raise ValueError("文件夹内已有新增内容，无法重做删除；原记录已保留")
                    for record in expected["files"]:
                        if not self._matches_trash_record(record, Path(record["original"])):
                            raise ValueError("恢复后的文件已被修改或移走，无法重做删除；原记录已保留")

                seen_paths: set[str] = set()
                for video in snapshot["videos"]:
                    for role, field in (("video", "video_path"), ("audio", "audio_path")):
                        raw_path = str(video.get(field) or "")
                        if not raw_path:
                            continue
                        source = Path(raw_path).expanduser()
                        key = str(source.resolve()).casefold()
                        if key in seen_paths:
                            continue
                        seen_paths.add(key)
                        record: dict[str, object] = {"role": role, "original": str(source), "moved": False}
                        managed_root = Path(trash_root).expanduser().resolve().parent
                        is_external_source = role == "video" and not source.resolve().is_relative_to(managed_root)
                        if source.is_file() and not is_external_source:
                            destination = trash_directory / role / f'{video["id"]}-{source.name}'
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            record.update(self._move_file_into_trash(source, destination))
                        moved.append(record)
                    if slide_root is not None:
                        for slide in snapshot["related"].get("video_slides", []):
                            if int(slide["video_id"]) != int(video["id"]):
                                continue
                            raw_path = str(slide.get("image_path") or "")
                            if not raw_path:
                                continue
                            source = (Path(slide_root).expanduser().resolve() / raw_path).resolve()
                            try:
                                source.relative_to(Path(slide_root).expanduser().resolve())
                            except ValueError:
                                continue
                            key = str(source).casefold()
                            if key in seen_paths:
                                continue
                            seen_paths.add(key)
                            record = {
                                "role": "slide",
                                "original": str(source),
                                "relative": raw_path,
                                "moved": False,
                            }
                            if source.is_file():
                                destination = trash_directory / "slides" / f'{video["id"]}-{source.name}'
                                destination.parent.mkdir(parents=True, exist_ok=True)
                                record.update(self._move_file_into_trash(source, destination))
                            moved.append(record)

                # Marker-owned screenshots join the same recycle record so undo
                # restores their bytes through the shared file rollback below.
                from classcue.question_captures import QuestionCaptures
                from classcue.bilibili_frames import FrameStore
                for role, table, owner in (
                    ("capture", "question_captures", QuestionCaptures(self.store)),
                    ("frame", "bili_frames", FrameStore(self.store)),
                ):
                    for row in snapshot["related"].get(table, []):
                        source = owner.path(str(row["id"]))
                        key = str(source).casefold()
                        if key in seen_paths:
                            continue
                        seen_paths.add(key)
                        record = {"role": role, "original": str(source), "moved": False}
                        if source.is_file():
                            destination = trash_directory / f"{role}s" / f'{row["video_id"]}-{source.name}'
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            record.update(self._move_file_into_trash(source, destination))
                        moved.append(record)

                payload = {**snapshot, "files": moved}
                if redo_operation_id:
                    connection.execute(
                        "UPDATE recycle_bin SET payload_json = ?, undone_at = NULL WHERE operation_id = ?",
                        (json.dumps(payload, ensure_ascii=False), operation_id),
                    )
                    connection.execute("UPDATE library_undo_history SET undone_at = NULL WHERE operation_id = ?", (operation_id,))
                    connection.execute("DELETE FROM library_redo_history WHERE operation_id = ?", (operation_id,))
                else:
                    connection.execute("DELETE FROM library_redo_history")
                    connection.execute(
                        "INSERT INTO recycle_bin(operation_id, kind, payload_json) VALUES (?, ?, ?)",
                        (operation_id, kind, json.dumps(payload, ensure_ascii=False)),
                    )
                    connection.execute(
                        "INSERT INTO library_undo_history(operation_id, kind) VALUES (?, ?)",
                        (operation_id, kind),
                    )
                if video_ids:
                    connection.execute(
                        f"DELETE FROM videos WHERE id IN ({','.join('?' for _ in video_ids)})",
                        tuple(video_ids),
                    )
                for folder in snapshot["folders"]:
                    connection.execute("DELETE FROM video_folders WHERE id = ?", (int(folder["id"]),))
                # The local folder is transactional staging, not a second bin.
                # Recycle before committing so a Shell failure rolls back the
                # library deletion and returns every staged file to its owner.
                pending = {"operation_id": operation_id, "directory": str(trash_directory), "files": moved}
                write_recycle_record(self._recycle_journal(), pending)
                windows_recycle = recycle_directory(trash_directory)
                if (windows_recycle is None and any(item.get("moved") for item in moved)
                        and not trash_directory.exists()):
                    raise OSError("Windows 未返回回收凭据，正在恢复原件")
                if windows_recycle is not None:
                    pending["windows_recycle"] = windows_recycle
                    write_recycle_record(self._recycle_journal(), pending)
                    payload["windows_recycle"] = windows_recycle
                    connection.execute(
                        "UPDATE recycle_bin SET payload_json = ? WHERE operation_id = ?",
                        (json.dumps(payload, ensure_ascii=False), operation_id),
                    )
        except Exception as error:
            if (pending is not None and any(item.get("moved") for item in moved)
                    and not trash_directory.exists()):
                try:
                    restore_directory(windows_recycle or {"original": str(trash_directory)})
                except (OSError, ValueError) as restore_error:
                    raise OSError(
                        "删除未完成，原件和恢复记录已保留；"
                        "可先在 Windows 回收站还原对应的 ClassCue 文件夹，再重试删除"
                    ) from restore_error
            retained = self._rollback_moved_files(moved, trash_directory)
            if retained:
                raise OSError(
                    f"删除失败，{len(retained)} 个未能还原的原件已保留在 {trash_directory}"
                ) from error
            if pending is not None:
                self._clear_recycle_journal(pending)
            raise
        if pending is not None:
            self._clear_recycle_journal(pending)
        from classcue.question_captures import QuestionCaptures
        QuestionCaptures(self.store).collect()
        from classcue.bilibili_frames import FrameStore
        FrameStore(self.store).collect()
        return {
            "operation_id": operation_id,
            "kind": kind,
            "videos": len(snapshot["videos"]),
            "folders": len(snapshot["folders"]),
        }

    def trash_video(
        self, video_id: int, trash_root: str | Path, slide_root: str | Path | None = None,
    ) -> dict[str, object]:
        return self._move_to_recycle_bin("video", [int(video_id)], [], trash_root, slide_root)

    def trash_folder(
        self, folder_id: int, trash_root: str | Path, slide_root: str | Path | None = None,
    ) -> dict[str, object]:
        with self.connect() as connection:
            folders = self._folder_tree(connection, int(folder_id))
            if not folders:
                raise ValueError("文件夹不存在")
            ids = [int(folder["id"]) for folder in folders]
            placeholders = ",".join("?" for _ in ids)
            videos = connection.execute(
                f"SELECT id FROM videos WHERE library_folder_id IN ({placeholders})", tuple(ids),
            ).fetchall()
            video_ids = [int(row["id"]) for row in videos]
        return self._move_to_recycle_bin("folder", video_ids, ids, trash_root, slide_root)

    def _matches_trash_record(self, record: dict[str, object], destination: Path) -> bool:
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

    @staticmethod
    def _slide_restore_destination(
        record: dict[str, object], slide_root: Path, payload: dict[str, object],
    ) -> Path | None:
        """Resolve a recycled slide image against the active slide root.

        Slide rows address images relative to the slide directory, so after a
        media-root change between delete and undo the file must come back under
        the current root, not the recorded absolute original.  Legacy payloads
        predate the stored relative path; theirs is recovered from the
        snapshotted slide rows by suffix match.  Returns None when no safe
        relative path is known, in which case the caller keeps the original.
        """
        relative = str(record.get("relative") or "")
        if not relative:
            original_parts = [os.path.normcase(part) for part in Path(str(record["original"])).parts]
            candidates = [
                raw for raw in (
                    str(row.get("image_path") or "")
                    for row in payload.get("related", {}).get("video_slides", [])
                )
                if raw and not Path(raw).is_absolute()
                and original_parts[-len(Path(raw).parts):] == [
                    os.path.normcase(part) for part in Path(raw).parts
                ]
            ]
            if candidates:
                relative = max(candidates, key=lambda item: len(Path(item).parts))
        if not relative or Path(relative).is_absolute():
            return None
        root = slide_root.expanduser().resolve()
        destination = (slide_root / relative).resolve()
        try:
            destination.relative_to(root)
        except ValueError:
            return None
        return destination

    def undo_latest_recycle(
        self, trash_root: str | Path, slide_root: str | Path | None = None,
        *, expected_operation_id: str | None = None,
    ) -> dict[str, object]:
        self.recover_pending_recycle()
        moved_back: list[dict[str, object]] = []
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM recycle_bin WHERE undone_at IS NULL ORDER BY created_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
            if row is None:
                raise ValueError("没有可撤销的删除操作")
            if expected_operation_id is not None and row["operation_id"] != expected_operation_id:
                raise ValueError("撤销记录已更新，请刷新后重试")
            payload = json.loads(row["payload_json"])
            files = payload.get("files", [])
            windows_recycle = payload.get("windows_recycle")
            if windows_recycle is not None:
                staging = Path(windows_recycle["original"])
                # Also accept a bundle the user restored in Windows already.
                if not staging.exists():
                    for record in files:
                        if not record.get("moved"):
                            continue
                        destination = Path(record["original"])
                        if slide_root is not None and record.get("role") == "slide":
                            destination = self._slide_restore_destination(
                                record, Path(slide_root), payload) or destination
                        if destination.exists():
                            raise ValueError(f"原位置已有同名文件：{destination.name}")
                    restore_directory(windows_recycle)
                for record in files:
                    if not record.get("moved"):
                        continue
                    source = Path(record["trash"])
                    if source.is_file() and not self._matches_trash_record(record, source):
                        raise ValueError("回收文件内容已变化，未恢复学习记录；原件已保留")
            # Legacy payloads predate per-file byte identities; their trash
            # copies are the only identity basis left.  All fallible stat/hash
            # work and its commit happen before any move so a restore that
            # later fails (and rolls back its own transaction) cannot lose the
            # evidence that recognizes bytes a failed compensation left in place.
            backfilled = False
            for record in files:
                if not record.get("moved"):
                    continue
                if type(record.get("size")) is int and record.get("sha256"):
                    continue
                source = Path(str(record["trash"]))
                if not source.is_file():
                    continue
                record["size"] = source.stat().st_size
                record["sha256"] = self.store.file_hash(source)
                backfilled = True
            if backfilled:
                connection.execute(
                    "UPDATE recycle_bin SET payload_json = ? WHERE operation_id = ?",
                    (json.dumps(payload, ensure_ascii=False), row["operation_id"]),
                )
                connection.commit()
            try:
                for record in files:
                    if not record.get("moved"):
                        continue
                    source = Path(str(record["trash"]))
                    destination = Path(str(record["original"]))
                    if slide_root is not None and record.get("role") == "slide":
                        relocated = self._slide_restore_destination(
                            record, Path(slide_root), payload)
                        if relocated is not None:
                            destination = relocated
                    if not source.is_file():
                        if self._matches_trash_record(record, destination):
                            # A previous undo restored this file in place and
                            # then failed to return it; accept it and continue.
                            continue
                        if destination.exists():
                            if record.get("sha256"):
                                raise ValueError(
                                    f"回收站文件不存在：{source.name}；"
                                    "原位置同名文件与删除时的字节记录不一致，未覆盖")
                            raise ValueError(
                                f"回收站文件不存在：{source.name}；"
                                "原位置已有同名文件且缺少删除时的字节记录，未覆盖")
                        raise ValueError(f"回收站文件不存在：{source.name}")
                    if destination.exists():
                        raise ValueError(f"原位置已有同名文件：{destination.name}")
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(source), str(destination))
                    moved_back.append({"source": str(destination), "destination": str(source)})

                folder_rows = payload.get("folders", [])
                folder_map = {int(item["id"]): item for item in folder_rows}
                def folder_depth(item: dict[str, object]) -> int:
                    depth = 0
                    parent = item.get("parent_id")
                    seen: set[int] = set()
                    while parent is not None and int(parent) in folder_map and int(parent) not in seen:
                        seen.add(int(parent))
                        depth += 1
                        parent = folder_map[int(parent)].get("parent_id")
                    return depth
                folders = sorted(folder_rows, key=lambda item: (folder_depth(item), int(item["id"])))
                self._insert_rows(connection, "video_folders", folders)
                self._insert_rows(connection, "videos", payload.get("videos", []))
                related = payload.get("related", {})
                for table in (
                    "video_transcript_segments", "video_keyword_hits", "video_markers",
                    "study_sync_bases", "study_sync_receipts", "study_sync_schemes",
                    "video_slides",
                    "video_analysis_runs", "video_ai_chunks", "video_processing_metrics",
                    "video_experiments", "llm_experiment_calls", "llm_experiment_steps",
                    "llm_experiment_results",
                    "video_share_imports",
                    "video_study_progress", "video_bookmarks",
                    "question_materials", "question_analyses", "question_captures", "question_visuals",
                    "bili_marker_context", "bili_study_runs", "bili_run_trace",
                    "bili_frames", "bili_read_cache",
                ):
                    self._insert_rows(connection, table, related.get(table, []))
                # Restore links only when both recordings still exist, preserving later choices.
                for view in related.get("video_secondary_views", []):
                    connection.execute(
                        "INSERT OR IGNORE INTO video_secondary_views(video_id, secondary_video_id, offset_ms, use_primary_audio) "
                        "SELECT ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM videos WHERE id = ?) "
                        "AND EXISTS (SELECT 1 FROM videos WHERE id = ?)",
                        (view["video_id"], view["secondary_video_id"], view["offset_ms"], view.get("use_primary_audio", 0),
                         view["video_id"], view["secondary_video_id"]),
                    )
                # Undo recreates these rows and their files; keeping the queued
                # cleanup entries would let the next collect() delete the
                # restored screenshots, so remove exactly the restored ids here.
                for table, garbage_table in (
                    ("question_captures", "question_capture_garbage"),
                    ("bili_frames", "bili_frame_garbage"),
                ):
                    restored_ids = [str(item["id"]) for item in related.get(table, [])]
                    if restored_ids:
                        connection.executemany(
                            f"DELETE FROM {garbage_table} WHERE id = ?",
                            [(value,) for value in restored_ids],
                        )
                connection.execute(
                    "UPDATE recycle_bin SET undone_at = CURRENT_TIMESTAMP WHERE operation_id = ?",
                    (row["operation_id"],),
                )
                connection.execute(
                    "UPDATE library_undo_history SET undone_at = CURRENT_TIMESTAMP WHERE operation_id = ?",
                    (row["operation_id"],),
                )
                restored_files = []
                for record in files:
                    if not record.get("moved"):
                        continue
                    original = Path(record["original"])
                    if slide_root is not None and record.get("role") == "slide":
                        original = self._slide_restore_destination(record, Path(slide_root), payload) or original
                    restored_files.append({**record, "original": str(original)})
                connection.execute(
                    "INSERT OR REPLACE INTO library_redo_history(operation_id, payload_json) VALUES (?, ?)",
                    (row["operation_id"], json.dumps({
                        "snapshot": self._recycle_snapshot(
                            connection, [item["id"] for item in payload.get("videos", [])],
                            [item["id"] for item in payload.get("folders", [])]),
                        "course_bindings": self._folder_course_bindings(
                            connection, [item["id"] for item in payload.get("folders", [])]),
                        "files": restored_files,
                    }, ensure_ascii=False)),
                )
                # Commit failures must use the same file rollback as failed inserts.
                connection.commit()
            except Exception as error:
                retained: list[str] = []
                for record in reversed(moved_back):
                    source = Path(record["source"])
                    destination = Path(record["destination"])
                    if not source.exists():
                        continue
                    if destination.exists():
                        retained.append(str(source))
                        continue
                    try:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(source), str(destination))
                    except OSError:
                        retained.append(str(source))
                if retained:
                    raise OSError(
                        f"撤销失败，{len(retained)} 个未能退回回收站的原件已保留在原位置："
                        f"{'、'.join(retained)}；排除故障后可重试撤销"
                    ) from error
                raise
        if windows_recycle is not None:
            # Remove only empty staging directories. Unexpected files must stay.
            self._remove_empty_recycle_directories(Path(windows_recycle["original"]))
        return {
            "operation_id": row["operation_id"],
            "kind": row["kind"],
            "videos": len(payload.get("videos", [])),
            "folders": len(payload.get("folders", [])),
        }

    def latest_recycle(self) -> dict[str, object] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT operation_id, kind, payload_json, created_at FROM recycle_bin "
                "WHERE undone_at IS NULL ORDER BY created_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        payload = json.loads(row["payload_json"])
        return {
            "operation_id": row["operation_id"],
            "kind": row["kind"],
            "videos": len(payload.get("videos", [])),
            "folders": len(payload.get("folders", [])),
            "created_at": row["created_at"],
        }

    @staticmethod
    def library_positions(
        connection: sqlite3.Connection, keys: list[tuple[str, int]],
    ) -> list[dict[str, object]]:
        positions = []
        for kind, item_id in keys:
            table, parent = ("video_folders", "parent_id") if kind == "folder" else ("videos", "library_folder_id")
            row = connection.execute(
                f"SELECT id, {parent} AS parent_id, library_order FROM {table} WHERE id = ?", (item_id,),
            ).fetchone()
            if row is None:
                raise ValueError("要撤销的项目已不存在，请先恢复被删除的项目")
            positions.append({"type": kind, **dict(row)})
        return positions

    def record_library_layout(
        self, connection: sqlite3.Connection, kind: str, before: list[dict[str, object]],
        visible_order: list[dict[str, object]],
    ) -> None:
        after = self.library_positions(connection, [(item["type"], item["id"]) for item in before])
        if before == after and (not before or visible_order == self.library_directory_order(connection, before[0]["parent_id"])):
            return
        connection.execute("DELETE FROM library_redo_history")
        connection.execute(
            "INSERT INTO library_undo_history(operation_id, kind, payload_json) VALUES (?, ?, ?)",
            (uuid.uuid4().hex, kind, json.dumps({
                "before": before, "after": after, "visible_order": visible_order,
                "after_order": self.library_directory_order(connection, after[0]["parent_id"]),
            })),
        )

    @staticmethod
    def library_directory_order(connection: sqlite3.Connection, parent_id: int | None) -> list[dict[str, object]]:
        return [{"type": row["kind"], "id": row["id"]} for row in connection.execute(
            "SELECT 'folder' AS kind, id, library_order FROM video_folders WHERE parent_id IS ? "
            "UNION ALL SELECT 'video' AS kind, id, library_order FROM videos WHERE library_folder_id IS ? AND is_secondary = 0 "
            "ORDER BY library_order, id",
            (parent_id, parent_id),
        )]

    def library_visible_order(
        self, connection: sqlite3.Connection, parent_id: int | None, previous: list[tuple[str, int]] | None,
    ) -> list[dict[str, object]]:
        current = self.library_directory_order(connection, parent_id)
        if previous is None:
            return current
        known = {(item["type"], item["id"]) for item in current}
        provided = set(previous)
        if len(provided) != len(previous) or provided - known:
            raise ValueError("原排序包含重复或不属于当前目录的项目，请刷新后重试")
        return [{"type": kind, "id": item_id} for kind, item_id in previous] + [
            item for item in current if (item["type"], item["id"]) not in provided
        ]

    def latest_library_undo(self) -> dict[str, object] | None:
        return self._latest_library_history()

    def latest_library_redo(self) -> dict[str, object] | None:
        return self._latest_library_history(redo=True)

    def _latest_library_history(self, *, redo=False) -> dict[str, object] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT h.* FROM library_undo_history h JOIN library_redo_history r USING(operation_id) "
                "ORDER BY r.sequence DESC LIMIT 1" if redo else
                "SELECT * FROM library_undo_history WHERE undone_at IS NULL ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            result = {"operation_id": row["operation_id"], "kind": row["kind"]}
            if row["kind"] in {"video", "folder"}:
                recycled = connection.execute(
                    "SELECT payload_json FROM recycle_bin WHERE operation_id = ?", (row["operation_id"],),
                ).fetchone()
                payload = json.loads(recycled["payload_json"])
                result.update(videos=len(payload.get("videos", [])), folders=len(payload.get("folders", [])))
            return result

    def undo_latest_library_edit(
        self, trash_root: str | Path, slide_root: str | Path | None = None,
        *, redo: bool = False,
    ) -> dict[str, object]:
        self.recover_pending_recycle()
        verb = "重做" if redo else "撤销"
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT h.* FROM library_undo_history h JOIN library_redo_history r USING(operation_id) "
                "ORDER BY r.sequence DESC LIMIT 1" if redo else
                "SELECT * FROM library_undo_history WHERE undone_at IS NULL ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            if row is None:
                raise ValueError("没有可重做的视频库操作" if redo else "没有可撤销的视频库操作")
            if row["kind"] not in {"video", "folder"}:
                payload = json.loads(row["payload_json"])
                before, after = (payload["after"], payload["before"]) if redo else (payload["before"], payload["after"])
                keys = [(item["type"], item["id"]) for item in before]
                if self.library_positions(connection, keys) != after:
                    raise ValueError(f"项目位置已被其他操作修改，无法{verb}；原记录已保留")
                parents = {item["id"]: item["parent_id"] for item in before if item["type"] == "folder"}
                for item in before:
                    ancestor = item["parent_id"]
                    visited = {item["id"]} if item["type"] == "folder" else set()
                    while ancestor is not None:
                        if ancestor in visited:
                            raise ValueError(f"{verb}会形成文件夹循环，原记录已保留")
                        visited.add(ancestor)
                        folder = connection.execute(
                            "SELECT parent_id FROM video_folders WHERE id = ?", (ancestor,),
                        ).fetchone()
                        if folder is None:
                            raise ValueError(f"{'目标' if redo else '原'}文件夹已不存在，请先恢复文件夹后重试")
                        ancestor = parents.get(ancestor, folder["parent_id"])
                for item in before:
                    table, parent = ("video_folders", "parent_id") if item["type"] == "folder" else ("videos", "library_folder_id")
                    connection.execute(
                        f"UPDATE {table} SET {parent} = ?, library_order = ? WHERE id = ?",
                        (item["parent_id"], item["library_order"], item["id"]),
                    )
                connection.execute(
                    ("UPDATE library_undo_history SET undone_at = NULL WHERE operation_id = ?" if redo else
                     "UPDATE library_undo_history SET undone_at = CURRENT_TIMESTAMP WHERE operation_id = ?"),
                    (row["operation_id"],),
                )
                if redo:
                    connection.execute("DELETE FROM library_redo_history WHERE operation_id = ?", (row["operation_id"],))
                else:
                    connection.execute(
                        "INSERT OR REPLACE INTO library_redo_history(operation_id) VALUES (?)", (row["operation_id"],),
                    )
                parent_id = before[0]["parent_id"]
                current_order = self.library_directory_order(connection, parent_id)
                known = {(item["type"], item["id"]) for item in current_order}
                visible = [item for item in payload.get("after_order" if redo else "visible_order", current_order)
                           if (item["type"], item["id"]) in known]
                visible_keys = {(item["type"], item["id"]) for item in visible}
                visible.extend(item for item in current_order if (item["type"], item["id"]) not in visible_keys)
                return {"operation_id": row["operation_id"], "kind": row["kind"], "parent_id": parent_id,
                        "ordered_items": visible}
            recycled = connection.execute(
                "SELECT payload_json FROM recycle_bin WHERE operation_id = ?", (row["operation_id"],),
            ).fetchone()
            payload = json.loads(recycled["payload_json"])
            folders = payload.get("folders", [])
            folder_ids = {item["id"] for item in folders}
            parent_id = next((item["parent_id"] for item in folders if item["parent_id"] not in folder_ids), None)
            if not folders:
                parent_id = payload["videos"][0]["library_folder_id"]
        # File restoration retains the recycle bin's compensation and retry handling.
        if redo:
            result = self._move_to_recycle_bin(
                row["kind"], [item["id"] for item in payload.get("videos", [])],
                [item["id"] for item in folders], trash_root, slide_root, redo_operation_id=row["operation_id"],
            )
        else:
            result = self.undo_latest_recycle(trash_root, slide_root, expected_operation_id=row["operation_id"])
        with self.connect() as connection:
            return {**result, "parent_id": parent_id,
                    "ordered_items": self.library_directory_order(connection, parent_id)}
