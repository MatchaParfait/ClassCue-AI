"""SQLite persistence isolated from the original audio-only demo."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import os
import shutil
import uuid
from pathlib import Path

from filelock import FileLock

from classcue.core import TranscriptSegment, TriggerMatch, format_time
from classcue.sqlite_connection import ClosingConnection
from classcue.library_search.literal import initialize_subtitle_search, search_subtitles
from classcue.bilibili_store import initialize_bilibili
from classcue.windows_recycle import (
    recycle_directory, recycle_receipt_path, restore_directory, write_recycle_record,
)


def source_directory_key(path: str | Path) -> str:
    return os.path.normcase(str(Path(path).expanduser().resolve()))


class VideoStore:
    def __init__(self, path: str | Path = "data/video_demo.db") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30, factory=ClosingConnection)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _init_schema(self) -> None:
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS videos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content_hash TEXT NOT NULL UNIQUE,
                    filename TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    video_path TEXT NOT NULL,
                    source_folder TEXT NOT NULL DEFAULT '',
                    audio_path TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    source_size INTEGER NOT NULL DEFAULT 0,
                    source_mtime_ns INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'uploaded',
                    library_folder_id INTEGER REFERENCES video_folders(id) ON DELETE SET NULL,
                    library_order INTEGER NOT NULL DEFAULT 0,
                    is_secondary INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS video_folders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    parent_id INTEGER REFERENCES video_folders(id) ON DELETE SET NULL,
                    library_order INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS video_transcript_segments (
                    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    segment_id INTEGER NOT NULL,
                    start_ms INTEGER NOT NULL,
                    end_ms INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    words_json TEXT,
                    UNIQUE(video_id, segment_id)
                );
                CREATE TABLE IF NOT EXISTS video_markers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    start_ms INTEGER NOT NULL,
                    end_ms INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    note TEXT NOT NULL,
                    source_quote TEXT NOT NULL,
                    trigger_phrase TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 1.0,
                    analysis_mode TEXT NOT NULL DEFAULT 'high_recall',
                    review_status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(video_id, start_ms, end_ms, trigger_phrase, analysis_mode)
                );
                CREATE TABLE IF NOT EXISTS video_slides (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    start_ms INTEGER NOT NULL,
                    end_ms INTEGER NOT NULL,
                    representative_ms INTEGER NOT NULL,
                    image_path TEXT NOT NULL,
                    image_hash TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL,
                    retention_class TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 1.0,
                    is_llm_preferred INTEGER NOT NULL DEFAULT 1,
                    information_score REAL NOT NULL DEFAULT 0,
                    roi_json TEXT NOT NULL DEFAULT '{}',
                    extraction_version TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    CHECK(start_ms < end_ms),
                    CHECK(representative_ms >= start_ms AND representative_ms < end_ms)
                );
                CREATE INDEX IF NOT EXISTS video_slides_by_time
                    ON video_slides(video_id, start_ms, end_ms);
                CREATE TABLE IF NOT EXISTS video_keyword_hits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    segment_id INTEGER NOT NULL,
                    start_ms INTEGER NOT NULL,
                    end_ms INTEGER NOT NULL,
                    phrase TEXT NOT NULL,
                    strength TEXT NOT NULL,
                    category TEXT NOT NULL,
                    source_quote TEXT NOT NULL,
                    UNIQUE(video_id, segment_id, phrase)
                );
                CREATE TABLE IF NOT EXISTS video_analysis_runs (
                    video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    analysis_mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    candidate_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY(video_id, analysis_mode)
                );
                CREATE TABLE IF NOT EXISTS video_share_imports (
                    video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    package_hash TEXT NOT NULL,
                    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY(video_id, package_hash)
                );
                CREATE TABLE IF NOT EXISTS video_secondary_views (
                    video_id INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
                    secondary_video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    offset_ms INTEGER NOT NULL DEFAULT 0,
                    CHECK(video_id != secondary_video_id)
                );
                CREATE INDEX IF NOT EXISTS secondary_views_by_video
                    ON video_secondary_views(secondary_video_id);
                CREATE TABLE IF NOT EXISTS recall_schemes (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1,
                    archived INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS recall_selection (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    modes_json TEXT NOT NULL,
                    revision INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS video_experiments (
                    id TEXT PRIMARY KEY,
                    video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    analysis_mode TEXT NOT NULL,
                    options_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'queued',
                    candidate_count INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS llm_transcript_snapshots (
                    hash TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS llm_experiment_calls (
                    id TEXT PRIMARY KEY,
                    experiment_id TEXT NOT NULL REFERENCES video_experiments(id) ON DELETE CASCADE,
                    chunk_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    parent_call_id TEXT,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS llm_calls_by_experiment
                    ON llm_experiment_calls(experiment_id);
                CREATE TABLE IF NOT EXISTS llm_experiment_steps (
                    experiment_id TEXT NOT NULL REFERENCES video_experiments(id) ON DELETE CASCADE,
                    step_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY(experiment_id, step_id)
                );
                CREATE TABLE IF NOT EXISTS llm_experiment_results (
                    experiment_id TEXT PRIMARY KEY REFERENCES video_experiments(id) ON DELETE CASCADE,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS video_ai_chunks (
                    video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    analysis_mode TEXT NOT NULL,
                    chunk_key TEXT NOT NULL,
                    selection_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY(video_id, analysis_mode, chunk_key)
                );
                CREATE TABLE IF NOT EXISTS video_processing_metrics (
                    video_id INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
                    transcription_seconds REAL NOT NULL DEFAULT 0,
                    ai_seconds REAL NOT NULL DEFAULT 0,
                    ai_chunks INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS processing_jobs (
                    id TEXT PRIMARY KEY,
                    video_id INTEGER REFERENCES videos(id) ON DELETE SET NULL,
                    job_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL DEFAULT '',
                    progress REAL NOT NULL DEFAULT 0,
                    message TEXT NOT NULL DEFAULT '',
                    error_message TEXT NOT NULL DEFAULT '',
                    started_at TEXT,
                    finished_at TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS recycle_bin (
                    operation_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    undone_at TEXT
                );
                CREATE TABLE IF NOT EXISTS library_undo_history (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    operation_id TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    undone_at TEXT
                );
                CREATE TABLE IF NOT EXISTS library_redo_history (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    operation_id TEXT NOT NULL UNIQUE,
                    payload_json TEXT NOT NULL DEFAULT '{}'
                );
                """
            )
            # Keep existing-schema upgrades in one transaction after table bootstrap.
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT OR IGNORE INTO library_undo_history(operation_id, kind, undone_at) "
                "SELECT operation_id, kind, undone_at FROM recycle_bin ORDER BY created_at, rowid"
            )
            self._migrate_video_metadata(connection)
            slide_columns = {row["name"] for row in connection.execute("PRAGMA table_info(video_slides)")}
            secondary_columns = {row["name"] for row in connection.execute("PRAGMA table_info(video_secondary_views)")}
            if "use_primary_audio" not in secondary_columns:
                connection.execute("ALTER TABLE video_secondary_views ADD COLUMN use_primary_audio INTEGER NOT NULL DEFAULT 0")
            for column, definition in (
                ("visible_from_ms", "INTEGER"),
                ("visible_until_ms", "INTEGER"),
                ("page_start_ms", "INTEGER"),
                ("page_end_ms", "INTEGER"),
                ("ignore_regions_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("cache_identity", "TEXT NOT NULL DEFAULT ''"),
                ("is_llm_preferred", "INTEGER NOT NULL DEFAULT 1"),
                ("information_score", "REAL NOT NULL DEFAULT 0"),
            ):
                if column not in slide_columns:
                    connection.execute(f"ALTER TABLE video_slides ADD COLUMN {column} {definition}")
            connection.execute(
                "UPDATE video_slides SET visible_from_ms = COALESCE(visible_from_ms, representative_ms), "
                "visible_until_ms = COALESCE(visible_until_ms, representative_ms + 1), "
                "page_start_ms = COALESCE(page_start_ms, start_ms), "
                "page_end_ms = COALESCE(page_end_ms, end_ms) "
                "WHERE visible_from_ms IS NULL OR visible_until_ms IS NULL "
                "OR page_start_ms IS NULL OR page_end_ms IS NULL"
            )
            job_columns = {row["name"] for row in connection.execute("PRAGMA table_info(processing_jobs)")}
            if "request_json" not in job_columns:
                connection.execute("ALTER TABLE processing_jobs ADD COLUMN request_json TEXT NOT NULL DEFAULT ''")
            if "resource_json" not in job_columns:
                connection.execute("ALTER TABLE processing_jobs ADD COLUMN resource_json TEXT")
            if "preparation_json" not in job_columns:
                connection.execute("ALTER TABLE processing_jobs ADD COLUMN preparation_json TEXT")
            if "cleanup_json" not in job_columns:
                connection.execute("ALTER TABLE processing_jobs ADD COLUMN cleanup_json TEXT")
            self._migrate_library_metadata(connection)
            folder_columns = {row["name"] for row in connection.execute("PRAGMA table_info(video_folders)")}
            if "import_source" not in folder_columns:
                connection.execute("ALTER TABLE video_folders ADD COLUMN import_source TEXT")
                sources: dict[int, set[str]] = {}
                owners: dict[str, set[int]] = {}
                for row in connection.execute(
                    "SELECT id, library_folder_id, source_folder FROM videos WHERE library_folder_id IS NOT NULL"
                ):
                    raw = row["source_folder"]
                    folder_id = int(row["library_folder_id"])
                    if not raw or not Path(raw).is_absolute():
                        sources.setdefault(folder_id, set()).add(f"unknown:{row['id']}")
                        continue
                    try:
                        key = source_directory_key(raw)
                    except OSError:
                        sources.setdefault(folder_id, set()).add(f"unknown:{row['id']}")
                        continue
                    sources.setdefault(folder_id, set()).add(key)
                    owners.setdefault(key, set()).add(folder_id)
                for folder_id, keys in sources.items():
                    if len(keys) == 1 and len(owners.get(next(iter(keys)), set())) == 1:
                        connection.execute(
                            "UPDATE video_folders SET import_source = ? WHERE id = ?",
                            (next(iter(keys)), folder_id),
                        )
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS folders_by_import_source ON video_folders(import_source)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS videos_by_library_folder ON videos(library_folder_id)"
            )
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(videos)")}
            if "transcription_model" not in columns:
                connection.execute("ALTER TABLE videos ADD COLUMN transcription_model TEXT NOT NULL DEFAULT ''")
            self._migrate_marker_modes(connection)
            self._migrate_marker_review_status(connection)
            self._migrate_marker_jump_time(connection)
            self._migrate_marker_importance(connection)
            self._migrate_question_emphasis(connection)
            run_columns = {row["name"] for row in connection.execute("PRAGMA table_info(video_analysis_runs)")}
            for column in ("analysis_signature", "experiment_id"):
                if column not in run_columns:
                    connection.execute(f"ALTER TABLE video_analysis_runs ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            if "scheme_revision" not in run_columns:
                connection.execute("ALTER TABLE video_analysis_runs ADD COLUMN scheme_revision INTEGER NOT NULL DEFAULT 0")
            connection.execute(
                """
                INSERT OR IGNORE INTO video_analysis_runs(video_id, analysis_mode, status, candidate_count)
                SELECT video_id, 'high_recall', 'completed', COUNT(*) FROM video_markers
                WHERE analysis_mode = 'high_recall' GROUP BY video_id
                """
            )
            initialize_subtitle_search(connection)
            from classcue.library_search.phonetics import initialize_phonetic_search
            initialize_phonetic_search(connection)
            from classcue.library_search.semantic_index import initialize_semantic_index
            initialize_semantic_index(connection)
            initialize_bilibili(connection)
            from classcue.study_bookmarks import initialize_study_bookmarks
            initialize_study_bookmarks(connection)
            from classcue.question_store import initialize_questions
            initialize_questions(connection)
            from classcue.material_store import initialize_materials
            initialize_materials(connection)
            from classcue.study_materials import initialize_study_materials
            initialize_study_materials(connection)
            from classcue.study_sync import initialize as initialize_study_sync
            initialize_study_sync(connection)
            self._restore_completed_analysis_status(connection)

    @staticmethod
    def _restore_completed_analysis_status(connection: sqlite3.Connection) -> int:
        """Repair old saved-analysis successes without concealing later failures."""
        return connection.execute(
            """
            UPDATE videos SET status = 'review_ready'
            WHERE status IN ('failed', 'transcribed')
                AND EXISTS (
                    SELECT 1 FROM video_transcript_segments s WHERE s.video_id = videos.id
                )
                AND EXISTS (
                    SELECT 1 FROM video_analysis_runs r
                    WHERE r.video_id = videos.id AND r.status = 'completed'
                )
                AND NOT EXISTS (
                    SELECT 1 FROM video_analysis_runs r
                    WHERE r.video_id = videos.id AND r.status = 'processing'
                )
                AND NOT EXISTS (
                    SELECT 1 FROM processing_jobs
                    WHERE status IN ('queued', 'running', 'resource_paused')
                )
                AND EXISTS (
                    SELECT 1 FROM processing_jobs j
                    WHERE j.video_id = videos.id AND j.job_type = 'video_analysis'
                        AND j.status = 'completed' AND j.finished_at IS NOT NULL
                        AND NOT EXISTS (
                            SELECT 1 FROM video_analysis_runs r
                            WHERE r.video_id = videos.id AND r.status = 'failed'
                                AND julianday(r.updated_at) > julianday(j.finished_at)
                        )
                        AND j.rowid = (
                            SELECT MAX(latest.rowid) FROM processing_jobs latest
                            WHERE latest.video_id = videos.id
                        )
                )
            """
        ).rowcount

    @staticmethod
    def _migrate_library_metadata(connection: sqlite3.Connection) -> None:
        """Add user-facing folders and ordering without invalidating old DBs."""
        # ``videos`` may predate the folder feature.  SQLite allows adding
        # nullable foreign keys here; the FK itself is enforced for new writes.
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(videos)")}
        if "library_folder_id" not in columns:
            connection.execute(
                "ALTER TABLE videos ADD COLUMN library_folder_id INTEGER REFERENCES video_folders(id) ON DELETE SET NULL"
            )
        if "library_order" not in columns:
            connection.execute(
                "ALTER TABLE videos ADD COLUMN library_order INTEGER NOT NULL DEFAULT 0"
            )
            # Initialize only a newly added column; zero is a valid saved position.
            connection.execute(
                """
                UPDATE videos
                SET library_order = id
                WHERE library_order = 0
                """
            )
        if "is_secondary" not in columns:
            connection.execute("ALTER TABLE videos ADD COLUMN is_secondary INTEGER NOT NULL DEFAULT 0")
            # Old secondary uploads used ordinary rows. Preserve sources with independent study data.
            connection.execute("""
                UPDATE videos SET is_secondary = 1
                WHERE id IN (SELECT secondary_video_id FROM video_secondary_views)
                    AND id NOT IN (SELECT video_id FROM video_secondary_views)
                    AND status = 'uploaded'
                    AND NOT EXISTS (SELECT 1 FROM video_transcript_segments s WHERE s.video_id = videos.id)
                    AND NOT EXISTS (SELECT 1 FROM video_markers m WHERE m.video_id = videos.id)
            """)

    @staticmethod
    def _migrate_video_metadata(connection: sqlite3.Connection) -> None:
        """Add human-facing metadata without invalidating existing databases."""
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(videos)")}
        if "display_name" not in columns:
            connection.execute("ALTER TABLE videos ADD COLUMN display_name TEXT NOT NULL DEFAULT ''")
        if "source_folder" not in columns:
            connection.execute("ALTER TABLE videos ADD COLUMN source_folder TEXT NOT NULL DEFAULT ''")
        if "source_size" not in columns:
            connection.execute("ALTER TABLE videos ADD COLUMN source_size INTEGER NOT NULL DEFAULT 0")
        if "source_mtime_ns" not in columns:
            connection.execute("ALTER TABLE videos ADD COLUMN source_mtime_ns INTEGER NOT NULL DEFAULT 0")
        rows = connection.execute(
            "SELECT id, filename, display_name, video_path, source_folder, source_size, source_mtime_ns FROM videos"
        ).fetchall()
        for row in rows:
            display_name = (row["display_name"] or Path(row["filename"]).stem or Path(row["video_path"]).stem).strip()
            source_folder = (row["source_folder"] or str(Path(row["video_path"]).expanduser().resolve().parent)).strip()
            source_size = int(row["source_size"] or 0)
            source_mtime_ns = int(row["source_mtime_ns"] or 0)
            try:
                stat = Path(row["video_path"]).stat()
                if not source_size:
                    source_size = int(stat.st_size)
                if not source_mtime_ns:
                    source_mtime_ns = int(stat.st_mtime_ns)
            except OSError:
                pass
            connection.execute(
                "UPDATE videos SET display_name = ?, source_folder = ?, source_size = ?, source_mtime_ns = ? WHERE id = ?",
                (display_name, source_folder, source_size, source_mtime_ns, int(row["id"])),
            )

    @staticmethod
    def _migrate_marker_modes(connection: sqlite3.Connection) -> None:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(video_markers)")}
        legacy_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'video_markers_legacy'"
        ).fetchone() is not None
        if "analysis_mode" in columns and not legacy_exists:
            return
        connection.execute("SAVEPOINT marker_modes")
        try:
            if "analysis_mode" not in columns:
                if legacy_exists:
                    raise sqlite3.DatabaseError("Conflicting legacy marker tables; both tables have been preserved.")
                connection.execute("ALTER TABLE video_markers RENAME TO video_markers_legacy")
                connection.execute(
                    """
                    CREATE TABLE video_markers (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                        start_ms INTEGER NOT NULL,
                        end_ms INTEGER NOT NULL,
                        title TEXT NOT NULL,
                        note TEXT NOT NULL,
                        source_quote TEXT NOT NULL,
                        trigger_phrase TEXT NOT NULL,
                        confidence REAL NOT NULL DEFAULT 1.0,
                        analysis_mode TEXT NOT NULL DEFAULT 'high_recall',
                        review_status TEXT NOT NULL DEFAULT 'active',
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(video_id, start_ms, end_ms, trigger_phrase, analysis_mode)
                    )
                    """
                )
            VideoStore._migrate_marker_review_status(connection)
            VideoStore._migrate_marker_jump_time(connection)
            VideoStore._migrate_marker_importance(connection)
            VideoStore._migrate_question_emphasis(connection)
            legacy_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(video_markers_legacy)")
            }
            fields = (
                "id", "video_id", "start_ms", "end_ms", "title", "note",
                "source_quote", "trigger_phrase", "confidence",
                "analysis_mode", "review_status", "created_at", "user_start_ms", "user_start_updated_at", "importance",
                "question_emphasis_override",
            )
            source = {field: f"legacy.{field}" for field in fields}
            for field, default in (("analysis_mode", "'high_recall'"), ("review_status", "'active'"), ("importance", "'standard'")):
                if field not in legacy_columns:
                    source[field] = default
            for field in ("user_start_ms", "user_start_updated_at", "question_emphasis_override"):
                if field not in legacy_columns:
                    source[field] = "NULL"
            # Skip only identical copied rows. Any conflicting ID or key aborts
            # recovery, leaving both the legacy data and current edits intact.
            identical = " AND ".join(f"current.{field} IS {source[field]}" for field in fields)
            connection.execute(
                f"INSERT INTO video_markers ({', '.join(fields)}) "
                f"SELECT {', '.join(source[field] for field in fields)} "
                "FROM video_markers_legacy legacy "
                f"WHERE NOT EXISTS (SELECT 1 FROM video_markers current WHERE {identical})"
            )
            sequence = connection.execute(
                "SELECT seq FROM sqlite_sequence WHERE name = 'video_markers_legacy'"
            ).fetchone()
            if sequence is not None:
                updated = connection.execute(
                    "UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = 'video_markers'",
                    (sequence["seq"],),
                )
                if updated.rowcount == 0:
                    connection.execute(
                        "INSERT INTO sqlite_sequence(name, seq) VALUES ('video_markers', ?)",
                        (sequence["seq"],),
                    )
            connection.execute("DROP TABLE video_markers_legacy")
            connection.execute("RELEASE SAVEPOINT marker_modes")
        except BaseException:
            connection.execute("ROLLBACK TO SAVEPOINT marker_modes")
            connection.execute("RELEASE SAVEPOINT marker_modes")
            raise

    @staticmethod
    def _migrate_marker_review_status(connection: sqlite3.Connection) -> None:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(video_markers)")}
        if "review_status" not in columns:
            connection.execute(
                "ALTER TABLE video_markers ADD COLUMN review_status TEXT NOT NULL DEFAULT 'active'"
            )

    @staticmethod
    def _migrate_marker_jump_time(connection: sqlite3.Connection) -> None:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(video_markers)")}
        if "user_start_ms" not in columns:
            connection.execute(
                "ALTER TABLE video_markers ADD COLUMN user_start_ms INTEGER CHECK(user_start_ms >= 0)"
            )
        if "user_start_updated_at" not in columns:
            connection.execute("ALTER TABLE video_markers ADD COLUMN user_start_updated_at TEXT")

    @staticmethod
    def _migrate_marker_importance(connection: sqlite3.Connection) -> None:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(video_markers)")}
        if "importance" not in columns:
            connection.execute(
                "ALTER TABLE video_markers ADD COLUMN importance TEXT NOT NULL DEFAULT 'standard' "
                "CHECK(importance IN ('standard', 'important', 'critical'))"
            )

    @staticmethod
    def _migrate_question_emphasis(connection: sqlite3.Connection) -> None:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(video_markers)")}
        if "question_emphasis_override" not in columns:
            connection.execute(
                "ALTER TABLE video_markers ADD COLUMN question_emphasis_override INTEGER "
                "CHECK(question_emphasis_override IN (0, 1))"
            )

    @staticmethod
    def content_hash(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    def file_hash(path: str | Path, chunk_size: int = 4 * 1024 * 1024) -> str:
        digest = hashlib.sha256()
        with Path(path).open("rb") as source:
            while chunk := source.read(chunk_size):
                digest.update(chunk)
        return digest.hexdigest()

    def get_video_by_hash(self, content_hash: str) -> sqlite3.Row | None:
        with self.connect() as connection:
            return connection.execute("SELECT * FROM videos WHERE content_hash = ?", (content_hash,)).fetchone()

    def create_video(
        self,
        content_hash: str,
        filename: str,
        video_path: str,
        audio_path: str,
        duration_ms: int,
        source_size: int = 0,
        source_mtime_ns: int = 0,
        *,
        secondary_only: bool = False,
    ) -> int:
        display_name = Path(filename).stem or filename
        source_folder = str(Path(video_path).expanduser().resolve().parent)
        with self.connect() as connection:
            cursor = connection.execute(
                "INSERT INTO videos(content_hash, filename, display_name, video_path, source_folder, audio_path, duration_ms, source_size, source_mtime_ns, is_secondary) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (content_hash, filename, display_name, video_path, source_folder, audio_path, duration_ms, source_size, source_mtime_ns, int(secondary_only)),
            )
            return int(cursor.lastrowid)

    def promote_secondary_video(self, video_id: int) -> None:
        with self.connect() as connection:
            connection.execute("UPDATE videos SET is_secondary = 0 WHERE id = ?", (video_id,))

    def get_video_by_path(self, video_path: str | Path) -> sqlite3.Row | None:
        resolved = str(Path(video_path).expanduser().resolve())
        with self.connect() as connection:
            return connection.execute("SELECT * FROM videos WHERE video_path = ?", (resolved,)).fetchone()

    def update_video_path(
        self, video_id: int, video_path: str, source_size: int | None = None, source_mtime_ns: int | None = None
    ) -> None:
        resolved = str(Path(video_path).expanduser().resolve())
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE videos SET video_path = ?, source_folder = ?,
                    source_size = COALESCE(?, source_size),
                    source_mtime_ns = COALESCE(?, source_mtime_ns)
                WHERE id = ?
                """,
                (resolved, str(Path(resolved).parent), source_size, source_mtime_ns, video_id),
            )

    def update_video_file(self, video_id: int, path: Path, *, source_folder: str | None = None,
                          preserve_names: bool = False) -> None:
        stat = path.stat()
        with self.connect() as connection:
            connection.execute(
                """UPDATE videos SET video_path = ?, filename = CASE WHEN ? THEN filename ELSE ? END,
                   display_name = CASE WHEN ? THEN display_name ELSE ? END,
                   source_size = ?, source_mtime_ns = ?,
                   source_folder = COALESCE(?, source_folder) WHERE id = ?""",
                (str(path.resolve()), preserve_names, path.name, preserve_names, path.stem, stat.st_size, stat.st_mtime_ns,
                 source_folder, video_id),
            )

    def reset_video_content(
        self,
        video_id: int,
        content_hash: str,
        filename: str,
        video_path: str,
        audio_path: str,
        duration_ms: int,
        source_size: int,
        source_mtime_ns: int,
    ) -> None:
        """Replace derived data when a known source path now contains new content."""
        resolved = str(Path(video_path).expanduser().resolve())
        with self.connect() as connection:
            from classcue.study_sync import require_unlinked
            connection.execute("BEGIN IMMEDIATE")
            require_unlinked(connection, video_id)
            for table in (
                "video_transcript_segments",
                "video_keyword_hits",
                "video_markers",
                "video_analysis_runs",
                "video_ai_chunks",
                "video_processing_metrics",
                "video_share_imports",
            ):
                connection.execute(f"DELETE FROM {table} WHERE video_id = ?", (video_id,))
            connection.execute(
                """
                UPDATE videos SET content_hash = ?, filename = ?, video_path = ?, source_folder = ?,
                    audio_path = ?, duration_ms = ?, source_size = ?, source_mtime_ns = ?,
                    status = 'uploaded', transcription_model = ''
                WHERE id = ?
                """,
                (
                    content_hash,
                    filename,
                    resolved,
                    str(Path(resolved).parent),
                    audio_path,
                    duration_ms,
                    source_size,
                    source_mtime_ns,
                    video_id,
                ),
            )

    def update_video_display_name(self, video_id: int, display_name: str) -> None:
        name = display_name.strip()
        if not name:
            raise ValueError("视频显示名称不能为空")
        with self.connect() as connection:
            connection.execute("UPDATE videos SET display_name = ? WHERE id = ?", (name, video_id))

    def get_video(self, video_id: int) -> sqlite3.Row | None:
        with self.connect() as connection:
            return connection.execute(
                "SELECT v.*, EXISTS(SELECT 1 FROM video_transcript_segments s "
                "WHERE s.video_id = v.id) AS has_transcript, "
                "(SELECT COUNT(1) FROM video_slides sl WHERE sl.video_id = v.id) AS slide_count "
                "FROM videos v WHERE v.id = ?",
                (video_id,),
            ).fetchone()

    def list_videos(self, *, include_secondary: bool = False) -> list[sqlite3.Row]:
        with self.connect() as connection:
            return connection.execute(
                "SELECT v.*, EXISTS(SELECT 1 FROM video_transcript_segments s "
                "WHERE s.video_id = v.id) AS has_transcript, "
                "(SELECT COUNT(1) FROM video_slides sl WHERE sl.video_id = v.id) AS slide_count "
                "FROM videos v " + ("" if include_secondary else "WHERE v.is_secondary = 0 ") +
                "ORDER BY v.created_at DESC, v.id DESC"
            ).fetchall()

    # ---- User-facing library folders -------------------------------------------------
    # ``source_folder`` remains the actual filesystem parent.  These helpers
    # manage the logical library tree shown by the UI.

    def create_folder(self, name: str, parent_id: int | None = None) -> int:
        normalized = name.strip()
        if not normalized:
            raise ValueError("文件夹名称不能为空")
        with self.connect() as connection:
            if parent_id is not None:
                parent = connection.execute(
                    "SELECT id FROM video_folders WHERE id = ?", (int(parent_id),)
                ).fetchone()
                if parent is None:
                    raise ValueError("父文件夹不存在")
            next_order = connection.execute(
                "SELECT COALESCE(MAX(library_order), -1) + 1 AS value "
                "FROM video_folders WHERE parent_id IS ?",
                (parent_id,),
            ).fetchone()["value"]
            cursor = connection.execute(
                "INSERT INTO video_folders(name, parent_id, library_order) VALUES (?, ?, ?)",
                (normalized, parent_id, int(next_order)),
            )
            return int(cursor.lastrowid)

    def get_folder(self, folder_id: int) -> sqlite3.Row | None:
        rows = self._folder_summaries("id = ?", (int(folder_id),))
        return rows[0] if rows else None

    def list_folders(self, parent_id: int | None = None) -> list[sqlite3.Row]:
        return self._folder_summaries("parent_id IS ?", (parent_id,))

    def _folder_summaries(self, selection: str, parameters: tuple) -> list[sqlite3.Row]:
        """Aggregate each requested subtree once, without multiplying videos by markers."""
        with self.connect() as connection:
            return connection.execute(
                f"""WITH RECURSIVE roots AS (
                    SELECT * FROM video_folders WHERE {selection}
                ), descendants(root_id, id) AS (
                    SELECT id, id FROM roots
                    UNION
                    SELECT d.root_id, f.id FROM video_folders f
                    JOIN descendants d ON f.parent_id = d.id
                ), video_counts AS (
                    SELECT d.root_id, COUNT(*) AS video_count
                    FROM descendants d JOIN videos v ON v.library_folder_id = d.id
                    WHERE v.is_secondary = 0
                    GROUP BY d.root_id
                ), marker_counts AS (
                    SELECT d.root_id,
                        SUM(m.importance = 'standard') AS standard_count,
                        SUM(m.importance = 'important') AS important_count,
                        SUM(m.importance = 'critical') AS critical_count
                    FROM descendants d JOIN videos v ON v.library_folder_id = d.id
                    JOIN video_markers m ON m.video_id = v.id
                    WHERE m.review_status != 'excluded' AND v.is_secondary = 0
                    GROUP BY d.root_id
                )
                SELECT f.*, COALESCE(v.video_count, 0) AS video_count,
                    COALESCE(m.standard_count, 0) AS standard_count,
                    COALESCE(m.important_count, 0) AS important_count,
                    COALESCE(m.critical_count, 0) AS critical_count
                FROM roots f LEFT JOIN video_counts v ON v.root_id = f.id
                LEFT JOIN marker_counts m ON m.root_id = f.id
                ORDER BY f.library_order, f.name COLLATE NOCASE, f.id""",
                parameters,
            ).fetchall()

    def find_folder_by_name(self, name: str, parent_id: int | None = None) -> sqlite3.Row | None:
        """Return the first logical folder with this name in the requested parent."""
        normalized = name.strip()
        if not normalized:
            return None
        with self.connect() as connection:
            return connection.execute(
                "SELECT * FROM video_folders WHERE name = ? AND parent_id IS ? "
                "ORDER BY id LIMIT 1",
                (normalized, parent_id),
            ).fetchone()

    def import_folder(self, source: str | Path, parent_id: int | None = None) -> int:
        key = source_directory_key(source)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if parent_id is not None and connection.execute(
                "SELECT id FROM video_folders WHERE id = ?", (parent_id,)
            ).fetchone() is None:
                raise ValueError("父文件夹不存在")
            existing = connection.execute(
                "SELECT id, parent_id FROM video_folders WHERE import_source = ?", (key,)
            ).fetchone()
            if existing:
                if parent_id is not None and existing["parent_id"] != parent_id:
                    ancestor = parent_id
                    while ancestor is not None:
                        if ancestor == existing["id"]:
                            raise ValueError("文件夹不能移入自身或其子文件夹")
                        ancestor = connection.execute(
                            "SELECT parent_id FROM video_folders WHERE id = ?", (ancestor,)
                        ).fetchone()["parent_id"]
                    connection.execute(
                        "UPDATE video_folders SET parent_id = ?, library_order = "
                        "(SELECT COALESCE(MAX(library_order), -1) + 1 FROM video_folders WHERE parent_id IS ?), "
                        "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (parent_id, parent_id, existing["id"]),
                    )
                return int(existing["id"])
            base = Path(source).name or "视频文件夹"
            name, suffix = base, 1
            while connection.execute(
                "SELECT 1 FROM video_folders WHERE parent_id IS ? AND name = ?", (parent_id, name)
            ).fetchone():
                name = f"{base} ({suffix})"
                suffix += 1
            order = connection.execute(
                "SELECT COALESCE(MAX(library_order), -1) + 1 FROM video_folders WHERE parent_id IS ?",
                (parent_id,),
            ).fetchone()[0]
            return int(connection.execute(
                "INSERT INTO video_folders(name, parent_id, library_order, import_source) VALUES (?, ?, ?, ?)",
                (name, parent_id, order, key),
            ).lastrowid)

    def update_folder(self, folder_id: int, name: str) -> None:
        normalized = name.strip()
        if not normalized:
            raise ValueError("文件夹名称不能为空")
        with self.connect() as connection:
            updated = connection.execute(
                "UPDATE video_folders SET name = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (normalized, int(folder_id)),
            )
            if updated.rowcount == 0:
                raise ValueError("文件夹不存在")

    def set_folder_parent(
        self, folder_id: int, parent_id: int | None, *, record_undo: bool = False,
        previous_order: list[tuple[str, int]] | None = None,
    ) -> None:
        with self.connect() as connection:
            # Serialize ancestry validation with the move to prevent concurrent cycles.
            connection.execute("BEGIN IMMEDIATE")
            folder = connection.execute(
                "SELECT parent_id FROM video_folders WHERE id = ?", (folder_id,)
            ).fetchone()
            if folder is None:
                raise ValueError("文件夹不存在")
            ancestor = parent_id
            visited = {folder_id}
            while ancestor is not None:
                if ancestor in visited:
                    raise ValueError("不能将文件夹移入自身或其子文件夹")
                visited.add(ancestor)
                row = connection.execute(
                    "SELECT parent_id FROM video_folders WHERE id = ?", (ancestor,)
                ).fetchone()
                if row is None:
                    raise ValueError("目标文件夹不存在")
                ancestor = row["parent_id"]
            if folder["parent_id"] == parent_id:
                return
            before = self._library_positions(connection, [("folder", folder_id)]) if record_undo else []
            visible_order = self._library_visible_order(connection, folder["parent_id"], previous_order) if record_undo else []
            next_order = connection.execute(
                "SELECT COALESCE(MAX(library_order), -1) + 1 FROM ("
                "SELECT library_order FROM video_folders WHERE parent_id IS ? "
                "UNION ALL SELECT library_order FROM videos WHERE library_folder_id IS ?)",
                (parent_id, parent_id),
            ).fetchone()[0]
            connection.execute(
                "UPDATE video_folders SET parent_id = ?, library_order = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (parent_id, next_order, folder_id),
            )
            if record_undo:
                self._record_library_layout(connection, "move_folder", before, visible_order)

    def delete_folder(self, folder_id: int) -> None:
        with self.connect() as connection:
            deleted = connection.execute(
                "DELETE FROM video_folders WHERE id = ?", (int(folder_id),)
            )
            if deleted.rowcount == 0:
                raise ValueError("文件夹不存在")

    def get_secondary_view(self, video_id: int) -> sqlite3.Row | None:
        with self.connect() as connection:
            return connection.execute(
                "SELECT s.secondary_video_id AS video_id, s.offset_ms, s.use_primary_audio, v.filename, v.duration_ms "
                "FROM video_secondary_views s JOIN videos v ON v.id = s.secondary_video_id "
                "WHERE s.video_id = ?", (video_id,),
            ).fetchone()

    def set_secondary_view(self, video_id: int, secondary_video_id: int, offset_ms: int = 0) -> None:
        if video_id == secondary_video_id:
            raise ValueError("副视角不能使用主视频本身，请选择另一个视频")
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO video_secondary_views(video_id, secondary_video_id, offset_ms) VALUES (?, ?, ?) "
                "ON CONFLICT(video_id) DO UPDATE SET secondary_video_id = excluded.secondary_video_id, "
                "offset_ms = excluded.offset_ms", (video_id, secondary_video_id, offset_ms),
            )

    def set_secondary_view_offset(self, video_id: int, offset_ms: int | None, use_primary_audio: bool | None = None) -> None:
        with self.connect() as connection:
            if not connection.execute(
                "UPDATE video_secondary_views SET offset_ms = COALESCE(?, offset_ms), "
                "use_primary_audio = COALESCE(?, use_primary_audio) WHERE video_id = ?",
                (offset_ms, use_primary_audio, video_id),
            ).rowcount:
                raise ValueError("尚未导入副视角视频")

    def remove_secondary_view(self, video_id: int) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM video_secondary_views WHERE video_id = ?", (video_id,))

    # ---- Recycle bin --------------------------------------------------------------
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

    @staticmethod
    def _rollback_moved_files(moved: list[dict[str, object]], trash_directory: Path) -> list[str]:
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
                if not VideoStore._matches_trash_record(record, destination):
                    retained.append(str(source))
                continue
            if not VideoStore._matches_trash_record(record, source):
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
            VideoStore._remove_empty_recycle_directories(trash_directory)
        return retained

    @staticmethod
    def _move_file_into_trash(source: Path, destination: Path) -> dict[str, object]:
        """Move one managed file into the trash, recording its byte identity.

        The size and SHA-256 of the preserved bytes let a later undo decide
        whether a same-name file at the original location really is the
        recycle material rather than an unrelated external file.
        """
        # Read identity before moving: a failed read must not leave an
        # unrecorded moved file outside the caller's rollback list.
        identity = {
            "size": source.stat().st_size,
            "sha256": VideoStore.file_hash(source),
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
                    ("capture", "question_captures", QuestionCaptures(self)),
                    ("frame", "bili_frames", FrameStore(self)),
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
        QuestionCaptures(self).collect()
        from classcue.bilibili_frames import FrameStore
        FrameStore(self).collect()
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

    @staticmethod
    def _matches_trash_record(record: dict[str, object], destination: Path) -> bool:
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
            return VideoStore.file_hash(destination) == expected_hash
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
                record["sha256"] = VideoStore.file_hash(source)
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
    def _library_positions(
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

    def _record_library_layout(
        self, connection: sqlite3.Connection, kind: str, before: list[dict[str, object]],
        visible_order: list[dict[str, object]],
    ) -> None:
        after = self._library_positions(connection, [(item["type"], item["id"]) for item in before])
        if before == after and (not before or visible_order == self._library_directory_order(connection, before[0]["parent_id"])):
            return
        connection.execute("DELETE FROM library_redo_history")
        connection.execute(
            "INSERT INTO library_undo_history(operation_id, kind, payload_json) VALUES (?, ?, ?)",
            (uuid.uuid4().hex, kind, json.dumps({
                "before": before, "after": after, "visible_order": visible_order,
                "after_order": self._library_directory_order(connection, after[0]["parent_id"]),
            })),
        )

    @staticmethod
    def _library_directory_order(connection: sqlite3.Connection, parent_id: int | None) -> list[dict[str, object]]:
        return [{"type": row["kind"], "id": row["id"]} for row in connection.execute(
            "SELECT 'folder' AS kind, id, library_order FROM video_folders WHERE parent_id IS ? "
            "UNION ALL SELECT 'video' AS kind, id, library_order FROM videos WHERE library_folder_id IS ? AND is_secondary = 0 "
            "ORDER BY library_order, id",
            (parent_id, parent_id),
        )]

    def _library_visible_order(
        self, connection: sqlite3.Connection, parent_id: int | None, previous: list[tuple[str, int]] | None,
    ) -> list[dict[str, object]]:
        current = self._library_directory_order(connection, parent_id)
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
                if self._library_positions(connection, keys) != after:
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
                current_order = self._library_directory_order(connection, parent_id)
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
                    "ordered_items": self._library_directory_order(connection, parent_id)}

    def set_video_folder(
        self, video_id: int, folder_id: int | None, *, record_undo: bool = False,
        previous_order: list[tuple[str, int]] | None = None,
    ) -> None:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            before = self._library_positions(connection, [("video", video_id)]) if record_undo else []
            if record_undo and before[0]["parent_id"] == folder_id:
                return
            visible_order = self._library_visible_order(connection, before[0]["parent_id"], previous_order) if record_undo else []
            if folder_id is not None:
                exists = connection.execute(
                    "SELECT id FROM video_folders WHERE id = ?", (int(folder_id),)
                ).fetchone()
                if exists is None:
                    raise ValueError("文件夹不存在")
                next_order = connection.execute(
                    "SELECT COALESCE(MAX(library_order), -1) + 1 AS value "
                    "FROM videos WHERE library_folder_id = ?",
                    (int(folder_id),),
                ).fetchone()["value"]
            else:
                next_order = connection.execute(
                    "SELECT COALESCE(MAX(library_order), -1) + 1 AS value "
                    "FROM videos WHERE library_folder_id IS NULL",
                ).fetchone()["value"]
            updated = connection.execute(
                "UPDATE videos SET library_folder_id = ?, library_order = ? WHERE id = ?",
                (folder_id, int(next_order), int(video_id)),
            )
            if updated.rowcount == 0:
                raise ValueError("视频不存在")
            if record_undo:
                self._record_library_layout(connection, "move_video", before, visible_order)

    def list_folder_videos(self, folder_id: int | None, *, recursive: bool = False) -> list[sqlite3.Row]:
        with self.connect() as connection:
            if recursive and folder_id is not None:
                return connection.execute(
                    "WITH RECURSIVE tree(id) AS (SELECT id FROM video_folders WHERE id = ? "
                    "UNION SELECT f.id FROM video_folders f JOIN tree t ON f.parent_id = t.id) "
                    "SELECT v.*, EXISTS(SELECT 1 FROM video_transcript_segments s "
                    "WHERE s.video_id = v.id) AS has_transcript FROM videos v "
                    "WHERE v.library_folder_id IN (SELECT id FROM tree) AND v.is_secondary = 0 "
                    "ORDER BY v.library_folder_id, v.library_order, v.display_name COLLATE NOCASE, v.id",
                    (int(folder_id),),
                ).fetchall()
            return connection.execute(
                "SELECT v.*, EXISTS(SELECT 1 FROM video_transcript_segments s "
                "WHERE s.video_id = v.id) AS has_transcript FROM videos v "
                "WHERE v.library_folder_id IS ? AND v.is_secondary = 0 "
                "ORDER BY v.library_order, v.display_name COLLATE NOCASE, v.id",
                (None if folder_id is None else int(folder_id),),
            ).fetchall()

    def reorder_library_items(
        self,
        parent_id: int | None,
        ordered_folders: list[int],
        ordered_videos: list[int],
    ) -> None:
        """Persist drag-and-drop positions for one directory.

        Folder and video positions share one integer sequence.  Callers may
        submit either list (or both) in the desired visual order; the method
        validates ownership so an item cannot be moved across directories by
        accident.
        """
        with self.connect() as connection:
            expected_folders = {
                int(row["id"])
                for row in connection.execute(
                    "SELECT id FROM video_folders WHERE parent_id IS ?", (parent_id,)
                )
            }
            expected_videos = {
                int(row["id"])
                for row in connection.execute(
                    "SELECT id FROM videos WHERE library_folder_id IS ? AND is_secondary = 0", (parent_id,)
                )
            }
            if set(ordered_folders) - expected_folders:
                raise ValueError("排序列表包含不属于当前目录的文件夹")
            if set(ordered_videos) - expected_videos:
                raise ValueError("排序列表包含不属于当前目录的视频")
            if len(set(ordered_folders)) != len(ordered_folders) or len(set(ordered_videos)) != len(ordered_videos):
                raise ValueError("排序列表不能包含重复项目")
            position = 0
            for folder_id in ordered_folders:
                connection.execute(
                    "UPDATE video_folders SET library_order = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (position, int(folder_id)),
                )
                position += 1
            for video_id in ordered_videos:
                connection.execute(
                    "UPDATE videos SET library_order = ? WHERE id = ?",
                    (position, int(video_id)),
                )
                position += 1

    def reorder_library(
        self,
        parent_id: int | None,
        ordered_items: list[tuple[str, int]],
        *, record_undo: bool = False,
        previous_order: list[tuple[str, int]] | None = None,
    ) -> None:
        """Persist a mixed folder/video order from a drag-and-drop payload."""
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            expected_folders = {
                int(row["id"])
                for row in connection.execute(
                    "SELECT id FROM video_folders WHERE parent_id IS ?", (parent_id,)
                )
            }
            expected_videos = {
                int(row["id"])
                for row in connection.execute(
                    "SELECT id FROM videos WHERE library_folder_id IS ? AND is_secondary = 0", (parent_id,)
                )
            }
            seen: set[tuple[str, int]] = set()
            for kind, item_id in ordered_items:
                normalized_kind = "folder" if kind in {"folder", "folders"} else "video" if kind in {"video", "videos"} else ""
                key = (normalized_kind, int(item_id))
                if not normalized_kind or key in seen:
                    raise ValueError("排序列表包含无效或重复项目")
                seen.add(key)
                if normalized_kind == "folder" and int(item_id) not in expected_folders:
                    raise ValueError("排序列表包含不属于当前目录的文件夹")
                if normalized_kind == "video" and int(item_id) not in expected_videos:
                    raise ValueError("排序列表包含不属于当前目录的视频")
            # A client may send only the dragged item(s).  Keep all omitted
            # siblings in their previous order and append them after the
            # explicitly ordered items so positions remain deterministic.
            existing = [
                (str(row["kind"]), int(row["id"]))
                for row in connection.execute(
                    """
                    SELECT 'folder' AS kind, id, library_order
                    FROM video_folders WHERE parent_id IS ?
                    UNION ALL
                    SELECT 'video' AS kind, id, library_order
                    FROM videos WHERE library_folder_id IS ? AND is_secondary = 0
                    ORDER BY library_order, id
                    """,
                    (parent_id, parent_id),
                )
            ]
            provided = {(("folder" if kind in {"folder", "folders"} else "video"), int(item_id)) for kind, item_id in ordered_items}
            sequence = list(ordered_items) + [item for item in existing if item not in provided]
            before = self._library_positions(connection, existing) if record_undo else []
            visible_order = self._library_visible_order(connection, parent_id, previous_order) if record_undo else []
            for position, (kind, item_id) in enumerate(sequence):
                if kind in {"folder", "folders"}:
                    connection.execute(
                        "UPDATE video_folders SET library_order = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (position, int(item_id)),
                    )
                else:
                    connection.execute(
                        "UPDATE videos SET library_order = ? WHERE id = ?",
                        (position, int(item_id)),
                    )
            if record_undo:
                self._record_library_layout(connection, "reorder", before, visible_order)

    def set_status(self, video_id: int, status: str) -> None:
        with self.connect() as connection:
            connection.execute("UPDATE videos SET status = ? WHERE id = ?", (status, video_id))

    def release_resource_paused_video(self, video_id: int, previous_status: str | None = None) -> None:
        """Restore the video's usable status when its resource pause ends."""
        with self.connect() as connection:
            connection.execute(
                """UPDATE videos SET status = CASE
                       WHEN ? IS NOT NULL THEN ?
                       WHEN EXISTS (SELECT 1 FROM video_analysis_runs WHERE video_id = videos.id AND status = 'completed')
                           OR EXISTS (SELECT 1 FROM video_markers WHERE video_id = videos.id) THEN 'review_ready'
                       WHEN EXISTS (SELECT 1 FROM video_transcript_segments WHERE video_id = videos.id) THEN 'transcribed'
                       ELSE 'uploaded'
                   END
                   WHERE id = ? AND status = 'resource_paused'""",
                (previous_status, previous_status, video_id),
            )

    def mark_transcribed(
        self, video_id: int, segments: list[TranscriptSegment], model_id: str = ""
    ) -> None:
        with self.connect() as connection:
            from classcue.study_sync import require_unlinked
            connection.execute("BEGIN IMMEDIATE")
            require_unlinked(connection, video_id)
            connection.execute("DELETE FROM video_transcript_segments WHERE video_id = ?", (video_id,))
            connection.executemany(
                "INSERT INTO video_transcript_segments(video_id, segment_id, start_ms, end_ms, text, words_json) VALUES (?, ?, ?, ?, ?, ?)",
                [(video_id, segment.id, segment.start_ms, segment.end_ms, segment.text, json.dumps(segment.words or [], ensure_ascii=False)) for segment in segments],
            )
            connection.execute(
                "UPDATE videos SET status = 'transcribed', transcription_model = ? WHERE id = ?",
                (model_id, video_id),
            )
        from classcue.cache_cleanup import cleanup_saved_transcript
        cleanup_saved_transcript(self, video_id)

    def claim_retranscription(self, video_id: int) -> bool:
        with self.connect() as connection:
            from classcue.study_sync import require_unlinked
            connection.execute("BEGIN IMMEDIATE")
            require_unlinked(connection, video_id)
            updated = connection.execute(
                "UPDATE videos SET status = 'processing' WHERE id = ? AND status != 'processing'",
                (video_id,),
            )
            return updated.rowcount == 1

    def replace_transcript_for_reanalysis(
        self, video_id: int, segments: list[TranscriptSegment], model_id: str
    ) -> None:
        with self.connect() as connection:
            from classcue.study_sync import require_unlinked
            connection.execute("BEGIN IMMEDIATE")
            require_unlinked(connection, video_id)
            for table in (
                "video_transcript_segments", "video_keyword_hits", "video_markers",
                "video_analysis_runs", "video_ai_chunks", "video_processing_metrics",
                "video_share_imports",
            ):
                connection.execute(f"DELETE FROM {table} WHERE video_id = ?", (video_id,))
            connection.executemany(
                "INSERT INTO video_transcript_segments(video_id, segment_id, start_ms, end_ms, text, words_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [(video_id, segment.id, segment.start_ms, segment.end_ms, segment.text,
                  json.dumps(segment.words or [], ensure_ascii=False)) for segment in segments],
            )
            connection.execute(
                "UPDATE videos SET status = 'transcribed', transcription_model = ? WHERE id = ?",
                (model_id, video_id),
            )
        from classcue.cache_cleanup import cleanup_saved_transcript
        cleanup_saved_transcript(self, video_id)

    def get_segments(self, video_id: int) -> list[TranscriptSegment]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM video_transcript_segments WHERE video_id = ? ORDER BY start_ms", (video_id,)).fetchall()
        return [TranscriptSegment(int(row["segment_id"]), int(row["start_ms"]), int(row["end_ms"]), row["text"], json.loads(row["words_json"] or "[]")) for row in rows]

    def list_slides(
        self,
        video_id: int,
        *,
        start_ms: int | None = None,
        end_ms: int | None = None,
        include_auxiliary: bool = False,
    ) -> list[sqlite3.Row]:
        clauses = ["video_id = ?"]
        values: list[object] = [int(video_id)]
        if start_ms is not None and end_ms is not None:
            clauses.extend(["end_ms > ?", "start_ms < ?"])
            values.extend([int(start_ms), int(end_ms)])
        if not include_auxiliary:
            clauses.append("retention_class = 'primary'")
        query = "SELECT * FROM video_slides WHERE " + " AND ".join(clauses)
        query += " ORDER BY start_ms, id"
        with self.connect() as connection:
            return connection.execute(query, tuple(values)).fetchall()

    def get_slide(self, slide_id: int) -> sqlite3.Row | None:
        with self.connect() as connection:
            return connection.execute(
                "SELECT * FROM video_slides WHERE id = ?", (int(slide_id),)
            ).fetchone()

    def replace_video_slides(self, video_id: int, slides: list[dict[str, object]]) -> list[sqlite3.Row]:
        previous_end = -1
        for slide in slides:
            start, end, representative = (int(slide[key]) for key in ("start_ms", "end_ms", "representative_ms"))
            visible_start = int(slide.get("visible_from_ms", representative))
            visible_end = int(slide.get("visible_until_ms", representative + 1))
            if not (
                previous_end <= start < end and start <= visible_start <= representative < visible_end <= end
                and int(slide.get("page_start_ms", start)) <= start
                and int(slide.get("page_end_ms", end)) >= end
            ):
                raise ValueError("PPT 时间范围无效或重叠")
            previous_end = end
        with self.connect() as connection:
            connection.execute("DELETE FROM video_slides WHERE video_id = ?", (int(video_id),))
            if slides:
                connection.executemany(
                    """
                    INSERT INTO video_slides(
                        video_id, start_ms, end_ms, representative_ms, image_path,
                        image_hash, duration_ms, retention_class, confidence,
                        is_llm_preferred, information_score,
                        roi_json, extraction_version, visible_from_ms, visible_until_ms,
                        page_start_ms, page_end_ms, ignore_regions_json, cache_identity
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            int(video_id),
                            int(slide["start_ms"]),
                            int(slide["end_ms"]),
                            int(slide["representative_ms"]),
                            str(slide["image_path"]),
                            str(slide["image_hash"]),
                            int(slide["duration_ms"]),
                            str(slide["retention_class"]),
                            float(slide["confidence"]),
                            1 if slide.get("is_llm_preferred", True) else 0,
                            float(slide.get("information_score", 0)),
                            str(slide["roi_json"]),
                            str(slide["extraction_version"]),
                            int(slide.get("visible_from_ms", slide["representative_ms"])),
                            int(slide.get("visible_until_ms", int(slide["representative_ms"]) + 1)),
                            int(slide.get("page_start_ms", slide["start_ms"])),
                            int(slide.get("page_end_ms", slide["end_ms"])),
                            str(slide.get("ignore_regions_json", "[]")),
                            str(slide.get("cache_identity", "")),
                        )
                        for slide in slides
                    ],
                )
            return connection.execute(
                "SELECT * FROM video_slides WHERE video_id = ? ORDER BY start_ms, id",
                (int(video_id),),
            ).fetchall()

    def slide_image_paths(self, video_id: int) -> list[str]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT image_path FROM video_slides WHERE video_id = ?",
                (int(video_id),),
            ).fetchall()
        return [str(row["image_path"]) for row in rows if row["image_path"]]

    def has_transcript(self, video_id: int) -> bool:
        with self.connect() as connection:
            return connection.execute(
                "SELECT 1 FROM video_transcript_segments WHERE video_id = ? LIMIT 1", (video_id,)
            ).fetchone() is not None

    def search_subtitles(
        self, query: str, *, limit: int = 20, offset: int = 0, video_id: int | None = None,
        preferred_video_id: int | None = None, folder_id: int | None = None,
        root_only: bool = False,
        queries: list[str] | None = None, match_mode: str = "any",
        merge_gap_ms: int | None = None, diverse: bool = False,
    ) -> dict[str, object]:
        with self.connect() as connection:
            return search_subtitles(connection, query, limit=limit, offset=offset, video_id=video_id,
                                    preferred_video_id=preferred_video_id, folder_id=folder_id, root_only=root_only,
                                    queries=queries, match_mode=match_mode, merge_gap_ms=merge_gap_ms, diverse=diverse)

    def replace_keyword_hits(self, video_id: int, matches: list[TriggerMatch], segments: list[TranscriptSegment]) -> None:
        source_by_id = {segment.id: segment.text for segment in segments}
        with self.connect() as connection:
            connection.execute("DELETE FROM video_keyword_hits WHERE video_id = ?", (video_id,))
            connection.executemany(
                "INSERT INTO video_keyword_hits(video_id, segment_id, start_ms, end_ms, phrase, strength, category, source_quote) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        video_id,
                        match.segment_id,
                        match.start_ms,
                        match.end_ms,
                        match.phrase,
                        match.strength,
                        match.category,
                        source_by_id.get(match.segment_id, ""),
                    )
                    for match in matches
                ],
            )

    def list_keyword_hits(self, video_id: int) -> list[sqlite3.Row]:
        with self.connect() as connection:
            return connection.execute(
                "SELECT * FROM video_keyword_hits WHERE video_id = ? ORDER BY start_ms, phrase", (video_id,)
            ).fetchall()

    def add_marker(
        self,
        video_id: int,
        start_ms: int,
        end_ms: int,
        title: str,
        note: str,
        source_quote: str,
        trigger_phrase: str,
        confidence: float,
        analysis_mode: str = "high_recall",
    ) -> int:
        with self.connect() as connection:
            return self._add_marker(
                connection, video_id, start_ms, end_ms, title, note, source_quote,
                trigger_phrase, confidence, analysis_mode,
            )

    def _add_marker(
        self, connection, video_id, start_ms, end_ms, title, note, source_quote,
        trigger_phrase, confidence, analysis_mode,
    ) -> int:
        if end_ms <= start_ms:
            raise ValueError("结束时间必须晚于开始时间")
        existing = connection.execute(
            "SELECT id FROM video_markers WHERE video_id = ? AND start_ms = ? AND end_ms = ? AND trigger_phrase = ? AND analysis_mode = ?",
            (video_id, start_ms, end_ms, trigger_phrase, analysis_mode),
        ).fetchone()
        if existing:
            return int(existing["id"])
        cursor = connection.execute(
            "INSERT INTO video_markers(video_id, start_ms, end_ms, title, note, source_quote, trigger_phrase, confidence, analysis_mode) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (video_id, start_ms, end_ms, title.strip(), note.strip(), source_quote, trigger_phrase, confidence, analysis_mode),
        )
        return int(cursor.lastrowid)

    def create_manual_question(self, video_id: int, time_ms: int) -> sqlite3.Row:
        if type(time_ms) is not int or time_ms < 0:
            raise ValueError("定位时间必须是非负整数")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            video = connection.execute("SELECT duration_ms FROM videos WHERE id = ?", (video_id,)).fetchone()
            if video is None:
                raise KeyError(video_id)
            duration = int(video["duration_ms"])
            if duration > 0:
                if time_ms > duration:
                    raise ValueError("定位时间不能超过视频时长")
                time_ms = min(time_ms, duration - 1)
            subtitle = connection.execute(
                "SELECT text FROM video_transcript_segments "
                "WHERE video_id = ? AND start_ms <= ? AND end_ms > ? ORDER BY start_ms, segment_id LIMIT 1",
                (video_id, time_ms, time_ms),
            ).fetchone()
            marker_id = self._add_marker(
                connection, video_id, time_ms, time_ms + 1,
                f"手动题目 · {format_time(time_ms)}", "", subtitle["text"] if subtitle else "",
                f"MANUAL-question:{uuid.uuid4().hex}", 1.0, "question_extraction",
            )
            return connection.execute("SELECT * FROM video_markers WHERE id = ?", (marker_id,)).fetchone()

    def rename_manual_question(self, marker_id: int, title: str) -> sqlite3.Row:
        title = title.strip()
        if not title or len(title) > 200:
            raise ValueError("题目名称需要 1 至 200 个字符")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            marker = connection.execute("SELECT * FROM video_markers WHERE id = ?", (marker_id,)).fetchone()
            if marker is None:
                raise KeyError(marker_id)
            if marker["analysis_mode"] != "question_extraction" or not marker["trigger_phrase"].startswith("MANUAL-question:"):
                raise ValueError("仅手动题目支持修改名称")
            connection.execute("UPDATE video_markers SET title = ? WHERE id = ?", (title, marker_id))
            return connection.execute("SELECT * FROM video_markers WHERE id = ?", (marker_id,)).fetchone()

    def publish_semantic_markers(
        self, video_id: int, analysis_mode: str, markers: list[dict], *,
        replace_existing: bool = False, complete_analysis: bool = False, should_stop=None,
    ) -> None:
        from classcue.processing_control import ProcessingCancelled

        def checkpoint():
            if should_stop and should_stop():
                raise ProcessingCancelled("用户已请求停止 AI 筛选")

        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            checkpoint()
            if replace_existing:
                connection.execute(
                    "DELETE FROM video_markers WHERE video_id = ? AND analysis_mode = ? "
                    "AND review_status != 'excluded' AND user_start_ms IS NULL AND importance = 'standard' "
                    "AND sync_id = '' AND question_emphasis_override IS NULL AND trigger_phrase NOT LIKE 'MANUAL-%' "
                    "AND NOT EXISTS (SELECT 1 FROM question_visuals q WHERE q.marker_id=video_markers.id "
                    "AND (json_extract(q.payload_json, '$.binding') IS NOT NULL "
                    "OR json_extract(q.payload_json, '$.binding_mode') = 'manual'))",
                    (video_id, analysis_mode),
                )
            for marker in markers:
                self._add_marker(
                    connection, video_id, marker["start_ms"], marker["end_ms"],
                    marker["title"], marker["note"], marker["source_quote"],
                    marker["trigger_phrase"], marker["confidence"], analysis_mode,
                )
            if complete_analysis:
                connection.execute(
                    """INSERT INTO video_analysis_runs(
                        video_id, analysis_mode, status, candidate_count, updated_at
                    ) VALUES (?, ?, 'completed', ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(video_id, analysis_mode) DO UPDATE SET
                        status = 'completed', candidate_count = excluded.candidate_count,
                        updated_at = CURRENT_TIMESTAMP""",
                    (video_id, analysis_mode, len(markers)),
                )
                connection.execute("UPDATE videos SET status = 'review_ready' WHERE id = ?", (video_id,))
            checkpoint()

    def list_markers(self, video_id: int, analysis_mode: str | None = None) -> list[sqlite3.Row]:
        with self.connect() as connection:
            if analysis_mode:
                return connection.execute(
                    "SELECT * FROM video_markers WHERE video_id = ? AND analysis_mode = ? AND review_status != 'excluded' ORDER BY start_ms",
                    (video_id, analysis_mode),
                ).fetchall()
            return connection.execute(
                "SELECT * FROM video_markers WHERE video_id = ? AND review_status != 'excluded' ORDER BY start_ms",
                (video_id,),
            ).fetchall()

    def marker_importance_counts(self, video_id: int | None = None) -> dict[int, dict[str, int]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT video_id, importance, COUNT(*) AS count FROM video_markers "
                "WHERE review_status != 'excluded' "
                + ("AND video_id = ? " if video_id is not None else "")
                + "GROUP BY video_id, importance",
                (video_id,) if video_id is not None else (),
            ).fetchall()
        counts: dict[int, dict[str, int]] = {}
        for row in rows:
            values = counts.setdefault(int(row["video_id"]), {"standard": 0, "important": 0, "critical": 0})
            values[row["importance"]] = int(row["count"])
        return counts

    def list_excluded_markers(self, video_id: int) -> list[sqlite3.Row]:
        with self.connect() as connection:
            return connection.execute(
                "SELECT * FROM video_markers WHERE video_id = ? AND review_status = 'excluded' ORDER BY start_ms",
                (video_id,),
            ).fetchall()

    def set_marker_review_status(self, marker_id: int, review_status: str) -> None:
        if review_status not in {"active", "mastered", "excluded"}:
            raise ValueError("未知的重点复习状态")
        with self.connect() as connection:
            connection.execute(
                "UPDATE video_markers SET review_status = ? WHERE id = ?",
                (review_status, marker_id),
            )

    def set_marker_jump_time(self, marker_id: int, user_start_ms: int | None) -> sqlite3.Row:
        if user_start_ms is not None and (type(user_start_ms) is not int or user_start_ms < 0):
            raise ValueError("跳转时间必须为非负整数毫秒")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            marker = connection.execute(
                "SELECT m.*, v.duration_ms FROM video_markers m "
                "JOIN videos v ON v.id = m.video_id WHERE m.id = ?",
                (marker_id,),
            ).fetchone()
            if marker is None:
                raise KeyError(marker_id)
            if user_start_ms is not None and marker["duration_ms"] > 0 and user_start_ms > marker["duration_ms"]:
                raise ValueError("跳转时间不能超过视频时长")
            connection.execute(
                "UPDATE video_markers SET user_start_ms = ?, user_start_updated_at = "
                "CASE WHEN ? IS NULL THEN NULL ELSE CURRENT_TIMESTAMP END WHERE id = ?",
                (user_start_ms, user_start_ms, marker_id),
            )
            return connection.execute("SELECT * FROM video_markers WHERE id = ?", (marker_id,)).fetchone()

    def set_marker_importance(self, marker_id: int, importance: str) -> sqlite3.Row:
        if importance not in {"standard", "important", "critical"}:
            raise ValueError("未知的考点重要程度")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                "UPDATE video_markers SET importance = ? WHERE id = ?", (importance, marker_id),
            )
            if updated.rowcount == 0:
                raise KeyError(marker_id)
            return connection.execute("SELECT * FROM video_markers WHERE id = ?", (marker_id,)).fetchone()

    def question_emphasis_states(self, video_id: int) -> dict[int, bool]:
        """Highlight question intervals within 60 seconds of any saved exam point."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT q.id, COALESCE(q.question_emphasis_override, EXISTS(
                    SELECT 1 FROM video_markers m
                    WHERE m.video_id = q.video_id AND m.analysis_mode != 'question_extraction'
                    AND m.review_status != 'excluded'
                    AND m.start_ms <= q.end_ms + 60000 AND m.end_ms >= q.start_ms - 60000
                )) AS emphasized
                FROM video_markers q
                WHERE q.video_id = ? AND q.analysis_mode = 'question_extraction'
                """,
                (video_id,),
            ).fetchall()
        return {int(row["id"]): bool(row["emphasized"]) for row in rows}

    def set_question_emphasis(self, marker_id: int, emphasized: bool | None) -> sqlite3.Row:
        if emphasized is not None and type(emphasized) is not bool:
            raise ValueError("强调状态必须是布尔值或空值")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            marker = connection.execute("SELECT * FROM video_markers WHERE id = ?", (marker_id,)).fetchone()
            if marker is None:
                raise KeyError(marker_id)
            if marker["analysis_mode"] != "question_extraction":
                raise ValueError("仅题目支持强调状态")
            connection.execute(
                "UPDATE video_markers SET question_emphasis_override = ? WHERE id = ?",
                (None if emphasized is None else int(emphasized), marker_id),
            )
            return connection.execute("SELECT * FROM video_markers WHERE id = ?", (marker_id,)).fetchone()

    def delete_markers_for_mode(self, video_id: int, analysis_mode: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM video_markers WHERE video_id = ? AND analysis_mode = ? "
                "AND review_status != 'excluded' AND user_start_ms IS NULL AND importance = 'standard' "
                "AND sync_id = '' AND question_emphasis_override IS NULL AND trigger_phrase NOT LIKE 'MANUAL-%' "
                "AND NOT EXISTS (SELECT 1 FROM question_visuals q WHERE q.marker_id=video_markers.id "
                "AND (json_extract(q.payload_json, '$.binding') IS NOT NULL "
                "OR json_extract(q.payload_json, '$.binding_mode') = 'manual'))",
                (video_id, analysis_mode),
            )

    def get_ai_chunk_selection(self, video_id: int, analysis_mode: str, chunk_key: str) -> str | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT selection_json FROM video_ai_chunks WHERE video_id = ? AND analysis_mode = ? AND chunk_key = ?",
                (video_id, analysis_mode, chunk_key),
            ).fetchone()
        return str(row["selection_json"]) if row else None

    def save_ai_chunk_selection(
        self, video_id: int, analysis_mode: str, chunk_key: str, selection_json: str
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO video_ai_chunks(video_id, analysis_mode, chunk_key, selection_json, updated_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(video_id, analysis_mode, chunk_key) DO UPDATE SET
                    selection_json = excluded.selection_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (video_id, analysis_mode, chunk_key, selection_json),
            )

    def get_analysis_run(self, video_id: int, analysis_mode: str) -> sqlite3.Row | None:
        with self.connect() as connection:
            return connection.execute(
                "SELECT * FROM video_analysis_runs WHERE video_id = ? AND analysis_mode = ?", (video_id, analysis_mode)
            ).fetchone()

    def get_recall_selection(self) -> dict:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM recall_selection WHERE id=1").fetchone()
        return {"analysis_modes": json.loads(row["modes_json"]) if row else ["medium_recall"],
                "revision": row["revision"] if row else 0, "initialized": row is not None}

    def save_recall_selection(self, modes: list[str], expected_revision: int) -> dict:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT revision FROM recall_selection WHERE id=1").fetchone()
            revision = row["revision"] if row else 0
            if revision != expected_revision:
                raise ValueError("处理方案已在其他窗口更新，请重新读取后选择")
            for mode in modes:
                if mode.startswith("custom_"):
                    scheme = connection.execute(
                        "SELECT archived FROM recall_schemes WHERE id=?", (mode,)).fetchone()
                    if scheme is None or scheme["archived"]:
                        raise ValueError("自定义召回方案不存在或已停用，请重新选择")
            value = list(dict.fromkeys(modes))
            connection.execute(
                "INSERT INTO recall_selection VALUES(1,?,?) "
                "ON CONFLICT(id) DO UPDATE SET modes_json=excluded.modes_json,revision=excluded.revision",
                (json.dumps(value), revision + 1),
            )
        return {"analysis_modes": value, "revision": revision + 1, "initialized": True}

    def list_recall_schemes(self) -> list[dict]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM recall_schemes ORDER BY created_at, id").fetchall()
        return [self._recall_scheme_payload(row) for row in rows]

    @staticmethod
    def _recall_scheme_payload(row) -> dict:
        return {**json.loads(row["config_json"]), "id": row["id"], "name": row["name"],
                "revision": row["revision"], "archived": bool(row["archived"])}

    def get_recall_scheme(self, scheme_id: str) -> dict | None:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM recall_schemes WHERE id = ?", (scheme_id,)).fetchone()
        return self._recall_scheme_payload(row) if row else None

    def save_recall_scheme(self, config: dict, scheme_id: str | None = None) -> dict:
        from classcue.recall_schemes import semantic_hash
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute("SELECT * FROM recall_schemes WHERE id = ?", (scheme_id,)).fetchone() if scheme_id else None
            if scheme_id and previous is None:
                raise ValueError("自定义召回方案不存在")
            rows = connection.execute("SELECT * FROM recall_schemes WHERE archived = 0").fetchall()
            if any(row["id"] != scheme_id and row["name"].casefold() == config["name"].casefold() for row in rows):
                raise ValueError("已有同名方案，请使用其他名称")
            if previous is None and len(rows) >= 20:
                raise ValueError("最多保留 20 个启用的自定义方案")
            if previous and previous["archived"]:
                raise ValueError("该方案已停用，请新建方案")
            revision = int(previous["revision"]) if previous else 1
            if previous and semantic_hash(json.loads(previous["config_json"])) != semantic_hash(config):
                revision += 1
            scheme_id = scheme_id or f"custom_{uuid.uuid4().hex}"
            connection.execute(
                """INSERT INTO recall_schemes(id, name, config_json, revision) VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET name = excluded.name, config_json = excluded.config_json,
                revision = excluded.revision, updated_at = CURRENT_TIMESTAMP""",
                (scheme_id, config["name"], json.dumps(config, ensure_ascii=False), revision),
            )
        return self.get_recall_scheme(scheme_id)

    def archive_recall_scheme(self, scheme_id: str) -> None:
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE recall_schemes SET archived = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (scheme_id,),
            )
            if not cursor.rowcount:
                raise ValueError("自定义召回方案不存在")

    def create_experiment(
        self,
        experiment_id: str,
        video_id: int,
        name: str,
        strategy: str,
        analysis_mode: str,
        options_json: str = "{}",
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO video_experiments(
                    id, video_id, name, strategy, analysis_mode, options_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (experiment_id, video_id, name.strip() or experiment_id, strategy, analysis_mode, options_json),
            )

    def get_experiment(self, experiment_id: str) -> sqlite3.Row | None:
        with self.connect() as connection:
            return connection.execute(
                "SELECT * FROM video_experiments WHERE id = ?", (experiment_id,)
            ).fetchone()

    def finalize_early_experiment(self, experiment_id: str, snapshot: dict) -> None:
        """Bind a production prefetch run to the completed transcript before validation."""
        metadata = {key: value for key, value in snapshot.items() if key != "transcript"}
        with self.connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO llm_transcript_snapshots(hash, payload_json) VALUES (?, ?)",
                (snapshot["transcript_hash"], json.dumps(snapshot["transcript"], ensure_ascii=False)),
            )
            cursor = connection.execute(
                """
                UPDATE video_experiments SET options_json = ?, status = 'queued'
                WHERE id = ? AND video_id = ? AND status = 'prefetching'
                """,
                (json.dumps(metadata, ensure_ascii=False), experiment_id, snapshot["video_id"]),
            )
            if cursor.rowcount != 1:
                raise ValueError("Early extraction run is no longer available")

    def save_transcript_snapshot(self, digest: str, payload: dict) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO llm_transcript_snapshots(hash, payload_json) VALUES (?, ?)",
                (digest, json.dumps(payload, ensure_ascii=False)),
            )

    def get_transcript_snapshot(self, digest: str) -> dict | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT payload_json FROM llm_transcript_snapshots WHERE hash = ?", (digest,),
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def save_experiment_call(self, experiment_id: str, payload: dict) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO llm_experiment_calls(
                    id, experiment_id, chunk_id, stage, parent_call_id, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    chunk_id = excluded.chunk_id, stage = excluded.stage,
                    parent_call_id = excluded.parent_call_id, payload_json = excluded.payload_json
                """,
                (
                    payload["call_id"], experiment_id, payload["chunk_id"], payload["stage"],
                    payload.get("parent_call_id"), json.dumps(payload, ensure_ascii=False),
                ),
            )

    def list_experiment_calls(self, experiment_id: str) -> list[dict]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT payload_json FROM llm_experiment_calls WHERE experiment_id = ? ORDER BY rowid",
                (experiment_id,),
            ).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def save_experiment_step(self, experiment_id: str, step_id: str, payload: dict) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO llm_experiment_steps(experiment_id, step_id, payload_json)
                VALUES (?, ?, ?)
                ON CONFLICT(experiment_id, step_id) DO UPDATE SET payload_json = excluded.payload_json
                """,
                (experiment_id, step_id, json.dumps(payload, ensure_ascii=False)),
            )

    def list_experiment_steps(self, experiment_id: str) -> list[dict]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT payload_json FROM llm_experiment_steps WHERE experiment_id = ? ORDER BY rowid",
                (experiment_id,),
            ).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def save_experiment_results(self, experiment_id: str, payload: dict) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO llm_experiment_results(experiment_id, payload_json) VALUES (?, ?)
                """,
                (experiment_id, json.dumps(payload, ensure_ascii=False)),
            )

    def get_experiment_results(self, experiment_id: str) -> dict | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT payload_json FROM llm_experiment_results WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def list_experiments(self, video_id: int) -> list[sqlite3.Row]:
        with self.connect() as connection:
            return connection.execute(
                "SELECT * FROM video_experiments WHERE video_id = ? ORDER BY created_at, id",
                (video_id,),
            ).fetchall()

    def update_experiment(
        self,
        experiment_id: str,
        *,
        status: str | None = None,
        candidate_count: int | None = None,
        error_message: str | None = None,
    ) -> None:
        fields: list[str] = []
        values: list[object] = []
        if status is not None:
            fields.append("status = ?")
            values.append(status)
        if candidate_count is not None:
            fields.append("candidate_count = ?")
            values.append(int(candidate_count))
        if error_message is not None:
            fields.append("error_message = ?")
            values.append(error_message)
        if not fields:
            return
        fields.append("updated_at = CURRENT_TIMESTAMP")
        values.append(experiment_id)
        with self.connect() as connection:
            connection.execute(
                f"UPDATE video_experiments SET {', '.join(fields)} WHERE id = ?",
                values,
            )

    def set_analysis_run(self, video_id: int, analysis_mode: str, status: str, candidate_count: int = 0) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO video_analysis_runs(video_id, analysis_mode, status, candidate_count, updated_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(video_id, analysis_mode) DO UPDATE SET
                    status = excluded.status,
                    candidate_count = excluded.candidate_count,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (video_id, analysis_mode, status, candidate_count),
            )

    def confirm_analysis_revision(self, video_id: int, mode: str, signature: str, revision: int) -> None:
        with self.connect() as connection:
            connection.execute(
                """UPDATE video_analysis_runs SET scheme_revision = ?, updated_at = CURRENT_TIMESTAMP
                WHERE video_id = ? AND analysis_mode = ? AND status = 'completed' AND analysis_signature = ?""",
                (revision, video_id, mode, signature),
            )

    def publish_exam_results(
        self, video_id: int, mode: str, results: list[dict], signature: str, run_id: str, *, scheme_revision: int = 0,
    ) -> None:
        """Promote a complete run atomically, retaining matching user review decisions."""
        with self.connect() as connection:
            old = connection.execute(
                "SELECT * FROM video_markers WHERE video_id = ? AND analysis_mode = ?",
                (video_id, mode),
            ).fetchall()
            by_key = {(row["start_ms"], row["end_ms"], row["title"]): row for row in old
                      if not row["trigger_phrase"].startswith("MANUAL-question:")}
            synced_by_anchor = {(row["start_ms"], row["end_ms"], row["trigger_phrase"]): row
                                for row in old if row["sync_id"]}
            retained = set()
            for item in results:
                start, end, title = item["start_ms"], item["end_ms"], item["title"].strip()
                if end <= start or not title:
                    raise ValueError("Invalid production marker")
                # Different knowledge objects can share the same timestamp and signal.
                trigger = f"AI-{item['signal_type']}:{hashlib.sha256(title.encode('utf-8')).hexdigest()[:16]}"
                existing = synced_by_anchor.get((start, end, trigger)) or by_key.get((start, end, title))
                values = (
                    title, item["reason"], item["source_quote"], trigger,
                )
                if existing:
                    retained.add(existing["id"])
                    if not existing["sync_id"]:
                        connection.execute(
                            "UPDATE video_markers SET title = ?, note = ?, source_quote = ?, trigger_phrase = ? WHERE id = ?",
                            (*values, existing["id"]),
                        )
                else:
                    cursor = connection.execute(
                        """INSERT INTO video_markers(
                            video_id, start_ms, end_ms, title, note, source_quote,
                            trigger_phrase, confidence, analysis_mode
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1.0, ?)""",
                        (video_id, start, end, *values, mode),
                    )
                    retained.add(cursor.lastrowid)
            for row in old:
                if (
                    row["id"] not in retained and row["review_status"] != "excluded"
                    and row["user_start_ms"] is None
                    and row["importance"] == "standard"
                    and row["question_emphasis_override"] is None
                    and row["trigger_phrase"].startswith("AI-")
                ):
                    # Recheck user edits made after the analysis snapshot.
                    connection.execute(
                        "DELETE FROM video_markers WHERE id = ? AND user_start_ms IS NULL AND importance = 'standard' "
                        "AND sync_id = '' AND question_emphasis_override IS NULL "
                        "AND NOT EXISTS (SELECT 1 FROM question_visuals q WHERE q.marker_id=video_markers.id "
                        "AND (json_extract(q.payload_json, '$.binding') IS NOT NULL "
                        "OR json_extract(q.payload_json, '$.binding_mode') = 'manual'))",
                        (row["id"],),
                    )
            connection.execute(
                """INSERT INTO video_analysis_runs(
                    video_id, analysis_mode, status, candidate_count, analysis_signature, experiment_id, scheme_revision
                ) VALUES (?, ?, 'completed', ?, ?, ?, ?)
                ON CONFLICT(video_id, analysis_mode) DO UPDATE SET
                    status = 'completed', candidate_count = excluded.candidate_count,
                    analysis_signature = excluded.analysis_signature,
                    experiment_id = excluded.experiment_id, scheme_revision = excluded.scheme_revision,
                    updated_at = CURRENT_TIMESTAMP""",
                (video_id, mode, len(results), signature, run_id, scheme_revision),
            )

    def record_transcription_metrics(self, video_id: int, elapsed_seconds: float) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO video_processing_metrics(video_id, transcription_seconds, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(video_id) DO UPDATE SET
                    transcription_seconds = excluded.transcription_seconds,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (video_id, max(0.0, float(elapsed_seconds))),
            )

    def record_ai_metrics(self, video_id: int, elapsed_seconds: float, chunk_count: int) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO video_processing_metrics(video_id, ai_seconds, ai_chunks, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(video_id) DO UPDATE SET
                    ai_seconds = excluded.ai_seconds,
                    ai_chunks = excluded.ai_chunks,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (video_id, max(0.0, float(elapsed_seconds)), max(0, int(chunk_count))),
            )

    def list_processing_metrics(self) -> list[sqlite3.Row]:
        with self.connect() as connection:
            return connection.execute(
                """
                SELECT v.id, v.duration_ms, v.status,
                    COALESCE(m.transcription_seconds, 0) AS transcription_seconds,
                    COALESCE(m.ai_seconds, 0) AS ai_seconds,
                    COALESCE(m.ai_chunks, 0) AS ai_chunks
                FROM videos v LEFT JOIN video_processing_metrics m ON m.video_id = v.id
                ORDER BY v.id
                """
            ).fetchall()

    def mark_interrupted_video_failed(self, video_id: int) -> bool:
        """Release a video only after the user confirms its processing task was interrupted."""
        with self.connect() as connection:
            video = connection.execute("SELECT status FROM videos WHERE id = ?", (video_id,)).fetchone()
            if not video or video["status"] != "processing":
                return False
            connection.execute("UPDATE videos SET status = 'failed' WHERE id = ?", (video_id,))
            connection.execute(
                "UPDATE video_analysis_runs SET status = 'failed', updated_at = CURRENT_TIMESTAMP "
                "WHERE video_id = ? AND status = 'processing'",
                (video_id,),
            )
            return True

    def delete_marker(self, marker_id: int) -> None:
        with self.connect() as connection:
            connection.execute("UPDATE video_markers SET review_status='excluded' WHERE id=? AND sync_id!=''", (marker_id,))
            connection.execute("DELETE FROM video_markers WHERE id=? AND sync_id=''", (marker_id,))

    def create_job(self, job_id: str, job_type: str, video_id: int | None = None) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO processing_jobs(id, video_id, job_type, status, stage, progress, message)
                VALUES (?, ?, ?, 'queued', 'queued', 0, '')
                """,
                (job_id, video_id, job_type),
            )

    def get_job(self, job_id: str) -> sqlite3.Row | None:
        with self.connect() as connection:
            return connection.execute(
                "SELECT j.*, COALESCE(NULLIF(v.display_name, ''), v.filename) AS video_name "
                "FROM processing_jobs j LEFT JOIN videos v ON v.id = j.video_id "
                "WHERE j.id = ?", (job_id,)
            ).fetchone()

    def list_recent_jobs(self, limit: int = 20) -> list[sqlite3.Row]:
        with self.connect() as connection:
            return connection.execute(
                """
                SELECT j.*, COALESCE(NULLIF(v.display_name, ''), v.filename) AS video_name
                FROM processing_jobs j LEFT JOIN videos v ON v.id = j.video_id
                ORDER BY CASE WHEN j.status IN ('queued', 'running') THEN 0 ELSE 1 END,
                    COALESCE(julianday(j.finished_at), julianday(j.started_at),
                             julianday(j.created_at), 0) DESC,
                    j.rowid DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

    def latest_batch_job(self) -> sqlite3.Row | None:
        with self.connect() as connection:
            return connection.execute(
                "SELECT * FROM processing_jobs WHERE job_type = 'batch_video_process' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1"
            ).fetchone()

    def update_job(
        self,
        job_id: str,
        *,
        status: str | None = None,
        stage: str | None = None,
        progress: float | None = None,
        message: str | None = None,
        error_message: str | None = None,
        started_at: str | None = None,
        finished_at: str | None = None,
        request_json: str | None = None,
        resource_json: str | None = None,
        preparation_json: str | None = None,
        cleanup_json: str | None = None,
    ) -> None:
        fields: list[str] = []
        values: list[object] = []
        for name, value in (
            ("status", status),
            ("stage", stage),
            ("progress", progress),
            ("message", message),
            ("error_message", error_message),
            ("started_at", started_at),
            ("finished_at", finished_at),
            ("request_json", request_json),
            ("resource_json", resource_json),
            ("preparation_json", preparation_json),
            ("cleanup_json", cleanup_json),
        ):
            if value is not None:
                fields.append(f"{name} = ?")
                values.append(value)
        if not fields:
            return
        values.append(job_id)
        with self.connect() as connection:
            connection.execute(
                f"UPDATE processing_jobs SET {', '.join(fields)} WHERE id = ?", values
            )

    def list_active_jobs(self) -> list[sqlite3.Row]:
        with self.connect() as connection:
            return connection.execute(
                "SELECT * FROM processing_jobs WHERE status IN ('queued', 'running') ORDER BY created_at, id"
            ).fetchall()

    def list_paused_jobs(self) -> list[sqlite3.Row]:
        with self.connect() as connection:
            return connection.execute(
                "SELECT * FROM processing_jobs WHERE status = 'resource_paused' ORDER BY created_at DESC, id DESC"
            ).fetchall()

    def mark_jobs_interrupted(self) -> int:
        with self.connect() as connection:
            for alignment in connection.execute(
                "SELECT id, request_json FROM processing_jobs WHERE job_type = 'secondary_view_align' "
                "AND status IN ('queued', 'running')"
            ).fetchall():
                try:
                    result = json.loads(alignment["request_json"] or "{}").get("alignment", {}).get("result", {})
                except (ValueError, AttributeError):
                    continue
                if result.get("outcome") == "applied":
                    connection.execute(
                        "UPDATE processing_jobs SET status = 'completed', stage = 'completed', progress = 1, "
                        "message = '已自动对齐，可撤销', finished_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (alignment["id"],),
                    )
            rows = connection.execute(
                "SELECT video_id FROM processing_jobs WHERE status IN ('queued', 'running') "
                "AND video_id IS NOT NULL AND job_type != 'secondary_view_align'"
            ).fetchall()
            batch_rows = connection.execute(
                "SELECT id, job_type, request_json FROM processing_jobs "
                "WHERE status IN ('queued', 'running') AND video_id IS NULL"
            ).fetchall()
            batch_ids = []
            for row in batch_rows:
                try:
                    request = json.loads(row["request_json"] or "{}")
                    batch_ids.extend(int(item[0]) for item in request.get("items", []))
                    batch_ids.extend(
                        int(entry["video_id"]) for entry in request.get("entries", []) if entry.get("video_id")
                    )
                    if row["job_type"] in {"course_transcribe", "course_sequence"}:
                        for entry in request.get("entries", []):
                            if entry.get("status") == "running":
                                entry["status"] = "pending"
                            for step in entry.get("steps", []):
                                if step["status"] == "running":
                                    step["status"] = "pending"
                        connection.execute(
                            "UPDATE processing_jobs SET request_json = ? WHERE id = ?",
                            (json.dumps(request, ensure_ascii=False), row["id"]),
                        )
                except (ValueError, TypeError, KeyError, IndexError):
                    continue
            cursor = connection.execute(
                """
                UPDATE processing_jobs
                SET status = 'interrupted', stage = 'interrupted',
                    message = '应用重启，任务已中断',
                    finished_at = CURRENT_TIMESTAMP
                WHERE status IN ('queued', 'running')
                """
            )
            for row in rows:
                connection.execute(
                    "UPDATE videos SET status = 'failed' WHERE id = ? AND status = 'processing'",
                    (int(row["video_id"]),),
                )
            for video_id in batch_ids:
                connection.execute(
                    "UPDATE videos SET status = 'failed' WHERE id = ? AND status = 'processing'",
                    (video_id,),
                )
            return cursor.rowcount
