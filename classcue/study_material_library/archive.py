"""Export a read-only snapshot of retired study documents and their evidence.
只读导出已退役的学习资料、原件与题目证据。
"""

from __future__ import annotations

from contextlib import closing
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile


DOCUMENT_ID = re.compile(r"[a-f0-9]{32}")
ORIGINAL_FILE = re.compile(r"original\.(?:pdf|md|markdown|jpg|jpeg|png|webp)")
ATTACHMENT_FILE = re.compile(r"[a-f0-9]{32}\.png")
READING_FIELDS = ("page", "scroll_top", "zoom", "question_id", "left_open", "right_open")
BLOCK_FIELDS = ("kind", "page", "width", "height", "label", "supplement", "text",
                "line_start", "line_end", "has_missing_images", "image_labels")
REGION_FIELDS = ("bbox", "start", "end", "selection_group")


def _selected_json(raw: str, fields: tuple[str, ...]) -> dict:
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("旧资料的索引记录格式无效")
    return {field: value[field] for field in fields if field in value}


def _snapshot(db: sqlite3.Connection) -> tuple[list[dict], list[dict]]:
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
    if "study_documents" not in tables:
        return [], []

    columns = {row[1] for row in db.execute("PRAGMA table_info(study_documents)")}
    course_id = "course_id" if "course_id" in columns else "NULL AS course_id"
    documents = [dict(row) for row in db.execute(f"""
        SELECT id, name, format, resource, sha256, state, page_count, reading_json,
               deleted, created_at, {course_id}
        FROM study_documents ORDER BY created_at, id
    """)]
    if not documents:
        return [], []

    issues = []
    archive_tables = {"study_document_blocks", "study_questions", "study_question_regions"}
    for name in sorted(archive_tables - tables):
        issues.append({"reason": "missing_table", "table": name})
    courses = {}
    if "study_courses" in tables and "course_id" in columns:
        courses = {row["id"]: row["name"] for row in db.execute("""
            SELECT id, name FROM study_courses
            WHERE id IN (SELECT course_id FROM study_documents)
        """)}

    for document in documents:
        document_id = document["id"]
        document["assignment"] = "assigned" if document["course_id"] is not None else "unassigned"
        document["course_name"] = courses.get(document["course_id"])
        document["deleted"] = bool(document["deleted"])
        document["reading"] = _selected_json(document.pop("reading_json"), READING_FIELDS)
        document["blocks"] = []
        document["questions"] = []
        if "study_document_blocks" in tables:
            for row in db.execute("""
                SELECT id, ordinal, payload FROM study_document_blocks
                WHERE document_id=? ORDER BY ordinal, id
            """, (document_id,)):
                payload = _selected_json(row["payload"], (*BLOCK_FIELDS, "image"))
                document["blocks"].append({"id": row["id"], "ordinal": row["ordinal"], **payload})
        if "study_questions" in tables:
            for row in db.execute("""
                SELECT id, title, number, version, deleted, created_at, updated_at
                FROM study_questions WHERE document_id=? ORDER BY created_at, id
            """, (document_id,)):
                question = dict(row)
                question["deleted"] = bool(question["deleted"])
                question["regions"] = []
                if "study_question_regions" in tables:
                    for region in db.execute("""
                        SELECT ordinal, block_id, payload FROM study_question_regions
                        WHERE question_id=? ORDER BY ordinal
                    """, (question["id"],)):
                        payload = _selected_json(region["payload"], REGION_FIELDS)
                        question["regions"].append({"ordinal": region["ordinal"],
                                                    "block_id": region["block_id"], **payload})
                document["questions"].append(question)
    return documents, issues


def _resource_parts(document_id: str, name: object, role: str) -> list[str] | None:
    if not isinstance(name, str) or not isinstance(document_id, str) or not DOCUMENT_ID.fullmatch(document_id):
        return None
    parts = name.split("/")
    if parts[0] != document_id:
        return None
    if role == "original" and len(parts) == 2 and ORIGINAL_FILE.fullmatch(parts[1]):
        return parts
    if role == "page" and parts == [document_id, "page.png"]:
        return parts
    if role == "attachment" and len(parts) == 3 and parts[1] == "attachments" and ATTACHMENT_FILE.fullmatch(parts[2]):
        return parts
    return None


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _file_info(root: Path, parts: list[str]) -> tuple[Path, os.stat_result]:
    path = root
    for part in ("", *parts):
        path /= part
        info = path.lstat()
        if _is_link(info):
            raise ValueError("资源路径经过链接")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("资源不是普通文件")
    return path, info


