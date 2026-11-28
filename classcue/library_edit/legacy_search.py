"""Preserve retired candidate search records during library delete and undo.
保留退役的候选检索数据，使视频删除与撤销继续正确处理历史记录。
"""

from __future__ import annotations

import re
from pathlib import Path

from classcue.storage.directories import library_scope
from classcue.paths import PROJECT_ROOT


def initialize_legacy_search_history(connection) -> None:
    statements = (
        """CREATE TABLE IF NOT EXISTS bili_marker_context (
            marker_id INTEGER PRIMARY KEY REFERENCES video_markers(id) ON DELETE CASCADE,
            payload_json TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS bili_study_runs (
            id TEXT PRIMARY KEY,
            video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            marker_id INTEGER REFERENCES video_markers(id) ON DELETE SET NULL,
            input_hash TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "CREATE INDEX IF NOT EXISTS bili_runs_by_marker ON bili_study_runs(marker_id, created_at)",
        """CREATE TABLE IF NOT EXISTS bili_run_trace (
            run_id TEXT NOT NULL REFERENCES bili_study_runs(id) ON DELETE CASCADE,
            seq INTEGER NOT NULL, payload_json TEXT NOT NULL,
            PRIMARY KEY(run_id, seq)
        )""",
        """CREATE TABLE IF NOT EXISTS bili_read_cache (
            key TEXT PRIMARY KEY, payload_json TEXT NOT NULL, saved_at REAL NOT NULL,
            video_id INTEGER REFERENCES videos(id) ON DELETE CASCADE
        )""",
        """CREATE TABLE IF NOT EXISTS bili_controls (
            key TEXT PRIMARY KEY, payload_json TEXT NOT NULL
        )""",
        """CREATE TABLE IF NOT EXISTS bili_frames (
            id TEXT PRIMARY KEY,
            marker_id INTEGER NOT NULL REFERENCES video_markers(id) ON DELETE CASCADE,
            video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
            run_id TEXT NOT NULL REFERENCES bili_study_runs(id) ON DELETE CASCADE,
            unit_id TEXT NOT NULL, bvid TEXT NOT NULL, cid INTEGER NOT NULL, page INTEGER NOT NULL,
            requested_ms INTEGER NOT NULL, captured_ms INTEGER NOT NULL, time_source TEXT NOT NULL,
            image_hash TEXT NOT NULL, mime_type TEXT NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
            UNIQUE(run_id, unit_id, requested_ms)
        )""",
        "CREATE TABLE IF NOT EXISTS bili_frame_garbage (id TEXT PRIMARY KEY)",
        """CREATE TRIGGER IF NOT EXISTS queue_bili_frame_cleanup AFTER DELETE ON bili_frames
            BEGIN INSERT OR IGNORE INTO bili_frame_garbage(id) VALUES (OLD.id); END""",
    )
    for statement in statements:
        connection.execute(statement)



class LegacySearchFrames:
    def __init__(self, store):
        self.store = store
        self.base = Path(library_scope(PROJECT_ROOT, store.path))
        self.root = self.base / "bilibili-frames"

    def path(self, frame_id):
        if not re.fullmatch(r"[0-9a-f]{32}", frame_id):
            raise ValueError("候选截图编号无效")
        if not self.root.resolve().is_relative_to(self.base.resolve()):
            raise ValueError("候选截图目录无效")
        path = (self.root / (frame_id + ".image")).resolve()
        if not path.is_relative_to(self.root.resolve()):
            raise ValueError("候选截图路径无效")
        return path

    def collect(self):
        with self.store.connect() as connection:
            for row in connection.execute("SELECT id FROM bili_frame_garbage").fetchall():
                try:
                    self.path(row["id"]).unlink(missing_ok=True)
                except (OSError, ValueError):
                    continue
                connection.execute("DELETE FROM bili_frame_garbage WHERE id=?", (row["id"],))
