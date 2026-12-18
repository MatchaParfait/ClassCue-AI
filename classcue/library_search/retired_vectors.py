"""Recognize retired ClassCue vector artifacts without guessing installation ownership.

Legacy model paths are only reported. Only explicitly approved, known derived
SQLite indexes can be removed. No cleanup is run at startup.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import stat


JOB_TYPES = ("semantic_prepare", "semantic_index", "semantic_setup", "semantic_cleanup")
MODEL = "qwen3-embedding-0.6b"
TABLES = {
    "semantic_videos": (
        "CREATE TABLE semantic_videos ("
        "video_id INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,"
        "source_version TEXT NOT NULL,model_version TEXT NOT NULL,chunk_count INTEGER NOT NULL,"
        "updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"),
    "semantic_chunks": (
        "CREATE TABLE semantic_chunks ("
        "id INTEGER PRIMARY KEY,video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,"
        "ordinal INTEGER NOT NULL,start_ms INTEGER NOT NULL,end_ms INTEGER NOT NULL,"
        "text TEXT NOT NULL,references_json TEXT NOT NULL,vector BLOB NOT NULL,"
        "UNIQUE(video_id,ordinal))"),
}
TRIGGERS = {
    f"semantic_subtitle_{suffix}": (
        f"CREATE TRIGGER semantic_subtitle_{suffix} AFTER {event} "
        f"ON video_transcript_segments BEGIN DELETE FROM semantic_chunks WHERE video_id={identity};"
        f"DELETE FROM semantic_videos WHERE video_id={identity}; END")
    for suffix, event, identity in (
        ("insert", "INSERT", "new.video_id"), ("delete", "DELETE", "old.video_id"),
        ("update", "UPDATE OF text,start_ms,end_ms,segment_id", "old.video_id"),
    )
}
TRIGGERS["semantic_subtitle_reassign"] = (
    "CREATE TRIGGER semantic_subtitle_reassign AFTER UPDATE OF video_id "
    "ON video_transcript_segments BEGIN "
    "DELETE FROM semantic_chunks WHERE video_id IN (old.video_id,new.video_id);"
    "DELETE FROM semantic_videos WHERE video_id IN (old.video_id,new.video_id); END")
SCHEMA = {**TABLES, **TRIGGERS, "sqlite_autoindex_semantic_chunks_1": None}
REFERENCES = re.compile(r"\b(?:semantic_chunks|semantic_videos)\b", re.I)


def interrupt_retired_jobs(db):
    """Keep historical records; don't send synthetic analysis entries into recovery."""
    return db.execute(
        "UPDATE processing_jobs SET status='interrupted', stage='interrupted', "
        "message='向量检索已退役；原字幕与学习记录不受影响', finished_at=CURRENT_TIMESTAMP "
        "WHERE job_type IN (?, ?, ?, ?) AND status IN ('queued','running','resource_paused','awaiting_api')",
        JOB_TYPES,
    ).rowcount


def _sql_key(sql):
    return "".join(sql.lower().split()) if sql is not None else None


def index_inventory(db, *, count):
    rows = db.execute("SELECT name, sql FROM sqlite_schema").fetchall()
    existing = {name: _sql_key(sql) for name, sql in rows if name in SCHEMA}
    if not existing:
        return {"state": "absent", "chunks": 0, "payload_bytes": 0}
    if (existing != {name: _sql_key(sql) for name, sql in SCHEMA.items()}
            or any(name not in SCHEMA and sql and REFERENCES.search(sql) for name, sql in rows)):
        return {"state": "skipped", "reason": "索引结构或引用与应用已知版本不同，数据库未改动。"}
    if not count:
        return {"state": "owned"}
    chunks, size = db.execute(
        "SELECT COUNT(*), COALESCE(SUM(length(vector) + length(CAST(text AS BLOB)) "
        "+ length(CAST(references_json AS BLOB))), 0) FROM semantic_chunks"
    ).fetchone()
    return {"state": "owned", "chunks": chunks, "payload_bytes": size}


def database_identity(path):
    path = Path(path).absolute()
    _directory(path.parent)
    info = _check(path, directory=False)
    return (info.st_dev, info.st_ino)


def remove_index(store, expected, *, identity=None):
    if identity is not None and identity != database_identity(store.path):
        raise ValueError("数据库文件已变化，请重新检查。")
    with store.connect() as db:
        db.execute("PRAGMA busy_timeout=1500")
        db.execute("BEGIN IMMEDIATE")
        if identity is not None and identity != database_identity(store.path):
            raise ValueError("数据库文件已变化，请重新检查。")
        found = index_inventory(db, count=True)
        if found == {"state": "absent", "chunks": 0, "payload_bytes": 0}:
            return 0
        if expected != found or found["state"] != "owned":
            raise ValueError("索引内容或视频库已改变，没有移除索引，请重新检查。")
        for trigger in TRIGGERS:
            db.execute(f"DROP TRIGGER {trigger}")
        for table in ("semantic_chunks", "semantic_videos"):
            db.execute(f"DROP TABLE {table}")
        # SQLite reuses the freed pages. Do not rewrite the active database.
        return found["chunks"]


def _check(path, *, directory):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("目录或文件使用符号链接／目录联接，已跳过。")
    if directory and not stat.S_ISDIR(info.st_mode):
        raise ValueError("旧资源路径不是目录，已跳过。")
    if not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
        raise ValueError("旧资源是共享硬链接或非普通文件，已跳过。")
    return info


def _directory(path):
    # Check parents as well: a regular file can live through a redirected parent.
    if path.absolute() != path or path.resolve() != path:
        raise ValueError("资源路径经过重定向，已跳过。")
    for parent in (*reversed(path.parents), path):
        _check(parent, directory=True)
    return _check(path, directory=True)


def _model_paths(root):
    parent = root / "models" / "embeddings"
    retired = f".classcue-retired-{MODEL}"
    return parent / MODEL, parent / retired, parent / f"{retired}.json"


def model_inventory(root):
    source, _, _ = _model_paths(root)
    if not os.path.lexists(source):
        return {"state": "absent", "path": str(source)}
    # A legacy ready.json proves which files were downloaded, not which
    # installations depend on this directory. Another copy can be configured
    # to use even this instance's default model root.
    return {
        "state": "skipped",
        "path": str(source),
        "reason": "旧模型未记录独占归属，可能被其他 ClassCue 副本共用；只列出路径，不移动或删除。",
    }


def other_paths(root):
    runtime = root / ".runtime"
    environments = ("semantic-search", "semantic-search-cpu", "semantic-search-cuda")
    paths = [
        runtime / f"{name}{suffix}"
        for name in environments
        for suffix in ("", ".previous", ".incomplete")
    ]
    for stem in ("semantic-search-selection", "semantic-search-legacy-device"):
        paths.extend((runtime / f"{stem}.json", runtime / f"{stem}.tmp"))
    for device in ("cpu", "cuda"):
        cache = runtime / "install-cache" / f"semantic-search-{device}"
        paths.extend((cache, cache.with_suffix(".owner")))
    reason = "旧检索环境或安装残留未记录独占归属；只列出路径，不移动或删除。"
    result = [{"path": str(path), "reason": reason} for path in paths if os.path.lexists(path)]
    # A pre-release build could have isolated a model or stopped midway
    # through deleting it. Its journal also does not bind an installation.
    _, staged, journal = _model_paths(root)
    result.extend(
        {"path": str(path), "reason": "早期版本的模型暂存或中断记录；原样保留，不会自动恢复或继续删除。"}
        for path in (staged, journal) if os.path.lexists(path)
    )
    return result
