import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
import pytest

import api.main as api_main
import classcue.storage.application_data_migration as migration
import classcue.storage.directories as asr_storage
import classcue.device_exchange.transfers as transfers
from classcue.device_exchange import protocol as wire
from classcue.core import TranscriptSegment
from classcue.storage.database_lease import DatabaseBusyError, DatabaseLease
from classcue.device_exchange.wpd import FolderTransport
from classcue.device_exchange.study_sync import StudySyncStore, digest
from classcue.video_store import VideoStore
from tests.test_device_transfers import synthetic_store


@pytest.fixture
def library(tmp_path, monkeypatch):
    project, old = tmp_path / "application", tmp_path / "old-library"
    data = project / "data"
    data.mkdir(parents=True)
    (data / "asr_storage.json").write_text(json.dumps({"library_data_dir": str(old)}))
    (data / "asr_settings.json").write_text('{"model_id":"whisper-turbo"}')
    key = data / "ai_keys" / "fixture.dpapi"
    key.parent.mkdir()
    key.write_bytes(b"encrypted-fixture-never-decrypt")
    store = VideoStore(old / "project.db")
    video = store.create_video("hash", "lesson.mp4", str(old / "videos/lesson.mp4"), str(old / "temporary_audio/lesson.wav"), 1000)
    store.mark_transcribed(video, [TranscriptSegment(1, 0, 1000, "lesson")])
    store.add_marker(video, 0, 1000, "lesson", "", "", "", .9, "high_recall")
    monkeypatch.setattr(api_main, "DIRECTORY_PROJECT_ROOT", project)
    return SimpleNamespace(project=project, data=data, old=old, store=store, video=video,
                           destination=tmp_path / "new-data", key=key)


def stage(f):
    plan = migration.plan(f.project, Path(f.store.path), str(f.destination))
    record = migration.schedule(f.project, Path(f.store.path), str(f.destination), plan["plan_id"])
    return plan, record


def test_preview_is_read_only_and_excludes_unrelated_or_large_data(library):
    f = library
    (f.data / "legacy.db").write_bytes(b"unrelated")
    plan = migration.plan(f.project, Path(f.store.path), str(f.destination))
    assert plan["files_total"] == 3
    assert not f.destination.exists()
    assert migration.status(f.project, Path(f.store.path))["config_bytes"] < 1024
    assert not migration.journal_path(f.project).exists()


def test_preview_rejects_reusing_the_current_database_location(library):
    f = library
    current = f.old.parent / "partial-data"
    current.mkdir()
    with pytest.raises(ValueError, match="目标数据库与当前数据库相同"):
        migration.plan(f.project, current / "library" / "project.db", str(current))
    assert not migration.journal_path(f.project).exists()


