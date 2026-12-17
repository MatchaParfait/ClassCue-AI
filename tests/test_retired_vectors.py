"""Synthetic profile upgrades: never point these tests at an installed application."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
from filelock import FileLock
import pytest

import api.main as api
from classcue.core import TranscriptSegment
from classcue.library_search import retired_vectors as legacy
from classcue.playback.bookmarks import StudyBookmarkStore
from classcue.video_store import VideoStore

BASE = "/api/maintenance/retired-search"
ORIGINAL_DDL = (Path(__file__).parent / "fixtures" / "retired_search_v03.sql").read_text(encoding="utf-8")


@pytest.fixture
def installed(tmp_path, monkeypatch):
    project = (tmp_path / "installation").resolve()
    project.mkdir()
    monkeypatch.setattr(api, "DIRECTORY_PROJECT_ROOT", project)
    monkeypatch.setattr(api, "ACTIVE_ASR_STORAGE_ROOT", project)
    store = VideoStore(tmp_path.resolve() / "library" / "project.db")
    return project, store


def prepare_model(root):
    source = root / "models" / "embeddings" / legacy.MODEL
    source.mkdir(parents=True)
    hashes, sizes = {}, {}
    for name in sorted(legacy.REQUIRED):
        value = ("installed by ClassCue " + name).encode()
        (source / name).write_bytes(value)
        hashes[name] = hashlib.sha256(value).hexdigest()
        sizes[name] = len(value)
    (source / "ready.json").write_text(json.dumps({
        "fingerprint": hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
        "files": sizes,
    }))
    return source


def prepare_profile(store):
    identity = store.create_video("retained", "lesson.mp4", "retained.mp4", "retained.wav", 15_000)
    store.mark_transcribed(identity, [TranscriptSegment(1, 4630, 6020, "自注意力的计算")])
    StudyBookmarkStore(store).create(identity, 4630, "复习这一段")
    store.add_marker(identity, 4630, 6020, "考点原标题", "备注", "自注意力的计算", "", .8, "high_recall")
    with store.connect() as db:
        db.executescript(ORIGINAL_DDL)
        db.execute("INSERT INTO semantic_videos(video_id,source_version,model_version,chunk_count) VALUES (?,?,?,?)",
                   (identity, "original-v1", "qwen", 1))
        db.execute("INSERT INTO semantic_chunks(video_id,ordinal,start_ms,end_ms,text,references_json,vector) "
                   "VALUES (?, 0, 4630, 6020, ?, ?, ?)", (identity, "自注意力的计算", "[]", b"vector" * 100))
    return identity


def preview(client):
    response = client.post(BASE + "/preview")
    assert response.status_code == 200, response.text
    return response.json()


def act(client, plan, *, action="release"):
    return client.post(BASE + "/clean", json={"plan_id": plan["plan_id"], "action": action, "confirm": True})


def test_fresh_install_has_no_vector_dependency_routes_or_schema(installed):
    project, store = installed
    for module in ("semantic", "semantic_index", "embedding_runtime", "embedding_worker"):
        assert importlib.util.find_spec("classcue.library_search." + module) is None
    app = api.create_app(store)
    assert not any(path.startswith("/api/semantic/") for path in app.openapi()["paths"])
    with TestClient(app) as client:
        assert client.get(BASE).json() == {"available": False}
        assert preview(client)["index"]["state"] == "absent"
        assert client.get("/api/semantic/status").status_code == 404
        assert client.post("/api/semantic/prepare", json={}).status_code in {404, 405}
    assert not (project / "models").exists()
    with store.connect() as db:
        assert not db.execute("SELECT name FROM sqlite_schema WHERE name LIKE 'semantic_%'").fetchall()


def test_upgrade_waits_for_confirmation_and_preserves_search_and_real_data(installed):
    project, store = installed
    identity = prepare_profile(store)
    source = prepare_model(project)
    user_model = project / "models" / "asr" / "backup" / "model.safetensors"
    user_model.parent.mkdir(parents=True)
    user_model.write_bytes(b"Not owned by the search feature")
    legacy_runtime = project / ".runtime" / "semantic-search-cpu" / "user-install.txt"
    legacy_runtime.parent.mkdir(parents=True)
    legacy_runtime.write_bytes(b"User dependency")
    for kind in legacy.JOB_TYPES:
        store.create_job(kind, kind)
        store.update_job(kind, status="resource_paused",
                         request_json=json.dumps({"entries": [{"video_id": identity}]}))
    store.create_job("keep-history", "semantic_index")
    store.update_job("keep-history", status="completed")
    pre = store.search_subtitles("自注意力")
    assert pre["items"][0]["start_ms"] == 4630
    with TestClient(api.create_app(store)) as client:
        expect = client.get(BASE).json()
        assert expect == {"available": True}
        assert not store.list_paused_jobs()
        assert all(store.get_job(kind)["status"] == "interrupted" for kind in legacy.JOB_TYPES)
        assert store.get_job("keep-history")["status"] == "completed"
        p = preview(client)
        assert p["model"]["state"] == p["index"]["state"] == "owned"
        assert p["index"]["chunks"] == 1 and p["index"]["payload_bytes"] > 0
        assert any(entry["path"] == str(legacy_runtime.parent) for entry in p["skipped"])
        assert source.is_dir()
        assert client.post(BASE + "/clean", json={
            "plan_id": p["plan_id"], "action": "release", "confirm": False,
        }).status_code == 422
        assert source.is_dir()
        release = act(client, p)
        assert release.status_code == 200, release.text
        assert release.json() == {"released_bytes": p["model"]["bytes"], "removed_chunks": 1}
        assert act(client, p).status_code == 409
        assert not source.exists()
        assert preview(client)["index"]["state"] == "absent"
        assert client.get("/api/library/search", params={"q": "自注意力"}).json()["items"][0]["start_ms"] == 4630
    assert store.search_subtitles("自注意力") == pre
    assert Path(store.path).is_file() and not user_model.read_bytes().startswith(b"installed")
    assert legacy_runtime.read_bytes() == b"User dependency"
    assert store.list_markers(identity)[0]["title"] == "考点原标题"
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM video_bookmarks WHERE video_id=?", (identity,)).fetchone()[0] == 1
        assert not db.execute("SELECT name FROM sqlite_schema WHERE name LIKE 'semantic_%'").fetchall()
        db.execute("UPDATE video_transcript_segments SET text='编辑后仍可检索' WHERE video_id=?", (identity,))
    assert store.search_subtitles("仍可检索")["items"][0]["start_ms"] == 4630


def test_resource_boundary_skips_manual_weights_mixed_model_and_links(installed):
    project, _ = installed
    source = prepare_model(project)
    manual = source / "手工下载保留.txt"
    manual.write_text("outside original file list")
    assert legacy.model_inventory(project, verify=True)[0]["state"] == "skipped"
    manual.unlink()
    weights = source / "model.safetensors"
    shared = project / "manual.safetensors"
    os.link(weights, shared)
    assert legacy.model_inventory(project, verify=True)[0]["state"] == "skipped"
    assert shared.read_bytes() == weights.read_bytes()
    shared.unlink()
    data = weights.read_bytes()
    weights.write_bytes(b"X" * len(data))
    assert legacy.model_inventory(project, verify=True)[0]["state"] == "skipped"
    weights.write_bytes(data)
    assert legacy.model_inventory(project, verify=True)[0]["state"] == "owned"
    weights.unlink()
    shared.write_bytes(data)
    try:
        weights.symlink_to(shared)
    except (OSError, NotImplementedError):
        return  # Creating symlinks can require privileges on Windows.
    assert legacy.model_inventory(project, verify=True)[0]["state"] == "skipped"
    assert shared.read_bytes() == data


def test_isolate_restore_and_resume_after_an_interrupted_purge(installed, monkeypatch):
    project, store = installed
    source = prepare_model(project)
    prepare_profile(store)
    with TestClient(api.create_app(store)) as client:
        p = preview(client)
        held = act(client, p, action="isolate")
        assert held.status_code == 200, held.text
        p = preview(client)
        assert p["index"]["chunks"] == 1  # Isolating model files is reversible and does not touch SQLite.
        assert p["model"]["state"] == "isolated" and p["model"]["can_restore"]
        assert not source.exists() and Path(p["model"]["path"]).exists()
        restore = act(client, p, action="restore")
        assert restore.status_code == 200, restore.text
        assert source.exists()
        p = preview(client)
        unlink = legacy._unlink

        def interrupted(path, identity):
            if path.name == "model.safetensors":
                raise PermissionError("synthetic locked model file")
            unlink(path, identity)

        monkeypatch.setattr(legacy, "_unlink", interrupted)
        assert act(client, p).status_code == 409
        p = preview(client)
        assert p["model"]["state"] == "partial"
        assert "config.json" not in p["model"]["files"] and p["index"]["chunks"] == 1
        assert act(client, p, action="restore").status_code == 409
        monkeypatch.setattr(legacy, "_unlink", unlink)
        assert act(client, p).json()["removed_chunks"] == 1
        assert preview(client)["model"]["state"] == preview(client)["index"]["state"] == "absent"


def test_stale_preview_or_early_file_lock_does_not_consume_model(installed):
    project, store = installed
    source = prepare_model(project)
    with TestClient(api.create_app(store)) as client:
        p = preview(client)
        runtime = project / ".runtime"
        runtime.mkdir(exist_ok=True)
        with FileLock(str(runtime / "semantic-search-setup.lock"), timeout=0):
            assert act(client, p).status_code == 409
        assert source.exists()
        p = preview(client)
        file = source / "tokenizer.json"
        file.write_bytes(b"replaced between preview and confirmation")
        assert act(client, p).status_code == 409
        assert file.read_bytes() == b"replaced between preview and confirmation"


def test_unknown_schema_and_unrelated_dependencies_are_not_removed(installed):
    _, store = installed
    prepare_profile(store)
    with store.connect() as db:
        db.execute("CREATE VIEW personal_export AS SELECT text FROM semantic_chunks")
    with TestClient(api.create_app(store)) as client:
        p = preview(client)
        assert p["index"]["state"] == "skipped"
        assert act(client, p).status_code == 409
    with store.connect() as db:
        assert db.execute("SELECT text FROM personal_export").fetchone()[0] == "自注意力的计算"


def test_drop_is_atomic_when_sqlite_blocks_the_second_table(installed, monkeypatch):
    _, store = installed
    prepare_profile(store)
    connect = store.connect
    with connect() as db:
        expected = legacy.index_inventory(db, count=True)

    def block_drop():
        db = connect()
        db.set_authorizer(lambda action, table, *_:
            sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_DROP_TABLE and table == "semantic_videos"
            else sqlite3.SQLITE_OK)
        return db

    monkeypatch.setattr(store, "connect", block_drop)
    with pytest.raises(sqlite3.DatabaseError):
        legacy.remove_index(store, expected)
    with connect() as db:
        assert legacy.index_inventory(db, count=True) == expected
