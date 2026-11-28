"""Exercise retirement exports using synthetic legacy database rows.
使用合成的旧库记录验证资料退役导出。
"""

from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from zipfile import ZipFile

import pytest

from classcue.study_material_library.archive import export_archive


EXERCISE = "a" * 32
HANDOUT = "b" * 32
MISSING = "c" * 32
ATTACHMENT = f"{EXERCISE}/attachments/{'d' * 32}.png"


@pytest.fixture
def retired_library(tmp_path, request):
    has_courses = getattr(request, "param", True)
    database = tmp_path / "project.db"
    root = tmp_path / "study-materials"
    resources = {
        f"{EXERCISE}/original.pdf": b"%PDF-synthetic classroom worksheet",
        f"{HANDOUT}/original.md": "# 合成讲义\n\n求一元二次方程的根。".encode(),
        ATTACHMENT: b"synthetic supplemental image",
        f"{EXERCISE}/rendered/page-0001.png": b"rebuildable preview",
        "unregistered.txt": b"unrelated material",
    }
    for relative, data in resources.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    with closing(sqlite3.connect(database)) as db, db:
        course_column = ", course_id TEXT" if has_courses else ""
        db.executescript(f"""
            CREATE TABLE study_documents(id TEXT PRIMARY KEY, name TEXT, format TEXT, resource TEXT,
                sha256 TEXT, state TEXT DEFAULT 'ready', page_count INTEGER DEFAULT 1,
                reading_json TEXT DEFAULT '{{}}', deleted INTEGER DEFAULT 0, created_at TEXT DEFAULT 'demo'
                {course_column});
            CREATE TABLE study_document_blocks(id TEXT PRIMARY KEY, document_id TEXT, ordinal INTEGER, payload TEXT);
            CREATE TABLE study_questions(id TEXT PRIMARY KEY, document_id TEXT, title TEXT, number TEXT,
                version INTEGER, deleted INTEGER, created_at TEXT, updated_at TEXT);
            CREATE TABLE study_question_regions(question_id TEXT, ordinal INTEGER, block_id TEXT, payload TEXT);
            CREATE TABLE videos(video_title TEXT);
            INSERT INTO videos VALUES ('不属于资料库的视频');
        """)
        if has_courses:
            db.executescript("""
                CREATE TABLE study_courses(id TEXT PRIMARY KEY, name TEXT);
                INSERT INTO study_courses VALUES ('course', '合成课程'), ('other', '未引用课程');
            """)
        for document_id, name, kind, relative, course, deleted in (
            (EXERCISE, "合成试题", "pdf", f"{EXERCISE}/original.pdf", "course", 1),
            (HANDOUT, "合成讲义", "markdown", f"{HANDOUT}/original.md", None, 0),
            (MISSING, "缺失原件", "image", f"{MISSING}/original.png", None, 0),
        ):
            db.execute("""
                INSERT INTO study_documents(id, name, format, resource, sha256, page_count, deleted, reading_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (document_id, name, kind, relative, sha256(resources.get(relative, b"")).hexdigest(),
                  2 if kind == "pdf" else 1, deleted, json.dumps({"page": 1, "scroll_top": 120, "zoom": 1.25})))
            if has_courses:
                db.execute("UPDATE study_documents SET course_id=? WHERE id=?", (course, document_id))
        db.executemany("INSERT INTO study_document_blocks VALUES (?, ?, ?, ?)", (
            ("pdf-page", EXERCISE, 0, json.dumps({"kind": "pdf_page", "page": 1, "width": 100, "height": 200})),
            ("pdf-page-2", EXERCISE, 1, json.dumps({"kind": "pdf_page", "page": 2, "width": 100, "height": 200})),
            ("attachment", EXERCISE, 2, json.dumps({"kind": "image", "image": ATTACHMENT, "supplement": True})),
            ("markdown", HANDOUT, 0, json.dumps({"kind": "markdown", "line_start": 3, "line_end": 3, "text": "求根。"})),
        ))
        db.executemany("INSERT INTO study_questions VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (
            ("first", EXERCISE, "合成题", "1", 3, 1, "demo", "demo"),
            ("second", HANDOUT, "合成讲义题", "2", 1, 0, "demo", "demo"),
        ))
        db.executemany("INSERT INTO study_question_regions VALUES (?, ?, ?, ?)", (
            ("first", 0, "pdf-page", json.dumps({"bbox": [0.1, 0.2, 0.3, 0.4], "selection_group": "first"})),
            ("first", 1, "pdf-page-2", json.dumps({"bbox": [0.2, 0.3, 0.6, 0.9], "selection_group": "first"})),
            ("first", 2, "attachment", json.dumps({"bbox": [0, 0, 1, 1]})),
            ("second", 0, "markdown", json.dumps({"start": 0, "end": 3})),
        ))
    return database, root, resources


def test_cli_preserves_study_evidence_and_reports_missing_files(retired_library, tmp_path):
    database, materials, resources = retired_library
    original_db = database.read_bytes()
    output = tmp_path / "archive.zip"
    command = [sys.executable, "-X", "utf8", "-m", "scripts.export_study_materials", str(output),
               "--database", str(database), "--materials-root", str(materials)]
    result = subprocess.run(command, cwd=Path(__file__).resolve().parents[1], capture_output=True,
                            text=True, encoding="utf-8", timeout=20)
    assert result.returncode == 0, result.stderr
    assert "3 份资料" in result.stdout
    assert "1 项导出问题" in result.stderr
    with ZipFile(output) as archive:
        index = json.loads(archive.read("index.json"))
        expected = {f"{EXERCISE}/original.pdf", f"{HANDOUT}/original.md", ATTACHMENT}
        assert set(archive.namelist()) == {"index.json", *(f"resources/{name}" for name in expected)}
        for name in expected:
            assert archive.read(f"resources/{name}") == resources[name]
    assert database.read_bytes() == original_db
    assert index["summary"] == {"documents": 3, "questions": 2, "resources": 3, "issues": 1}
    assert index["issues"] == [{"document_id": MISSING, "role": "original", "reason": "missing_resource"}]
    assert "未引用课程" not in json.dumps(index, ensure_ascii=False)
    documents = {item["id"]: item for item in index["documents"]}
    first, second = documents[EXERCISE], documents[HANDOUT]
    assert (first["assignment"], first["course_name"], first["deleted"]) == ("assigned", "合成课程", True)
    assert first["reading"] == {"page": 1, "scroll_top": 120, "zoom": 1.25}
    assert first["questions"][0]["deleted"] is True
    regions = first["questions"][0]["regions"]
    assert regions[0]["bbox"] == [0.1, 0.2, 0.3, 0.4]
    assert [region["block_id"] for region in regions] == ["pdf-page", "pdf-page-2", "attachment"]
    assert [region["selection_group"] for region in regions[:2]] == ["first", "first"]
    assert [block["page"] for block in first["blocks"][:2]] == [1, 2]
    assert first["blocks"][2]["archive_path"] == f"resources/{ATTACHMENT}"
    assert (second["assignment"], second["course_id"]) == ("unassigned", None)
    assert second["questions"][0]["regions"][0]["end"] == 3
    assert second["blocks"][0]["text"] == "求根。"


def test_archive_excludes_unsafe_cross_document_or_corrupt_resources(retired_library, tmp_path):
    database, materials, _resources = retired_library
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE study_documents SET resource=? WHERE id=?", (f"{EXERCISE}/../secret.txt", EXERCISE))
        db.execute("UPDATE study_document_blocks SET payload=? WHERE id='attachment'",
                   (json.dumps({"kind": "image", "image": f"{HANDOUT}/original.md", "supplement": True}),))
    (materials / "secret.txt").write_bytes(b"secret")
    (materials / HANDOUT / "original.md").write_bytes(b"changed")
    output = tmp_path / "archive.zip"
    export_archive(database, materials, output)
    with ZipFile(output) as archive:
        index = json.loads(archive.read("index.json"))
        assert archive.namelist() == ["index.json"]
    assert {(issue["role"], issue["reason"]) for issue in index["issues"]} == {
        ("original", "unsafe_resource"), ("attachment", "unsafe_resource"),
        ("original", "sha256_mismatch"), ("original", "missing_resource"),
    }


def test_archive_refuses_symlink_resource_visible_inside_document_path(retired_library, tmp_path):
    database, materials, _resources = retired_library
    attachment = materials / ATTACHMENT
    attachment.unlink()
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"unrelated file")
    try:
        attachment.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"File symlinks are unavailable: {exc}")
    output = tmp_path / "archive.zip"
    export_archive(database, materials, output)
    with ZipFile(output) as archive:
        assert f"resources/{ATTACHMENT}" not in archive.namelist()
        issues = json.loads(archive.read("index.json"))["issues"]
    assert {"document_id": EXERCISE, "block_id": "attachment", "role": "attachment",
            "reason": "unsafe_resource"} in issues


def test_archive_does_not_overwrite_or_publish_failed_output(retired_library, tmp_path, monkeypatch):
    database, materials, _resources = retired_library
    output = tmp_path / "archive.zip"
    output.write_bytes(b"existing zip")
    with pytest.raises(FileExistsError):
        export_archive(database, materials, output)
    assert output.read_bytes() == b"existing zip"

    def fail(_source, _output, *, length):
        raise OSError("injected write failure")

    monkeypatch.setattr("classcue.study_material_library.archive.shutil.copyfileobj", fail)
    failed_output = tmp_path / "failed.zip"
    with pytest.raises(OSError, match="injected write failure"):
        export_archive(database, materials, failed_output)
    assert not failed_output.exists()
    assert not list(tmp_path.glob(".study-materials-*.part"))


def test_unreadable_file_is_listed_and_other_materials_are_exported(retired_library, tmp_path, monkeypatch):
    database, materials, _resources = retired_library
    blocked = materials / ATTACHMENT
    original_open = Path.open

    def open_readable(path, *args, **kwargs):
        if path == blocked:
            raise PermissionError("injected access denial")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_readable)
    output = tmp_path / "archive.zip"
    export_archive(database, materials, output)
    with ZipFile(output) as archive:
        assert f"resources/{EXERCISE}/original.pdf" in archive.namelist()
        assert f"resources/{ATTACHMENT}" not in archive.namelist()
        issues = json.loads(archive.read("index.json"))["issues"]
    assert {"document_id": EXERCISE, "block_id": "attachment", "role": "attachment",
            "reason": "unreadable_resource"} in issues


def test_export_does_not_initialize_missing_or_new_library(tmp_path):
    database = tmp_path / "project.db"
    output = tmp_path / "archive.zip"
    with pytest.raises(sqlite3.OperationalError):
        export_archive(database, tmp_path / "study-materials", output)
    assert not database.exists()
    assert not output.exists()
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE videos(id INTEGER PRIMARY KEY)")
    original = database.read_bytes()
    assert export_archive(database, tmp_path / "study-materials", output) == {
        "documents": 0, "questions": 0, "resources": 0, "issues": 0,
    }
    assert database.read_bytes() == original


@pytest.mark.parametrize("retired_library", [False], indirect=True)
def test_export_marks_pre_course_documents_as_unassigned(retired_library, tmp_path):
    database, materials, _resources = retired_library
    output = tmp_path / "archive.zip"
    export_archive(database, materials, output)
    with ZipFile(output) as archive:
        documents = json.loads(archive.read("index.json"))["documents"]
    assert len(documents) == 3
    assert all(doc["assignment"] == "unassigned" and doc["course_id"] is None for doc in documents)


def test_default_cli_reads_original_scope_after_library_migration(retired_library, tmp_path):
    database, materials, resources = retired_library
    installation = tmp_path / "installation"
    source = Path(__file__).resolve().parents[1]
    for name in (
        "classcue/__init__.py", "classcue/paths.py", "classcue/storage/__init__.py",
        "classcue/storage/app_storage.py", "classcue/storage/directories.py",
        "classcue/study_material_library/__init__.py", "classcue/study_material_library/archive.py",
        "scripts/export_study_materials.py",
    ):
        target = installation / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, target)
    migrated_library = tmp_path / "migrated-library"
    migrated_library.mkdir()
    moved_database = database.replace(migrated_library / database.name)
    config = installation / "data" / "asr_storage.json"
    config.parent.mkdir()
    config.write_text(json.dumps({
        "library_data_dir": str(migrated_library),
        "library_identity": {"database": str(moved_database), "scope": str(materials.parent)},
    }), encoding="utf-8")
    output = tmp_path / "archive.zip"
    env = dict(os.environ)
    env.pop("CLASSROOM_DATA_ROOT", None)
    result = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "-c",
         "import runpy,sys; sys.path.insert(0,'.'); runpy.run_module('scripts.export_study_materials',run_name='__main__')",
         str(output)],
        env=env, cwd=installation, capture_output=True, text=True, encoding="utf-8", timeout=20,
    )
    assert result.returncode == 0, result.stderr
    with ZipFile(output) as archive:
        assert archive.read(f"resources/{ATTACHMENT}") == resources[ATTACHMENT]
        index = json.loads(archive.read("index.json"))
    assert index["summary"] == {"documents": 3, "questions": 2, "resources": 3, "issues": 1}
    assert not (migrated_library / "study-materials").exists()