def test_offline_backup_moves_all_small_data_and_keeps_identity_and_large_paths(library):
    f = library
    old_id = asr_storage.library_identity(f.project, Path(f.store.path))
    stage(f)
    root = migration.apply_pending(f.project, Path(f.store.path))
    assert root == f.destination / "library"
    moved = VideoStore(root / "project.db")
    row = moved.get_video(f.video)
    assert row["video_path"] == str(f.old / "videos/lesson.mp4")
    assert row["audio_path"] == str(f.old / "temporary_audio/lesson.wav")
    assert len(moved.list_markers(f.video)) == len(moved.get_segments(f.video)) == 1
    assert asr_storage.library_identity(f.project, root / "project.db") == old_id
    assert asr_storage.library_scope(f.project, root / "project.db") == str(f.old)
    assert asr_storage.application_config_directory(f.project) == f.destination / "config"
    assert asr_storage.video_directory(f.project, root) == f.old / "videos"
    assert asr_storage.audio_directory(f.project, root) == f.old / "temporary_audio"
    assert (f.destination / "config/ai_keys/fixture.dpapi").read_bytes() == f.key.read_bytes()
    assert (f.destination / "config/asr_settings.json").read_bytes() == (f.data / "asr_settings.json").read_bytes()
    assert Path(f.store.path).exists() and f.key.exists()
    assert migration.read_journal(f.project)["status"] == "completed"


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI stores the USB identity")
def test_usb_pairing_and_legacy_send_survive_repeated_application_data_moves(tmp_path, monkeypatch):
    project = tmp_path / "installation"
    locator = project / "data" / "asr_storage.json"
    locator.parent.mkdir(parents=True)
    old_store, video_id = synthetic_store(tmp_path / "original-library", studied=True)
    old_database = old_store.path.parent / "project.db"
    old_store.path.rename(old_database)
    old_store = VideoStore(old_database)
    locator.write_text(json.dumps({"library_data_dir": str(old_database.parent)}), encoding="utf-8")
    monkeypatch.setattr(api_main, "DIRECTORY_PROJECT_ROOT", project)
    monkeypatch.setattr(transfers.TransferManager, "start", lambda self: None)
    transport = FolderTransport(tmp_path / "synthetic-tablet")
    monkeypatch.setattr(transfers, "WpdTransport", lambda: transport)
    peer_key = ec.generate_private_key(ec.SECP256R1())
    peer_public = wire.public_key(peer_key)
    peer_id = wire.peer_id(peer_public)
    transport.write("synthetic", "identity.json", json.dumps({
        "peer_id": peer_id, "public_key": peer_public, "name": "Synthetic tablet",
        "capabilities": ["study-sync-v1"], "foreground": True,
    }).encode())

    with TestClient(api_main.create_app(old_store)) as client:
        assert client.get("/api/device-transfers").status_code == 200
        manager = client.app.state.device_transfers
        manager.journal.trust(peer_id, "Synthetic tablet", peer_public)
        before = client.post("/api/device-transfers/discover").json()
        assert before["devices"][0]["paired"]
        windows_identity = manager.peer_id
        sync = StudySyncStore(old_store)
        request = sync.request(peer_id, video_id)
        document = request["document"]
        sync.accept(peer_id, str(uuid4()), request, digest(document), {}, document)
        send_id = manager.create_send("synthetic", video_ids=[video_id])["id"]
        send = manager.journal.send_task(send_id)
        item = send["offer"]["items"][0]
        # A distinct database's stale record in the journal must stay inert.
        other_id = str(uuid4())
        other_database = old_database.with_name("independent.sqlite")
        manager.journal.save({**send, "id": other_id, "library_path": str(other_database)})
        transport.write("synthetic", f"tasks/{other_id}/decision.json", wire.envelope(
            peer_key, "decision", other_id, windows_identity,
            {"accepted": True, "items": [{"id": item["id"], "action": "receive", "need_video": True}]},
        ))

    def move(database, destination):
        preview = migration.plan(project, database, str(destination))
        migration.schedule(project, database, str(destination), preview["plan_id"])
        return migration.apply_pending(project, database) / "project.db"

    first = move(old_database, tmp_path / "first-move")
    second = move(first, tmp_path / "second-move")
    assert not (first.parent / "device-transfers").exists()
    assert not (second.parent / "device-transfers").exists()
    assert asr_storage.device_transfer_location(project, second) == (
        old_database.parent / "device-transfers", (old_database, first),
    )
    other_library = second.parent / "independent.sqlite"
    assert asr_storage.device_transfer_location(project, other_library) == (
        second.parent / "device-transfers", (),
    )

    store = VideoStore(second)
    assert StudySyncStore(store).linked(peer_id, video_id)
    with TestClient(api_main.create_app(store)) as client:
        response = client.post("/api/device-transfers/discover")
        assert response.status_code == 200
        assert response.json()["devices"][0]["paired"]
        assert [task["id"] for task in response.json()["tasks"]] == [send_id]
        manager = client.app.state.device_transfers
        assert manager.peer_id == windows_identity
        body = {"library_id": client.get("/api/health").json()["library_id"]}
        assert client.post(f"/api/device-transfers/tasks/{other_id}/resume", json=body).status_code == 409
        assert client.post(f"/api/device-transfers/tasks/{send_id}/resume", json=body).status_code == 200
        request = client.post("/api/device-transfers/sync", json={**body, "device_id": "synthetic"})
        assert request.status_code == 200
        transport.write("synthetic", f"tasks/{send_id}/decision.json", wire.envelope(
            peer_key, "decision", send_id, windows_identity,
            {"accepted": True, "items": [{"id": item["id"], "action": "receive", "need_video": True}]},
        ))
        manager.tick()
        stem = f"tasks/{send_id}/chunks/{item['id']}.000000"
        assert transport.read("synthetic", stem + ".bin", wire.BLOCK_BYTES) == b"synthetic video bytes"
        assert manager.journal.send_task(other_id)["state"] == "awaiting_confirmation"
        assert not (transport.root / f"tasks/{other_id}/chunks/{item['id']}.000000.bin").exists()
        sent_sync = request.json()[0]
        content = transport.read("synthetic", f"sync/{sent_sync['id']}/request.json", wire.MAX_CONTROL_BYTES)
        sent, _ = wire.open_envelope(content, recipient=peer_id, message_type="sync_request")
        assert sent["sender"] == windows_identity
        assert sent["data"]["base_digest"] == digest(document)

        # Both the preserved database and another DB in its folder can be opened
        # separately. Neither may change the same USB send that the new library owns.
        for copy in (old_store, VideoStore(other_database)):
            with TestClient(api_main.create_app(copy)) as backup:
                health = backup.get("/api/health")
                assert health.status_code == 200
                assert backup.get("/api/library").status_code == 200
                assert backup.get("/api/device-transfers").status_code == 409
                assert backup.post("/api/device-transfers/discover").status_code == 409
                cancel = backup.post(f"/api/device-transfers/tasks/{send_id}/cancel", json={
                    "library_id": health.json()["library_id"],
                })
                assert cancel.status_code == 409
                assert getattr(backup.app.state, "device_transfers", None) is None
                assert manager.journal.send_task(send_id)["state"] == "sending"


