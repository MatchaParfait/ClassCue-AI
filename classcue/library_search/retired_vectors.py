"""Compatibility and explicitly requested disposal of retired vector artifacts.

Never called to remove files at startup. No inference, dependencies or model download.
"""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

from filelock import FileLock

JOB_TYPES = ("semantic_prepare", "semantic_index", "semantic_setup", "semantic_cleanup")
MODEL = "qwen3-embedding-0.6b"
FILES = {"config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json",
         "vocab.json", "merges.txt", "special_tokens_map.json"}
REQUIRED = {"config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json"}
OWNER = "classcue-retired-embedding-v1"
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


def _paths(root):
    parent = root / "models" / "embeddings"
    return parent / MODEL, parent / f".classcue-retired-{MODEL}", parent / f".classcue-retired-{MODEL}.json"


def _exists(path):
    return os.path.lexists(path)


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


def _identity(path):
    info = _check(path, directory=False)
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def _read_marker(path):
    identity = _identity(path)
    if identity[2] > 16 * 1024:
        raise ValueError("旧文件清单超出预期，已跳过。")
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if identity != _identity(path) or not isinstance(value, dict):
        raise ValueError("旧文件清单无效或已变化，已跳过。")
    return value


def _model_manifest(path):
    info = _directory(path)
    marker = _read_marker(path / "ready.json")
    requested, fingerprint = marker.get("files"), marker.get("fingerprint")
    if (not isinstance(requested, dict) or not REQUIRED <= requested.keys() <= FILES
            or any(type(n) is not int or n <= 0 for n in requested.values())
            or not isinstance(fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", fingerprint)):
        raise ValueError("未找到可验证的原版下载清单，已保留目录。")
    files = _entries(path, {*requested, "ready.json"})
    digests = {}
    for name, length in requested.items():
        if files[name][0] != info.st_dev or files[name][2] != length:
            raise ValueError("文件大小或所在磁盘与原版清单不符，已保留目录。")
        with (path / name).open("rb") as stream:
            digests[name] = file_digest(stream, "sha256").hexdigest()
        if files[name] != _identity(path / name):
            raise ValueError("扫描期间旧模型文件已变化，已保留目录。")
    if sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest() != fingerprint:
        raise ValueError("文件校验值与原版下载清单不符，已保留目录。")
    if files != _entries(path, set(files)):
        raise ValueError("扫描期间旧模型目录已变化，已保留目录。")
    return files


def _entries(path, allowed, *, subset=False):
    root = _directory(path)
    names = {entry.name for entry in path.iterdir()}
    if not names <= allowed or (not subset and names != allowed):
        raise ValueError("目录包含未知文件，或原有文件缺失，已保留目录。")
    files = {name: _identity(path / name) for name in sorted(names)}
    if any(value[0] != root.st_dev for value in files.values()):
        raise ValueError("发现跨磁盘挂载的旧资源，已保留目录。")
    return files


def _journal(path):
    value = _read_marker(path)
    files, phase = value.get("files"), value.get("phase")
    if (value.get("owner") != OWNER or phase not in {"isolating", "purging"} or not isinstance(files, dict)
            or "ready.json" not in files or not REQUIRED <= files.keys() <= FILES | {"ready.json"}
            or any(not isinstance(i, list) or len(i) != 4 or any(type(n) is not int or n < 0 for n in i)
                   for i in files.values())):
        raise ValueError("清理暂存清单无效，未触碰原文件。")
    return files, phase


def model_inventory(root, *, verify):
    source, staged, journal = _paths(root)
    if not any(_exists(p) for p in (source, staged, journal)):
        return {"state": "absent", "path": str(source)}, {}
    if not verify:
        return {"state": "present", "path": str(source)}, {}
    try:
        _directory(source.parent)
        if _exists(journal):
            files, phase = _journal(journal)
            path = staged if _exists(staged) or phase == "purging" else source
            # No staged directory after final rmdir but before journal unlink is valid.
            if path == staged and phase == "purging" and not _exists(staged):
                if _exists(source):
                    raise ValueError("模型原目录在清理途中被重新创建，原目录已保留。")
                remaining = {}
            else:
                remaining = _entries(path, set(files), subset=phase == "purging")
                if any(files[name] != identity for name, identity in remaining.items()):
                    raise ValueError("暂存文件发生变化，未触碰原文件。")
            state = "partial" if phase == "purging" else "isolated" if path == staged else "owned"
            return {"state": state, "path": str(path), "source_path": str(source),
                    "can_restore": state == "isolated" and not _exists(source),
                    "files": sorted(remaining), "bytes": sum(i[2] for i in remaining.values())}, files
        if _exists(staged):
            raise ValueError("存在无应用清单的暂存目录，未触碰原文件。")
        files = _model_manifest(source)
        # Renaming a mount point cannot be relied upon for an atomic isolate.
        if source.lstat().st_dev != source.parent.lstat().st_dev or os.path.ismount(source):
            raise ValueError("旧模型位于独立挂载点，未触碰原文件。")
        return {"state": "owned", "path": str(source), "files": sorted(files),
                "bytes": sum(i[2] for i in files.values())}, files
    except (OSError, ValueError) as error:
        reason = str(error) if isinstance(error, ValueError) and not isinstance(error, json.JSONDecodeError) else (
            "无法核对原版模型的文件清单，请检查权限。没有移除模型。")
        return {"state": "skipped", "path": str(source), "reason": reason}, {}


def other_paths(root):
    runtime = root / ".runtime"
    paths = [runtime / name for name in ("semantic-search", "semantic-search-cpu", "semantic-search-cuda",
                                         "semantic-search-selection.json", "semantic-search-legacy-device.json")]
    paths.extend(runtime / "install-cache" / f"semantic-search-{device}" for device in ("cpu", "cuda"))
    return [{"path": str(path), "reason": "不能逐文件证明归本应用独占，可能包含手工文件或共享依赖，已保留。"}
            for path in paths if _exists(path)]


def _record(journal, files, phase):
    _directory(journal.parent)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=journal.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({"owner": OWNER, "phase": phase, "files": files}, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(journal)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@contextmanager
def _locked_model_root(root):
    _directory(root)
    runtime = root / ".runtime"
    runtime.mkdir(exist_ok=True)
    _directory(runtime)
    path = runtime / "semantic-search-setup.lock"
    if _exists(path):
        _identity(path)
    with FileLock(str(path), timeout=0):
        yield


def _unlink(path, expected):
    # No recursive deletion. Anchor POSIX operations in the validated directory.
    parent = _directory(path.parent)
    if os.stat in os.supports_dir_fd and os.unlink in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW"):
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            current = os.fstat(fd)
            info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
            if ((parent.st_dev, parent.st_ino) != (current.st_dev, current.st_ino)
                    or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or expected != [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]):
                raise ValueError("清理目标已变化。已停止移除，剩余文件保留。")
            os.unlink(path.name, dir_fd=fd)
        finally:
            os.close(fd)
    else:
        if expected != _identity(path):
            raise ValueError("清理目标已变化。已停止移除，剩余文件保留。")
        _directory(path.parent)
        path.unlink()


def act_on_model(root, expected, expected_files, action):
    if not expected_files:
        return 0
    source, staged, journal = _paths(root)
    with _locked_model_root(root):
        if _exists(journal):
            files, phase = _journal(journal)
            if files != expected_files:
                raise ValueError("暂存内容已改变，请重新检查。")
        else:
            files, phase = expected_files, None
        located = staged if _exists(staged) else source
        if (expected["path"] != str(located)
                and not (expected["state"] == "partial" and not _exists(source) and not _exists(staged))):
            raise ValueError("旧模型位置已改变，请重新检查。")
        if action == "restore":
            if phase != "isolating" or located != staged or _exists(source):
                raise ValueError("原位置已存在或已开始永久删除，不能还原。")
            if _entries(staged, set(files)) != files:
                raise ValueError("暂存内容已改变，未还原。")
            staged.rename(source)
            _unlink(journal, _identity(journal))
            return 0
        if phase is None or located == source and phase == "isolating":
            if _exists(staged) or _entries(source, set(files)) != files:
                raise ValueError("扫描后旧模型文件已改变，请重新检查。")
            _record(journal, files, "isolating")
            source.rename(staged)
            phase = "isolating"
        if action == "isolate":
            if phase != "isolating":
                raise ValueError("已开始永久删除，不能重新隔离。")
            return 0
        if phase != "purging":
            _record(journal, files, "purging")
        found = _entries(staged, set(files), subset=True) if _exists(staged) else {}
        if any(files[name] != info for name, info in found.items()):
            raise ValueError("暂存内容已改变，剩余文件已保留。")
        released = 0
        for name, info in found.items():
            _unlink(staged / name, info)
            released += info[2]
        if _exists(staged):
            _directory(staged)
            staged.rmdir()
        _unlink(journal, _identity(journal))
        return released
