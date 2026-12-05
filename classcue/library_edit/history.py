"""Apply library edits, snapshots and their undo or redo transactions.

执行视频库编辑、数据快照及撤销或重做事务。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
from typing import Callable, TYPE_CHECKING
import uuid

from classcue.course_identity import bindings_for_folders, restore_bindings
from classcue.library_edit import recovery

if TYPE_CHECKING:
    from classcue.video_store import VideoStore


class LibraryEdits:
    def __init__(self, store: VideoStore) -> None:
        self.store = store
        self.recovery = recovery.FileRecovery(store)
        self._session_floor = 0

    def begin_session(self) -> None:
        """Hide earlier shortcut history while keeping recovery and recycle records."""
        with self.connect() as connection:
            self._session_floor = connection.execute(
                "SELECT COALESCE(MAX(sequence), 0) FROM library_undo_history"
            ).fetchone()[0]

    def connect(self) -> sqlite3.Connection:
        return self.store.connect()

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

    def recover_pending_recycle(self) -> None:
        with self.recovery.lock():
            self.recovery.recover_locked()

    @staticmethod
    def _tree_video_ids(connection: sqlite3.Connection, folder_ids: list[int]) -> list[int]:
        slots = ",".join("?" for _ in folder_ids)
        return [row["id"] for row in connection.execute(
            f"SELECT id FROM videos WHERE library_folder_id IN ({slots}) ORDER BY id", tuple(folder_ids),
        )] if folder_ids else []

    @staticmethod
    def _owned_secondary_ids(
        connection: sqlite3.Connection, roots: set[int], *, folder_members: set[int] | None = None,
    ) -> set[int]:
        # Begin with visible roots. Removing a candidate with an outside owner
        # can in turn make another candidate shared, so close that set first.
        candidates = set(folder_members or ()) - roots
        if roots:
            slots = ",".join("?" for _ in roots)
            candidates.update(row["id"] for row in connection.execute(
                f"SELECT v.id FROM video_secondary_views s JOIN videos v ON v.id = s.secondary_video_id "
                f"WHERE v.is_secondary = 1 AND s.video_id IN ({slots})", tuple(roots),
            ))
        candidates -= roots
        if not candidates:
            return set()
        owners = {candidate: set() for candidate in candidates}
        slots = ",".join("?" for _ in candidates)
        for row in connection.execute(
            f"SELECT video_id, secondary_video_id FROM video_secondary_views WHERE secondary_video_id IN ({slots})",
            tuple(candidates),
        ):
            owners[row["secondary_video_id"]].add(row["video_id"])
        while True:
            kept = {
                candidate for candidate in candidates
                if len(owners[candidate]) <= 1 and owners[candidate] <= roots | candidates
            }
            if kept == candidates:
                return kept
            candidates = kept

    def _select_delete_videos(
        self, connection: sqlite3.Connection, roots: list[int], folder_ids: list[int],
        secondary_owner_id: int | None,
    ) -> list[int]:
        if secondary_owner_id is not None:
            return sorted(self._owned_secondary_ids(connection, {secondary_owner_id}))
        if folder_ids:
            members = set(self._tree_video_ids(connection, folder_ids))
            slots = ",".join("?" for _ in members)
            visible = {row["id"] for row in connection.execute(
                f"SELECT id FROM videos WHERE is_secondary = 0 AND id IN ({slots})", tuple(members),
            )} if members else set()
            return sorted(visible | self._owned_secondary_ids(connection, visible, folder_members=members))
        return sorted(set(roots) | self._owned_secondary_ids(connection, set(roots)))

    @staticmethod
    def _check_secondary_owners(
        connection: sqlite3.Connection, video_ids: list[int], secondary_owner_id: int | None,
    ) -> None:
        if not video_ids:
            return
        deleting = set(video_ids)
        allowed = deleting | ({secondary_owner_id} if secondary_owner_id is not None else set())
        slots = ",".join("?" for _ in video_ids)
        owners: dict[int, set[int]] = {}
        for row in connection.execute(
            "SELECT s.video_id, s.secondary_video_id FROM video_secondary_views s "
            "JOIN videos v ON v.id = s.secondary_video_id "
            f"WHERE v.is_secondary = 1 AND v.id IN ({slots})", tuple(video_ids),
        ):
            owners.setdefault(row["secondary_video_id"], set()).add(row["video_id"])
        if any(len(linked) > 1 or not linked <= allowed for linked in owners.values()):
            raise ValueError("副视角仍被其他视频使用，已保留视频和历史记录")

    def _move_to_recycle_bin_locked(
        self, kind: str, video_ids: list[int], folder_ids: list[int], trash_root: str | Path,
        slide_root: str | Path | None = None,
        *, redo_operation_id: str | None = None, folder_id: int | None = None,
        secondary_owner_id: int | None = None, selection: dict | None = None,
        before_recycle: Callable[[], None] | None = None,
    ) -> dict[str, object]:
        operation_id = redo_operation_id or uuid.uuid4().hex
        trash_directory = Path(trash_root).expanduser().resolve() / (uuid.uuid4().hex if redo_operation_id else operation_id)
        windows_recycle = None
        pending = None
        moved: list[dict[str, object]] = []
        try:
            with self.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                if folder_id is not None:
                    folder_ids = [row["id"] for row in self._folder_tree(connection, folder_id)]
                    if not folder_ids:
                        raise ValueError("文件夹不存在")
                expected = None
                if redo_operation_id:
                    latest = self._history_head(connection, True)
                    if latest is None or latest["operation_id"] != redo_operation_id:
                        raise ValueError("重做记录已更新，请刷新后重试")
                    redo_row = connection.execute(
                        "SELECT payload_json FROM library_redo_history WHERE operation_id = ?", (redo_operation_id,),
                    ).fetchone()
                    expected = json.loads(redo_row["payload_json"])
                    if folder_ids:
                        expected_ids = set(folder_ids)
                        current_ids = {item["id"] for folder_id in folder_ids
                                       for item in self._folder_tree(connection, folder_id)}
                        current_members = self._tree_video_ids(connection, folder_ids)
                        if current_ids != expected_ids or current_members != expected.get("tree_video_ids", sorted(video_ids)):
                            raise ValueError("文件夹内已有新增内容，无法重做删除；原记录已保留")
                if redo_operation_id is None:
                    selection = {"roots": video_ids, "secondary_owner_id": secondary_owner_id}
                if selection is not None:
                    actual = self._select_delete_videos(
                        connection, selection["roots"], folder_ids, selection["secondary_owner_id"],
                    )
                    if redo_operation_id and set(actual) != set(video_ids):
                        raise ValueError("视频的副视角或文件夹归属已变化，无法重做删除；原记录已保留")
                    video_ids = actual
                if secondary_owner_id is not None and not video_ids:
                    before = self.secondary_binding(connection, secondary_owner_id)
                    if before is not None:
                        connection.execute("DELETE FROM video_secondary_views WHERE video_id = ?", (secondary_owner_id,))
                        self.record_edit(connection, "secondary_binding", {
                            "id": secondary_owner_id, "before": before, "after": None,
                        })
                    return {"removed": True}
                if before_recycle is not None:
                    before_recycle()
                self._check_secondary_owners(
                    connection, video_ids, selection.get("secondary_owner_id") if selection else None,
                )
                snapshot = self._recycle_snapshot(connection, video_ids, folder_ids)
                course_bindings = bindings_for_folders(connection, folder_ids)
                if not snapshot["videos"] and not snapshot["folders"]:
                    raise ValueError("要删除的内容不存在")
                label = (snapshot["folders"][-1]["name"] if snapshot["folders"]
                         else snapshot["videos"][0]["filename"])
                label = "".join("_" if char in '<>:"/\\|?*' or ord(char) < 32 else char
                                for char in label).strip(" .")[:60]
                trash_directory = trash_directory.with_name(
                    f"ClassCue - {label or 'video'} - {trash_directory.name}")
                if expected is not None:
                    if course_bindings != expected.get("course_bindings", []):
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
                    for record in expected["files"]:
                        if not self.recovery.matches_trash_record(record, Path(record["original"])):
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
                            self.recovery.plan_recycle_file(record, source, destination, trash_directory)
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
                                self.recovery.plan_recycle_file(record, source, destination, trash_directory)
                            moved.append(record)

                # Marker-owned screenshots join the same recycle record so undo
                # restores their bytes through the shared file rollback below.
                from classcue.question_evidence.captures import QuestionCaptures
                from classcue.library_edit.legacy_search import LegacySearchFrames
                for role, table, owner in (
                    ("capture", "question_captures", QuestionCaptures(self.store)),
                    ("frame", "bili_frames", LegacySearchFrames(self.store)),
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
                            self.recovery.plan_recycle_file(record, source, destination, trash_directory)
                        moved.append(record)

                planned = [item for item in moved if item.get("moved")]
                self.recovery.check_surviving_file_references(connection, video_ids, planned, slide_root)
                destinations = {item["trash"].casefold() for item in planned}
                if len(destinations) != len(planned) or os.path.lexists(trash_directory):
                    raise ValueError("回收文件路径冲突，未移动任何原件")
                pending = {"attempt_id": uuid.uuid4().hex, "direction": "recycle", "operation_id": operation_id,
                           "directory": str(trash_directory), "files": planned}
                self.recovery.save_attempt(pending)
                for item in planned:
                    self.recovery.move(item, Path(item["original"]), Path(item["trash"]))

                payload = {**snapshot, "files": moved, "course_bindings": course_bindings}
                if selection is not None:
                    payload["selection"] = selection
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
                if planned:
                    pending["shell_started"] = True
                    self.recovery.save_attempt(pending)
                    windows_recycle = recovery.recycle_directory(trash_directory)
                    if windows_recycle is None and not trash_directory.exists():
                        raise OSError("Windows 未返回回收凭据，正在恢复原件")
                    if windows_recycle is not None:
                        pending["windows_recycle"] = windows_recycle
                        self.recovery.save_attempt(pending)
                        payload["windows_recycle"] = windows_recycle
                        connection.execute(
                            "UPDATE recycle_bin SET payload_json = ? WHERE operation_id = ?",
                            (json.dumps(payload, ensure_ascii=False), operation_id),
                        )
                self.recovery.mark_attempt_committed(connection, pending)
                connection.commit()
        except Exception:
            self.recovery.recover_locked()
            raise
        self.recovery.finish_attempt(pending)
        from classcue.question_evidence.captures import QuestionCaptures
        QuestionCaptures(self.store).collect()
        from classcue.library_edit.legacy_search import LegacySearchFrames
        LegacySearchFrames(self.store).collect()
        return {
            "operation_id": operation_id,
            "kind": kind,
            "videos": len(snapshot["videos"]),
            "folders": len(snapshot["folders"]),
        }

    def trash_video(
        self, video_id: int, trash_root: str | Path, slide_root: str | Path | None = None,
    ) -> dict[str, object]:
        return self.trash_videos([video_id], trash_root, slide_root, require_visible=False)

    def trash_videos(
        self, video_ids: list[int], trash_root: str | Path, slide_root: str | Path | None = None,
        *, require_visible: bool = True,
    ) -> dict[str, object]:
        with self.recovery.lock():
            self.recovery.recover_locked()
            roots = list(dict.fromkeys(map(int, video_ids)))
            if require_visible:
                with self.connect() as connection:
                    if not roots or any(connection.execute(
                        "SELECT 1 FROM videos WHERE id = ? AND is_secondary = 0", (video_id,),
                    ).fetchone() is None for video_id in roots):
                        raise ValueError("所选视频已变化，请刷新视频库后重新选择")
            return self._move_to_recycle_bin_locked("video", roots, [], trash_root, slide_root)

    def trash_folder(
        self, folder_id: int, trash_root: str | Path, slide_root: str | Path | None = None,
    ) -> dict[str, object]:
        with self.recovery.lock():
            self.recovery.recover_locked()
            return self._move_to_recycle_bin_locked("folder", [], [], trash_root, slide_root, folder_id=int(folder_id))

    def trash_secondary_view(
        self, video_id: int, trash_root: str | Path, slide_root: str | Path | None = None,
        *, before_recycle: Callable[[], None] | None = None,
    ) -> dict[str, object]:
        with self.recovery.lock():
            self.recovery.recover_locked(before_file_changes=before_recycle)
            result = self._move_to_recycle_bin_locked(
                "video", [], [], trash_root, slide_root, secondary_owner_id=int(video_id), before_recycle=before_recycle,
            )
            return {"removed": True, **result}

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
        with self.recovery.lock():
            self.recovery.recover_locked()
            return self._undo_latest_recycle_locked(slide_root, expected_operation_id=expected_operation_id)

    def _plan_undo(self, payload: dict, slide_root: str | Path | None) -> tuple[Path | None, list[dict], bool, bool]:
        files = [item for item in payload.get("files", []) if item.get("moved")]
        if not files:
            return None, [], False, False
        ticket = payload.get("windows_recycle")
        if ticket:
            directory = Path(ticket["original"])
        else:
            # Local-only legacy payloads use <bundle>/<role>/<filename>.
            directory = Path(files[0]["trash"]).parent.parent
        self.recovery.validate_path(directory)
        shell_pending = bool(ticket and not os.path.lexists(directory))
        if shell_pending and ticket.get("path") and not Path(ticket["path"]).is_dir():
            raise ValueError("Windows 回收站中的文件已被清空或移走，无法撤销删除")
        backfilled = False
        planned = []
        for item in files:
            self.recovery.validate_file_pair(item, directory)
            destination = Path(item["original"])
            if slide_root is not None and item.get("role") == "slide":
                destination = self._slide_restore_destination(item, Path(slide_root), payload) or destination
            record = {**item, "original": str(destination)}
            destination, source = self.recovery.validate_file_pair(record, directory)
            identity_source = source
            if shell_pending and ticket.get("path"):
                identity_source = Path(ticket["path"]) / source.relative_to(directory)
            if not self.recovery.has_identity(item) and identity_source.is_file():
                identity = self.recovery.identity(identity_source)
                item.update(identity)
                record.update(identity)
                backfilled = True
            if os.path.lexists(destination):
                if shell_pending or os.path.lexists(source):
                    raise ValueError(f"原位置已有同名文件：{destination.name}")
                if self.recovery.matches_trash_record(record, destination):
                    record["already_restored"] = True
                elif self.recovery.has_identity(record):
                    raise ValueError(f"回收站文件不存在：{source.name}；原位置同名文件与删除时的字节记录不一致，未覆盖")
                else:
                    raise ValueError(f"回收站文件不存在：{source.name}；原位置已有同名文件且缺少删除时的字节记录，未覆盖")
            elif not self.recovery.has_identity(record) or not (shell_pending or source.is_file()):
                raise ValueError(f"回收站文件不存在：{source.name}")
            elif not shell_pending and not self.recovery.matches_trash_record(record, source):
                raise ValueError("回收文件内容已变化，未恢复学习记录；原件已保留")
            planned.append(record)
        if len({Path(item["original"]) for item in planned}) != len(planned):
            raise ValueError("恢复文件路径冲突，未移动任何原件")
        return directory, planned, shell_pending, backfilled

    def _undo_latest_recycle_locked(
        self, slide_root: str | Path | None, *, expected_operation_id: str | None,
    ) -> dict[str, object]:
        pending = None
        try:
            with self.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    "SELECT * FROM recycle_bin WHERE undone_at IS NULL ORDER BY created_at DESC, rowid DESC LIMIT 1"
                ).fetchone()
                if row is None:
                    raise ValueError("没有可撤销的删除操作")
                if expected_operation_id is not None and row["operation_id"] != expected_operation_id:
                    raise ValueError("撤销记录已更新，请刷新后重试")
                payload = json.loads(row["payload_json"])
                directory, planned, shell_pending, backfilled = self._plan_undo(payload, slide_root)
                if backfilled:
                    # Keep legacy identity evidence even when a later restore fails.
                    connection.execute(
                        "UPDATE recycle_bin SET payload_json = ? WHERE operation_id = ?",
                        (json.dumps(payload, ensure_ascii=False), row["operation_id"]),
                    )
                    connection.commit()
                    connection.execute("BEGIN IMMEDIATE")
                pending = {"attempt_id": uuid.uuid4().hex, "direction": "undo", "operation_id": row["operation_id"],
                           "directory": str(directory) if directory is not None else None,
                           "files": planned, "shell_pending": shell_pending,
                           "slide_root": str(Path(slide_root).expanduser().resolve()) if slide_root is not None else None}
                if shell_pending:
                    pending["windows_recycle"] = payload["windows_recycle"]
                self.recovery.save_attempt(pending)
                if shell_pending:
                    recovery.restore_directory(pending["windows_recycle"])
                    pending["shell_pending"] = False
                    self.recovery.save_attempt(pending)
                for item in planned:
                    if not item.get("already_restored"):
                        self.recovery.move(item, Path(item["trash"]), Path(item["original"]))
                warnings = self._restore_snapshot(connection, row["operation_id"], payload, planned)
                self.recovery.mark_attempt_committed(connection, pending)
                # Keep this explicit: the commit boundary is shared with the file attempt.
                connection.commit()
        except Exception:
            if pending is not None:
                self.recovery.recover_locked()
            raise
        self.recovery.finish_attempt({**pending, "committed": True})
        return {
            "operation_id": row["operation_id"],
            "kind": row["kind"],
            "videos": len(payload.get("videos", [])),
            "folders": len(payload.get("folders", [])),
            **({"warnings": warnings} if warnings else {}),
        }

    def _restore_snapshot(
        self, connection: sqlite3.Connection, operation_id: str, payload: dict, restored_files: list[dict],
    ) -> list[str]:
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
        bindings_skipped = restore_bindings(connection, payload.get("course_bindings", []))
        warnings = ["部分原课程绑定未恢复，已保留现有绑定"] if bindings_skipped else []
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
            (operation_id,),
        )
        connection.execute(
            "UPDATE library_undo_history SET undone_at = CURRENT_TIMESTAMP WHERE operation_id = ?",
            (operation_id,),
        )
        connection.execute(
            "INSERT OR REPLACE INTO library_redo_history(operation_id, payload_json) VALUES (?, ?)",
            (operation_id, json.dumps({
                "snapshot": self._recycle_snapshot(
                    connection, [item["id"] for item in payload.get("videos", [])],
                    [item["id"] for item in payload.get("folders", [])]),
                "course_bindings": bindings_for_folders(
                    connection, [item["id"] for item in payload.get("folders", [])]),
                "tree_video_ids": self._tree_video_ids(connection, [item["id"] for item in folders]),
                "files": restored_files,
            }, ensure_ascii=False)),
        )
        return warnings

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

    @staticmethod
    def clear_redo(connection: sqlite3.Connection) -> None:
        connection.execute("DELETE FROM library_redo_history")

    def record_edit(self, connection: sqlite3.Connection, kind: str, payload: dict) -> None:
        self.clear_redo(connection)
        connection.execute(
            "INSERT INTO library_undo_history(operation_id, kind, payload_json) VALUES (?, ?, ?)",
            (uuid.uuid4().hex, kind, json.dumps(payload, ensure_ascii=False)),
        )

    def record_library_layout(
        self, connection: sqlite3.Connection, kind: str, before: list[dict[str, object]],
        visible_order: list[dict[str, object]],
    ) -> None:
        after = self.library_positions(connection, [(item["type"], item["id"]) for item in before])
        if before == after and (not before or visible_order == self.library_directory_order(connection, before[0]["parent_id"])):
            return
        self.record_edit(connection, kind, {
            "before": before, "after": after, "visible_order": visible_order,
            "after_order": self.library_directory_order(connection, after[0]["parent_id"]),
        })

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
            row = self._history_head(connection, redo)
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

    def _history_head(self, connection: sqlite3.Connection, redo: bool) -> sqlite3.Row | None:
        query = (
            "SELECT h.* FROM library_undo_history h JOIN library_redo_history r USING(operation_id) "
            "WHERE h.sequence > ? ORDER BY r.sequence DESC LIMIT 1" if redo else
            "SELECT * FROM library_undo_history WHERE undone_at IS NULL AND sequence > ? "
            "ORDER BY sequence DESC LIMIT 1"
        )
        return connection.execute(query, (self._session_floor,)).fetchone()

    @staticmethod
    def _advance_edit(connection: sqlite3.Connection, operation_id: str, redo: bool) -> None:
        connection.execute(
            ("UPDATE library_undo_history SET undone_at = NULL WHERE operation_id = ?" if redo else
             "UPDATE library_undo_history SET undone_at = CURRENT_TIMESTAMP WHERE operation_id = ?"),
            (operation_id,),
        )
        if redo:
            connection.execute("DELETE FROM library_redo_history WHERE operation_id = ?", (operation_id,))
        else:
            connection.execute(
                "INSERT OR REPLACE INTO library_redo_history(operation_id) VALUES (?)", (operation_id,),
            )

    def _apply_folder_edit(self, connection: sqlite3.Connection, kind: str, payload: dict, redo: bool) -> None:
        folder_id = payload["id"]
        current = connection.execute("SELECT * FROM video_folders WHERE id = ?", (folder_id,)).fetchone()
        if kind == "rename_folder":
            expected, target = (payload["before"], payload["after"]) if redo else (payload["after"], payload["before"])
            if current is None or current["name"] != expected:
                raise ValueError("文件夹名称已变化，无法执行此操作")
            connection.execute("UPDATE video_folders SET name = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                               (target, folder_id))
        elif redo:
            parent = payload["parent_id"]
            if current is not None or (parent is not None and not connection.execute(
                "SELECT 1 FROM video_folders WHERE id = ?", (parent,),
            ).fetchone()):
                raise ValueError("文件夹或上级目录已变化，无法重做新建")
            self._insert_rows(connection, "video_folders", [payload])
        else:
            if current is None or any(current[key] != payload[key] for key in ("name", "parent_id")):
                raise ValueError("文件夹已变化，无法撤销新建")
            if connection.execute(
                "SELECT 1 FROM video_folders WHERE parent_id = ? "
                "UNION ALL SELECT 1 FROM videos WHERE library_folder_id = ? "
                "UNION ALL SELECT 1 FROM study_courses WHERE folder_id = ? LIMIT 1", (folder_id,) * 3,
            ).fetchone():
                raise ValueError("文件夹已有内容或绑定课程，无法撤销新建")
            if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'material_collection_folders'"
            ).fetchone() and connection.execute(
                "SELECT 1 FROM material_collection_folders WHERE folder_id = ? LIMIT 1", (folder_id,)
            ).fetchone():
                raise ValueError("文件夹已关联复习资料，无法撤销新建")
            connection.execute("DELETE FROM video_folders WHERE id = ?", (folder_id,))

    @staticmethod
    def secondary_binding(connection: sqlite3.Connection, video_id: int) -> dict | None:
        row = connection.execute(
            "SELECT secondary_video_id, offset_ms, use_primary_audio FROM video_secondary_views WHERE video_id = ?",
            (video_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    @staticmethod
    def course_binding(connection: sqlite3.Connection, course_id: str) -> dict | None:
        row = connection.execute("SELECT folder_id, name FROM study_courses WHERE id = ?", (course_id,)).fetchone()
        return dict(row) if row is not None else None

    def _apply_binding_edit(self, connection: sqlite3.Connection, kind: str, payload: dict, redo: bool) -> None:
        identity = payload["id"]
        expected, target = (payload["before"], payload["after"]) if redo else (payload["after"], payload["before"])
        if kind == "course_binding":
            current = self.course_binding(connection, identity)
            if current is None or current["folder_id"] != expected["folder_id"]:
                raise ValueError("课程绑定已变化，已保留当前绑定")
            folder_id = target["folder_id"]
            if folder_id is None:
                connection.execute("UPDATE study_courses SET folder_id = NULL, name = ? WHERE id = ?",
                                   (target["name"], identity))
            else:
                from classcue.course_identity import bind
                try:
                    bind(connection, identity, folder_id)
                except KeyError as error:
                    raise ValueError("原课程文件夹不存在，已保留当前绑定") from error
            return
        current = self.secondary_binding(connection, identity)
        if not connection.execute("SELECT 1 FROM videos WHERE id = ?", (identity,)).fetchone():
            raise ValueError("主视频已不存在，无法恢复副视角关联")
        if current != expected:
            if current is not None and expected is not None and current["secondary_video_id"] == expected["secondary_video_id"]:
                raise ValueError("副视角的偏移或音频设置后来有变化，已保留当前设置，无法还原这条关联")
            raise ValueError("副视角关联后来有变化，已保留当前关联")
        if target is None:
            connection.execute("DELETE FROM video_secondary_views WHERE video_id = ?", (identity,))
            return
        video = connection.execute("SELECT video_path FROM videos WHERE id = ?", (target["secondary_video_id"],)).fetchone()
        if video is None or not Path(video["video_path"]).is_file():
            raise ValueError("副视角文件不可用，已保留当前关联")
        connection.execute(
            "INSERT INTO video_secondary_views(video_id, secondary_video_id, offset_ms, use_primary_audio) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(video_id) DO UPDATE SET secondary_video_id = excluded.secondary_video_id, "
            "offset_ms = excluded.offset_ms, use_primary_audio = excluded.use_primary_audio",
            (identity, target["secondary_video_id"], target["offset_ms"], target["use_primary_audio"]),
        )

    def undo_latest_library_edit(
        self, trash_root: str | Path, slide_root: str | Path | None = None,
        *, redo: bool = False, before_file_changes: Callable[[], None] | None = None,
        library_root: str | Path | None = None,
        expected_operation_id: str | None = None,
    ) -> dict[str, object]:
        with self.recovery.lock():
            self.recovery.recover_locked(before_file_changes=before_file_changes)
            with self.connect() as connection:
                row = self._history_head(connection, redo)
            if expected_operation_id is not None and (row is None or row["operation_id"] != expected_operation_id):
                raise ValueError("这一步已不是最新操作，请查看当前撤销与重做记录")
            if row is not None and row["kind"] == "rename_video":
                return self._replay_video_rename(row, redo, library_root, before_file_changes)
            return self._undo_latest_library_edit_locked(
                trash_root, slide_root, redo=redo, before_file_changes=before_file_changes,
                expected_operation_id=expected_operation_id,
            )

    def _replay_video_rename(self, row, redo, library_root, before_file_changes):
        from classcue.video_import.managed_library import rename_managed_video

        if before_file_changes is not None:
            before_file_changes()
        payload = json.loads(row["payload_json"])
        expected, target = (payload["before"], payload["after"]) if redo else (payload["after"], payload["before"])

        def advance(connection):
            head = self._history_head(connection, redo)
            if head is None or head["operation_id"] != row["operation_id"]:
                raise ValueError("历史记录已变化，请刷新后重试")
            self._advance_edit(connection, row["operation_id"], redo)

        if library_root is None:
            raise ValueError("视频库路径不可用，无法恢复文件名")
        try:
            renamed = rename_managed_video(
                self.store, payload["id"], target["filename"], Path(library_root),
                expected=expected, display_name=target["display_name"], finish_edit=advance,
            )
        except OSError as error:
            if getattr(error, "winerror", None) in {32, 33}:
                raise ValueError("视频文件正在使用，请停止播放或关闭占用它的程序后重试") from error
            raise
        if renamed is None:
            raise ValueError("视频位置已变化，无法恢复文件名")
        return {"operation_id": row["operation_id"], "kind": "rename_video"}

    def _undo_latest_library_edit_locked(
        self, trash_root: str | Path, slide_root: str | Path | None, *, redo: bool,
        before_file_changes: Callable[[], None] | None, expected_operation_id: str | None = None,
    ) -> dict[str, object]:
        verb = "重做" if redo else "撤销"
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._history_head(connection, redo)
            if expected_operation_id is not None and (row is None or row["operation_id"] != expected_operation_id):
                raise ValueError("这一步已不是最新操作，请查看当前撤销与重做记录")
            if row is None:
                raise ValueError("没有可重做的视频库操作" if redo else "没有可撤销的视频库操作")
            if row["kind"] in {"create_folder", "rename_folder"}:
                payload = json.loads(row["payload_json"])
                self._apply_folder_edit(connection, row["kind"], payload, redo)
                self._advance_edit(connection, row["operation_id"], redo)
                return {"operation_id": row["operation_id"], "kind": row["kind"],
                        "folder_id": payload["id"], "parent_id": payload.get("parent_id")}
            if row["kind"] in {"secondary_binding", "course_binding"}:
                self._apply_binding_edit(connection, row["kind"], json.loads(row["payload_json"]), redo)
                self._advance_edit(connection, row["operation_id"], redo)
                return {"operation_id": row["operation_id"], "kind": row["kind"]}
            if row["kind"] == "rename_video":
                raise ValueError("历史记录已变化，请刷新后重试")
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
                self._advance_edit(connection, row["operation_id"], redo)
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
                selection = payload.get("selection", {})
                root_ids = selection.get("roots", [])
                root = next((item for item in payload["videos"] if item["id"] in root_ids), payload["videos"][0])
                parent_id = root["library_folder_id"]
                secondary_owner_id = selection.get("secondary_owner_id")
                if secondary_owner_id is not None:
                    owner = connection.execute("SELECT library_folder_id FROM videos WHERE id = ?",
                                               (secondary_owner_id,)).fetchone()
                    if owner is not None:
                        parent_id = owner["library_folder_id"]
        # Layout changes above are database-only. These edits may move files.
        if before_file_changes is not None:
            before_file_changes()
        if redo:
            result = self._move_to_recycle_bin_locked(
                row["kind"], [item["id"] for item in payload.get("videos", [])],
                [item["id"] for item in folders], trash_root, slide_root, redo_operation_id=row["operation_id"],
                selection=payload.get("selection"),
            )
        else:
            result = self._undo_latest_recycle_locked(slide_root, expected_operation_id=row["operation_id"])
        with self.connect() as connection:
            return {**result, "parent_id": parent_id,
                    "ordered_items": self.library_directory_order(connection, parent_id)}