def test_slide_device_preference_moves_with_application_settings(library):
    f = library
    preference = f.data / "slide_settings.json"
    preference.write_text('{"backend":"cpu"}', encoding="utf-8")
    plan, _record = stage(f)
    assert str(preference) in [item["source"] for item in plan["files"]]
    migration.apply_pending(f.project, Path(f.store.path))
    assert (f.destination / "config/slide_settings.json").read_bytes() == preference.read_bytes()


def test_removed_key_disabled_marker_migrates_with_ai_keys(library):
    f = library
    marker = f.data / "ai_keys" / "removed-profile.disabled"
    marker.write_bytes(b"")
    plan = migration.plan(f.project, Path(f.store.path), str(f.destination))
    assert plan["files_total"] == 4
    assert str(marker) in [item["source"] for item in plan["files"]]
    stage(f)
    assert migration.apply_pending(f.project, Path(f.store.path)) == f.destination / "library"
    moved = f.destination / "config/ai_keys/removed-profile.disabled"
    assert moved.read_bytes() == marker.read_bytes()
    assert marker.exists()


@pytest.mark.parametrize("target_state", ["absent", "identical", "conflicting"])
def test_bilibili_login_state_migration_preserves_bytes_and_rejects_conflicts(library, target_state):
    f = library
    source = f.data / "bilibili_cookie.dpapi"
    source.write_bytes(b"opaque-synthetic-login-never-decrypt")
    unrelated = f.data / "unmanaged-login.dpapi"
    unrelated.write_bytes(b"unmanaged-synthetic-file")
    target = f.destination / "config" / source.name
    if target_state != "absent":
        target.parent.mkdir(parents=True)
        target.write_bytes(source.read_bytes() if target_state == "identical" else b"other-synthetic-login")
    if target_state == "conflicting":
        with pytest.raises(ValueError, match="目标配置文件"):
            migration.plan(f.project, Path(f.store.path), str(f.destination))
        assert target.read_bytes() == b"other-synthetic-login"
        assert source.read_bytes() == b"opaque-synthetic-login-never-decrypt"
        assert not migration.journal_path(f.project).exists()
        return
    plan, _record = stage(f)
    assert str(source) in [item["source"] for item in plan["files"]]
    assert str(unrelated) not in [item["source"] for item in plan["files"]]
    root = migration.apply_pending(f.project, Path(f.store.path))
    assert asr_storage.application_config_directory(f.project) == target.parent
    assert root == f.destination / "library"
    assert target.read_bytes() == source.read_bytes()
    assert unrelated.exists() and not (target.parent / unrelated.name).exists()