def _same_file(first: os.stat_result, second: os.stat_result) -> bool:
    return (first.st_size, first.st_mtime_ns) == (second.st_size, second.st_mtime_ns) and os.path.samestat(
        first, second
    )


def _write_resource(archive: ZipFile, root: Path, document_id: str, name: object, role: str,
                    *, expected_digest: str | None = None) -> tuple[str | None, str | None]:
    parts = _resource_parts(document_id, name, role)
    if parts is None:
        return None, "unsafe_resource"
    try:
        path, info = _file_info(root, parts)
        source = path.open("rb")
    except FileNotFoundError:
        return None, "missing_resource"
    except (NotADirectoryError, ValueError):
        return None, "unsafe_resource"
    except OSError:
        return None, "unreadable_resource"
    archive_path = "resources/" + "/".join(parts)
    with source:
        if not _same_file(info, os.fstat(source.fileno())):
            raise OSError("资料文件在导出期间发生变化，请重试")
        if expected_digest is not None:
            if file_digest(source, "sha256").hexdigest() != expected_digest:
                return None, "sha256_mismatch"
            source.seek(0)
        with archive.open(archive_path, "w", force_zip64=True) as output:
            shutil.copyfileobj(source, output, length=1024 * 1024)
        if not _same_file(info, os.fstat(source.fileno())) or not _same_file(info, _file_info(root, parts)[1]):
            raise OSError("资料文件在导出期间发生变化，请重试")
    return archive_path, None


def _write_archive(output: ZipFile, root: Path, documents: list[dict], issues: list[dict]) -> dict[str, int]:
    count = 0
    for document in documents:
        document_id = document["id"]
        path, issue = _write_resource(output, root, document_id, document.pop("resource"), "original",
                                      expected_digest=document["sha256"])
        document["archive_path"] = path
        count += path is not None
        if issue:
            issues.append({"document_id": document_id, "role": "original", "reason": issue})
        seen: dict[tuple[str, str], tuple[str | None, str | None]] = {}
        for block in document["blocks"]:
            if block.get("kind") != "image":
                block.pop("image", None)
                continue
            relative = block.pop("image", None)
            role = "attachment" if block.get("supplement") else "page"
            if isinstance(relative, str) and (role, relative) in seen:
                path, issue = seen[role, relative]
            else:
                path, issue = _write_resource(output, root, document_id, relative, role)
                if isinstance(relative, str):
                    seen[role, relative] = (path, issue)
                count += path is not None
            block["archive_path"] = path
            if issue:
                issues.append({"document_id": document_id, "block_id": block["id"], "role": role, "reason": issue})

    summary = {"documents": len(documents), "questions": sum(len(doc["questions"]) for doc in documents),
               "resources": count, "issues": len(issues)}
    output.writestr("index.json", json.dumps({
        "format": "classcue-study-materials", "version": 1,
        "summary": summary, "documents": documents, "issues": issues,
    }, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    return summary


def export_archive(database: Path, materials_root: Path, output: Path) -> dict[str, int]:
    """Write a versioned ZIP of stored study materials without opening the library for writes."""
    database = database.expanduser().resolve()
    materials_root = materials_root.expanduser().absolute()
    output = output.expanduser().absolute()
    if output.suffix.lower() != ".zip":
        raise ValueError("导出目标需要使用 .zip 扩展名")
    if os.path.lexists(output):
        raise FileExistsError("导出目标已存在，请指定新的文件名")

    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only = ON")
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("BEGIN")
        documents, issues = _snapshot(db)

    temporary = None
    try:
        with NamedTemporaryFile(dir=output.parent, prefix=".study-materials-", suffix=".part", delete=False) as stream:
            temporary = Path(stream.name)
            with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
                summary = _write_archive(archive, materials_root, documents, issues)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "nt":
            temporary.rename(output)
        else:
            os.link(temporary, output)
        return summary
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