def test_bilibili_login_copy_failure_rolls_back_new_files_and_keeps_originals(library, monkeypatch):
    f = library
    source = f.data / "bilibili_cookie.dpapi"
    source.write_bytes(b"opaque-synthetic-login-never-decrypt")
    before = (f.data / "asr_storage.json").read_bytes()
    stage(f)
    copy = migration.shutil.copy2

    def fail_login_copy(src, dst):
        if Path(src) == source:
            raise PermissionError("synthetic login copy denied")
        return copy(src, dst)

    monkeypatch.setattr(migration.shutil, "copy2", fail_login_copy)
    with pytest.raises(PermissionError, match="synthetic login copy denied"):
        migration.apply_pending(f.project, Path(f.store.path))
    assert (f.data / "asr_storage.json").read_bytes() == before
    assert source.read_bytes() == b"opaque-synthetic-login-never-decrypt"
    assert f.key.exists() and Path(f.store.path).exists()
    assert not (f.destination / "library" / "project.db").exists()
    assert not [path for path in f.destination.rglob("*") if path.is_file()]


def add_slide_image(f):
    image = asr_storage.slide_directory(f.project, f.old) / "hash" / "board.jpg"
    image.parent.mkdir(parents=True, exist_ok=True)
    image.write_bytes(b"slide-image")
    f.store.replace_video_slides(f.video, [dict(
        start_ms=0, end_ms=2000, representative_ms=1500, image_path="hash/board.jpg",
        image_hash="synthetic-slide", duration_ms=2000, retention_class="stable",
        confidence=.9, roi_json="{}", extraction_version="synthetic")])
    return image


def test_relocated_library_keeps_existing_slide_images_readable(library):
    f = library
    image = add_slide_image(f)
    stage(f)
    root = migration.apply_pending(f.project, Path(f.store.path))
    assert asr_storage.slide_directory(f.project, root) == f.old / "slides"
    relatives = VideoStore(root / "project.db").slide_image_paths(f.video)
    assert relatives and all((f.old / "slides" / relative).read_bytes() == b"slide-image"
                             for relative in relatives)
    assert image.exists() and not (root / "slides").exists()


def test_slides_pin_only_applies_to_the_relocated_library(library):
    f = library
    add_slide_image(f)
    stage(f)
    root = migration.apply_pending(f.project, Path(f.store.path))
    identity = asr_storage.read_configuration(f.project)["library_identity"]
    assert identity["slides_dir"] == str(f.old / "slides")
    independent = f.project / "isolated-test"
    assert asr_storage.slide_directory(f.project, root) == f.old / "slides"
    assert asr_storage.slide_directory(f.project, independent) == independent / "slides"


def test_bound_media_root_keeps_slides_priority_after_relocation(library):
    f = library
    media = f.old.parent / "media"
    (f.data / "asr_storage.json").write_text(json.dumps(
        {"library_data_dir": str(f.old), "media_storage_root": str(media)}))
    image = add_slide_image(f)
    assert image == media / "slides" / "hash" / "board.jpg"
    stage(f)
    root = migration.apply_pending(f.project, Path(f.store.path))
    assert asr_storage.slide_directory(f.project, root) == media / "slides"
    assert (media / "slides" / "hash" / "board.jpg").read_bytes() == b"slide-image"
    assert not (root / "slides").exists() and not (f.old / "slides").exists()


def test_live_database_lease_prevents_copy_or_relocation(library):
    f = library
    stage(f)
    lease = DatabaseLease()
    lease.acquire(Path(f.store.path))
    try:
        with pytest.raises(DatabaseBusyError):
            migration.apply_pending(f.project, Path(f.store.path))
        assert not (f.destination / "library/project.db").exists()
        assert not asr_storage.read_configuration(f.project).get("application_data_root")
    finally:
        lease.release()


def test_conflicting_database_is_never_overwritten(library):
    f = library
    target = VideoStore(f.destination / "library/project.db")
    target.create_video("different", "other.mp4", "other.mp4", "other.wav", 1000)
    stage(f)
    with pytest.raises(ValueError, match="目标数据库"):
        migration.apply_pending(f.project, Path(f.store.path))
    assert len(target.list_videos()) == 1
    assert target.list_videos()[0]["filename"] == "other.mp4"
    assert len(f.store.list_markers(f.video)) == 1
    assert not asr_storage.read_configuration(f.project).get("application_data_root")


def test_config_copy_failure_keeps_locator_and_original_data(library, monkeypatch):
    f = library
    before = (f.data / "asr_storage.json").read_bytes()
    usb = f.old / "device-transfers"
    usb.mkdir()
    (usb / "identity.dpapi").write_bytes(b"synthetic-opaque-identity")
    stage(f)
    monkeypatch.setattr(migration.shutil, "copy2", lambda *_args: (_ for _ in ()).throw(PermissionError("fixture denied")))
    with pytest.raises(PermissionError):
        migration.apply_pending(f.project, Path(f.store.path))
    assert (f.data / "asr_storage.json").read_bytes() == before
    assert f.key.exists() and Path(f.store.path).exists()
    assert not (f.destination / "library/project.db").exists()
    assert asr_storage.device_transfer_location(f.project, Path(f.store.path)) == (usb, ())
    assert (usb / "identity.dpapi").read_bytes() == b"synthetic-opaque-identity"


def test_restart_after_locator_commit_finishes_without_reverting_to_old_database(library):
    f = library
    stage(f)
    root = migration.apply_pending(f.project, Path(f.store.path))
    record = migration.read_journal(f.project)
    record["status"] = "copying"  # Simulate process death just after the atomic locator update.
    migration._write_json(migration.journal_path(f.project), record)
    assert migration.apply_pending(f.project, Path(f.store.path)) == root
    assert migration.read_journal(f.project)["status"] == "completed"
    assert asr_storage.library_identity(f.project, root / "project.db") == record["library_id"]


def test_restart_with_stale_launcher_path_reuses_committed_location_without_rewriting_journal(library):
    f = library
    stage(f)
    root = migration.apply_pending(f.project, Path(f.store.path))
    before = migration.journal_path(f.project).read_bytes()
    assert migration.apply_pending(f.project, Path(f.store.path)) == root
    assert migration.journal_path(f.project).read_bytes() == before


@pytest.mark.parametrize("status", ["pending", "copying", "completed"])
def test_independent_database_is_not_redirected_by_installation_migration(library, status):
    f = library
    stage(f)
    if status != "pending":
        migration.apply_pending(f.project, Path(f.store.path))
    record = migration.read_journal(f.project)
    record["status"] = status
    migration._write_json(migration.journal_path(f.project), record)
    before = migration.journal_path(f.project).read_bytes()
    independent = f.project / "isolated-test" / "project.db"
    assert migration.apply_pending(f.project, independent) == independent.parent
    assert migration.journal_path(f.project).read_bytes() == before
    assert not independent.parent.exists()


def test_api_checks_ownership_and_does_not_schedule_a_delayed_migration(library):
    f = library
    app = api_main.create_app(f.store)
    try:
        client = TestClient(app)
        payload = dict(destination=str(f.destination), library_id=client.get("/api/health").json()["library_id"])
        preview = client.post("/api/settings/application-data/preview", json=payload)
        assert preview.status_code == 200
        response = client.post("/api/settings/application-data/migrate", json={**payload, "plan_id": preview.json()["plan_id"]})
        assert response.status_code == 400
        assert "请使用应用启动入口" in response.json()["detail"]
        assert not migration.journal_path(f.project).exists()
        assert not f.destination.exists()
    finally:
        app.state.jobs.shutdown(wait=True)


def test_api_dispatches_immediate_restart_only_after_explicit_request(library, monkeypatch):
    f = library
    calls = []
    monkeypatch.setattr(migration, "require_owned_launcher", lambda *_args: {})
    monkeypatch.setattr(migration, "restart_owned_application", lambda *args: calls.append(args) or SimpleNamespace(wait=lambda: 0))
    app = api_main.create_app(f.store)
    try:
        client = TestClient(app)
        payload = dict(destination=str(f.destination), library_id=client.get("/api/health").json()["library_id"])
        preview = client.post("/api/settings/application-data/preview", json=payload).json()
        assert not calls
        response = client.post("/api/settings/application-data/migrate", json={**payload, "plan_id": preview["plan_id"]})
        assert response.status_code == 202
        assert len(calls) == 1 and calls[0][2] == response.json()["id"]
        assert client.post("/api/folders", json={"name": "blocked"}).status_code == 409
    finally:
        app.state.jobs.shutdown(wait=True)
