import os
from pathlib import Path
import asyncio
from contextlib import contextmanager
from threading import Event, Thread

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
import api.main as api_main
import classcue.video_processing.pipeline as video_pipeline
from classcue.core import TranscriptSegment
from classcue.video_store import VideoStore


@pytest.fixture
def secondary_library(tmp_path):
    store = VideoStore(tmp_path / "project.db")
    ids = []
    for index, duration in enumerate((60000, 15000, 120000)):
        source = tmp_path / f"camera-{index}.mp4"
        source.write_bytes(f"synthetic camera {index}".encode())
        ids.append(store.create_video(
            f"hash-{index}", source.name, str(source), str(source.with_suffix(".wav")), duration,
        ))
    app = create_app(store)
    with TestClient(app) as client:
        yield client, store, ids


@pytest.mark.parametrize("secondary_index", [1, 2])
def test_secondary_view_accepts_any_duration_and_persists_offset(secondary_library, secondary_index):
    client, store, ids = secondary_library
    endpoint = f"/api/videos/{ids[0]}/secondary-view"
    assert client.get(endpoint).json() is None
    result = client.put(endpoint, json={"secondary_video_id": ids[secondary_index], "offset_ms": 0})
    assert result.status_code == 200, result.text
    assert result.json()["duration_ms"] == (15000 if secondary_index == 1 else 120000)
    for offset in (-90000, 1234, 240000):
        result = client.patch(endpoint, json={"offset_ms": offset})
        assert result.status_code == 200
        assert result.json()["offset_ms"] == offset
        reopened = VideoStore(store.path)
        assert reopened.get_secondary_view(ids[0])["offset_ms"] == offset
    assert not store.list_recent_jobs()
    assert not store.has_transcript(ids[secondary_index])
    assert client.get(f"/api/videos/{ids[secondary_index]}/stream", headers={"Range": "bytes=0-8"}).status_code == 206


def test_secondary_view_rejects_self_missing_and_invalid_offsets(secondary_library):
    client, store, ids = secondary_library
    endpoint = f"/api/videos/{ids[0]}/secondary-view"
    assert client.put(endpoint, json={"secondary_video_id": ids[0], "offset_ms": 0}).status_code == 400
    assert client.put(endpoint, json={"secondary_video_id": 999, "offset_ms": 0}).status_code == 404
    assert client.patch(endpoint, json={"offset_ms": 0}).status_code == 404
    for invalid in (True, 1.5, "1000", 2**63):
        assert client.patch(endpoint, json={"offset_ms": invalid}).status_code == 422
    Path(store.get_video(ids[1])["video_path"]).unlink()
    assert client.put(endpoint, json={"secondary_video_id": ids[1], "offset_ms": 0}).status_code == 404
    assert client.get("/api/videos/999/secondary-view").status_code == 404


def test_secondary_audio_choice_persists_independently_of_offset(secondary_library):
    client, store, ids = secondary_library
    endpoint = f"/api/videos/{ids[0]}/secondary-view"
    assert client.put(endpoint, json={"secondary_video_id": ids[1], "offset_ms": 5000}).status_code == 200
    result = client.patch(endpoint, json={"use_primary_audio": True})
    assert result.status_code == 200
    assert result.json()["offset_ms"] == 5000
    assert result.json()["use_primary_audio"] == 1
    assert VideoStore(store.path).get_secondary_view(ids[0])["use_primary_audio"] == 1
    assert client.patch(endpoint, json={"offset_ms": -2000}).json()["use_primary_audio"] == 1
    for invalid in ("true", 1):
        assert client.patch(endpoint, json={"use_primary_audio": invalid}).status_code == 422
    assert client.patch(endpoint, json={"use_primary_audio": False}).json()["offset_ms"] == -2000


def test_secondary_setting_replay_keeps_newer_offset_and_binding(secondary_library):
    client, _, ids = secondary_library
    endpoint = f"/api/videos/{ids[0]}/secondary-view"
    client.put(endpoint, json={"secondary_video_id": ids[1], "offset_ms": 100}).raise_for_status()
    client.patch(endpoint, json={"expected_video_id": ids[1], "expected_offset_ms": 100,
                                 "offset_ms": 200}).raise_for_status()
    client.patch(endpoint, json={"offset_ms": 300, "use_primary_audio": True}).raise_for_status()
    stale = client.patch(endpoint, json={"expected_video_id": ids[1], "expected_offset_ms": 200,
                                        "offset_ms": 100})
    assert stale.status_code == 409
    preserved = client.get(endpoint).json()
    assert (preserved["offset_ms"], preserved["use_primary_audio"]) == (300, 1)
    client.put(endpoint, json={"secondary_video_id": ids[2], "offset_ms": 300}).raise_for_status()
    assert client.patch(endpoint, json={"expected_video_id": ids[1], "expected_offset_ms": 300,
                                        "offset_ms": 100}).status_code == 409
    assert client.get(endpoint).json()["video_id"] == ids[2]


def test_secondary_binding_undo_keeps_an_offset_saved_after_binding(secondary_library):
    client, store, ids = secondary_library
    endpoint = f"/api/videos/{ids[0]}/secondary-view"
    client.put(endpoint, json={"secondary_video_id": ids[1], "offset_ms": 100}).raise_for_status()
    store.set_secondary_view_offset(ids[0], 500)
    blocked = client.post("/api/library/undo")
    assert blocked.status_code == 409
    assert "偏移或音频设置" in blocked.json()["detail"]
    assert client.get(endpoint).json()["offset_ms"] == 500


def test_remove_secondary_view_preserves_both_recordings_and_resets_new_offset(secondary_library):
    client, store, ids = secondary_library
    endpoint = f"/api/videos/{ids[0]}/secondary-view"
    client.put(endpoint, json={"secondary_video_id": ids[1], "offset_ms": -5000})
    assert client.delete(endpoint).status_code == 200
    assert client.delete(endpoint).status_code == 200
    assert client.get(endpoint).json() is None
    for video_id in ids[:2]:
        assert Path(store.get_video(video_id)["video_path"]).is_file()
    assert client.put(endpoint, json={"secondary_video_id": ids[2], "offset_ms": 0}).json()["offset_ms"] == 0


@pytest.mark.parametrize("deleted_index", [0, 1])
def test_recycle_and_undo_restore_secondary_association(secondary_library, tmp_path, deleted_index):
    client, store, ids = secondary_library
    endpoint = f"/api/videos/{ids[0]}/secondary-view"
    client.put(endpoint, json={"secondary_video_id": ids[1], "offset_ms": 1234})
    client.patch(endpoint, json={"use_primary_audio": True})
    store.trash_video(ids[deleted_index], tmp_path / "videos" / ".recycle_bin")
    assert store.get_secondary_view(ids[0]) is None
    store.undo_latest_recycle(tmp_path / "videos" / ".recycle_bin")
    assert client.get(endpoint).json()["offset_ms"] == 1234
    assert client.get(endpoint).json()["use_primary_audio"] == 1


@pytest.fixture
def secondary_upload_library(secondary_library, tmp_path, monkeypatch):
    monkeypatch.setattr(api_main, "DIRECTORY_PROJECT_ROOT", tmp_path / "application")
    monkeypatch.setattr(video_pipeline, "video_duration_ms", lambda _: 1000)
    _, store, ids = secondary_library
    with store.connect() as connection:
        for video_id in ids:
            row = store.get_video(video_id)
            connection.execute("UPDATE videos SET content_hash = ? WHERE id = ?",
                               (store.file_hash(Path(row["video_path"])), video_id))
    return secondary_library


def upload_secondary(client, primary, content=b"synthetic secondary upload"):
    return client.post("/api/videos/upload", params={"filename": "secondary.mp4", "secondary_for": primary},
                       content=content)


@pytest.mark.parametrize("local", [False, True])
def test_controlled_secondary_import_has_scoped_queryable_binding(secondary_upload_library, tmp_path, local):
    client, store, ids = secondary_upload_library
    primary = ids[0]
    query = {"secondary_for": primary}
    reservation = client.post("/api/videos/imports", params=query)
    assert reservation.status_code == 200, reservation.text
    operation = reservation.json()["id"]
    assert client.get("/api/videos/imports").json() == []
    assert client.get("/api/videos/imports", params={"secondary_for": ids[1]}).json() == []
    assert client.get("/api/videos/imports", params=query).json()[0]["id"] == operation
    wrong_target = client.post("/api/videos/upload", params={
        "filename": "camera.mp4", "secondary_for": ids[1], "operation_id": operation,
    }, content=b"wrong target")
    assert wrong_target.status_code == 409
    assert client.get(f"/api/videos/imports/{operation}").json()["status"] == "ready"

    content = b"synthetic controlled secondary"
    if local:
        source = tmp_path / "local-camera.mp4"
        source.write_bytes(content)
        response = client.post(f"/api/videos/{primary}/secondary-view/import",
                               json={"path": str(source), "operation_id": operation})
    else:
        response = client.post("/api/videos/upload", params={
            **query, "filename": "camera.mp4", "operation_id": operation,
        }, content=content)
    assert response.status_code == 200, response.text
    receipt = client.get(f"/api/videos/imports/{operation}").json()
    assert receipt["status"] == "succeeded" and receipt["result"] == response.json()
    imported = receipt["result"]["video_id"]
    assert receipt["result"]["secondary_view"]["video_id"] == imported
    assert store.get_secondary_view(primary)["video_id"] == imported
    assert store.get_video(imported)["is_secondary"]
    assert Path(store.get_video(imported)["video_path"]).read_bytes() == content
    assert client.post(f"/api/videos/imports/{operation}/acknowledge").status_code == 200
    assert client.get("/api/videos/imports", params=query).json() == []


def test_controlled_secondary_binding_failure_keeps_registered_file_and_reports_failure(
    secondary_upload_library, monkeypatch,
):
    client, store, ids = secondary_upload_library
    primary = ids[0]
    query = {"secondary_for": primary}
    assert client.put(f"/api/videos/{primary}/secondary-view", json={
        "secondary_video_id": ids[1], "offset_ms": 0,
    }).is_success
    original = store.set_secondary_view
    operation = client.post("/api/videos/imports", params=query).json()["id"]

    def fail_binding(*_args, **_kwargs):
        client.post(f"/api/videos/imports/{operation}/cancel").raise_for_status()
        raise OSError("synthetic binding failure")

    monkeypatch.setattr(store, "set_secondary_view", fail_binding)
    params = {**query, "filename": "camera.mp4", "operation_id": operation}
    content = b"synthetic retained secondary"
    response = client.post("/api/videos/upload", params=params, content=content)
    assert response.status_code == 400, response.text
    receipt = client.get(f"/api/videos/imports/{operation}").json()
    assert receipt["status"] == "failed" and receipt["result"] is None
    assert "synthetic binding failure" in receipt["error"]
    assert store.get_secondary_view(primary)["video_id"] == ids[1]
    imported = next(row for row in store.list_videos(include_secondary=True) if row["id"] not in ids)
    assert imported["is_secondary"] and Path(imported["video_path"]).read_bytes() == content
    monkeypatch.setattr(store, "set_secondary_view", original)
    second = client.post("/api/videos/imports", params=query).json()["id"]
    retry = client.post("/api/videos/upload", params={**params, "operation_id": second}, content=content)
    assert retry.status_code == 200, retry.text
    assert retry.json()["video_id"] == imported["id"] and retry.json()["existed"]


def test_controlled_secondary_finalizes_when_both_receipt_attempts_fail(secondary_upload_library, monkeypatch):
    client, store, ids = secondary_upload_library
    primary = ids[0]
    query = {"secondary_for": primary}
    operation = client.post("/api/videos/imports", params=query).json()["id"]
    calls = []

    # The executor receives the API's receipt builder at construction, so fail
    # the read that the builder performs only after the binding has been made.
    original_get = store.get_secondary_view
    binding_written = False
    original_bind = store.set_secondary_view

    def bind(*args, **kwargs):
        nonlocal binding_written
        result = original_bind(*args, **kwargs)
        binding_written = True
        return result

    def read_binding(video_id):
        if binding_written:
            calls.append(video_id)
            raise OSError("synthetic receipt failure")
        return original_get(video_id)

    monkeypatch.setattr(store, "set_secondary_view", bind)
    monkeypatch.setattr(store, "get_secondary_view", read_binding)
    content = b"synthetic secondary after receipt failure"
    response = client.post("/api/videos/upload", params={
        **query, "filename": "camera.mp4", "operation_id": operation,
    }, content=content)
    assert response.status_code == 400, response.text
    receipt = client.get(f"/api/videos/imports/{operation}").json()
    assert calls == [primary, primary]
    assert receipt["status"] == "failed" and receipt["result"] is None
    assert "synthetic receipt failure" in receipt["error"]
    bound = original_get(primary)
    video_path = Path(store.get_video(bound["video_id"])["video_path"])
    assert video_path.read_bytes() == content
    assert not list(video_path.parent.parent.glob("classroom-upload-*"))
    assert client.post("/api/videos/imports", params=query).is_success


def test_local_secondary_import_skips_upload_temp_preserves_source_and_stays_hidden(
    secondary_upload_library, tmp_path, monkeypatch,
):
    client, store, ids = secondary_upload_library
    settings = client.get("/api/settings/directories").json()
    values = {key: settings[key] for key in ("asr_storage_root", "audio_cache_dir", "log_dir", "video_library_dir")}
    assert client.put("/api/settings/directories", json={**values, "delete_source_after_import": False}).status_code == 200
    source = tmp_path / "local-camera.mp4"
    source.write_bytes(b"synthetic local secondary")

    def unexpected_temp(**_kwargs):
        raise AssertionError("local import must not stage an upload")

    monkeypatch.setattr(api_main, "TemporaryDirectory", unexpected_temp)
    endpoint = f"/api/videos/{ids[0]}/secondary-view/import"
    for existed in (False, True):
        response = client.post(endpoint, json={"path": str(source)})
        assert response.status_code == 200, response.text
        result = response.json()
        secondary_id = result["video_id"]
        assert result["existed"] is existed
        assert result["secondary_view"]["video_id"] == secondary_id
        assert bool(result["video"]["storage_warning"]) is existed
        assert Path(result["video"]["video_path"]).read_bytes() == source.read_bytes()
        assert store.get_video(secondary_id)["is_secondary"] == 1
        assert {row["id"] for row in store.list_videos()} == set(ids)
        assert not store.has_transcript(secondary_id)
        assert not store.list_recent_jobs()
    managed = result["video"]["video_path"]
    assert client.post(endpoint, json={"path": managed}).json()["existed"]
    assert source.read_bytes() == b"synthetic local secondary"
    assert len(store.list_videos(include_secondary=True)) == 4


def test_local_secondary_rejects_primary_missing_path_and_missing_parent_without_changes(
    secondary_upload_library, tmp_path,
):
    client, store, ids = secondary_upload_library
    before = dict(store.get_video(ids[0]))
    source = Path(before["video_path"])
    endpoint = f"/api/videos/{ids[0]}/secondary-view/import"
    assert client.post(endpoint, json={"path": str(source)}).status_code == 400
    assert client.post(endpoint, json={"path": str(tmp_path / "missing.mp4")}).status_code == 400
    assert client.post("/api/videos/999/secondary-view/import", json={"path": str(source)}).status_code == 404
    assert dict(store.get_video(ids[0])) == before
    assert source.read_bytes() == b"synthetic camera 0"
    assert len(store.list_videos(include_secondary=True)) == 3
    assert store.get_secondary_view(ids[0]) is None


@pytest.mark.parametrize("block", ["running", "resource_paused", "migration"])
def test_local_secondary_import_obeys_file_change_guards(secondary_upload_library, block):
    client, store, ids = secondary_upload_library
    source = Path(store.get_video(ids[1])["video_path"])
    if block == "migration":
        client.app.state.storage_migrating.set()
    else:
        store.create_job("busy-import", "video_process", ids[0])
        store.update_job("busy-import", status=block)
    try:
        response = client.post(f"/api/videos/{ids[0]}/secondary-view/import", json={"path": str(source)})
        assert response.status_code == 409
        assert source.read_bytes() == b"synthetic camera 1"
        assert store.get_secondary_view(ids[0]) is None
    finally:
        client.app.state.storage_migrating.clear()


def test_local_secondary_failed_link_keeps_original_and_valid_copy(secondary_upload_library, monkeypatch):
    client, store, ids = secondary_upload_library
    source = Path(store.get_video(ids[1])["video_path"])

    def fail(*_args, **_kwargs):
        raise ValueError("synthetic link failure")

    monkeypatch.setattr(store, "set_secondary_view", fail)
    response = client.post(f"/api/videos/{ids[0]}/secondary-view/import", json={"path": str(source)})
    assert response.status_code == 400
    assert source.read_bytes() == b"synthetic camera 1"
    assert Path(store.get_video(ids[1])["video_path"]).read_bytes() == source.read_bytes()
    assert store.get_secondary_view(ids[0]) is None


@pytest.mark.parametrize("local", [False, True])
def test_secondary_import_hashes_only_source_and_verified_copy(secondary_upload_library, tmp_path, monkeypatch, local):
    client, store, ids = secondary_upload_library
    original_hash = store.file_hash
    paths = []

    def file_hash(path):
        paths.append(Path(path))
        return original_hash(path)

    monkeypatch.setattr(store, "file_hash", file_hash)
    if local:
        source = tmp_path / "local-camera.mp4"
        source.write_bytes(b"synthetic local secondary")
        response = client.post(f"/api/videos/{ids[0]}/secondary-view/import", json={"path": str(source)})
    else:
        response = upload_secondary(client, ids[0])
    assert response.status_code == 200, response.text
    assert len(paths) == (2 if local else 1)
    assert paths[0].suffix == ".mp4"
    if local:
        assert paths[1].suffix == ".part"


def test_local_secondary_import_disk_work_keeps_health_responsive(secondary_upload_library, monkeypatch):
    import httpx

    client, store, ids = secondary_upload_library
    entered, health_finished = Event(), Event()
    health_during_import = []
    original_register = api_main.register_managed_video

    def register(*args, **kwargs):
        entered.set()
        health_during_import.append(health_finished.wait(3))
        return original_register(*args, **kwargs)

    monkeypatch.setattr(api_main, "register_managed_video", register)
    source = store.get_video(ids[1])["video_path"]

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app),
                                    base_url="http://127.0.0.1") as requests:
            async def heartbeat():
                try:
                    assert await asyncio.to_thread(entered.wait, 5)
                    return await requests.get("/api/health")
                finally:
                    health_finished.set()

            return await asyncio.gather(
                requests.post(f"/api/videos/{ids[0]}/secondary-view/import", json={"path": source}),
                heartbeat(),
            )

    try:
        imported, health = asyncio.run(exercise())
    finally:
        health_finished.set()
    assert imported.status_code == health.status_code == 200
    assert health_during_import == [True]


def test_secondary_upload_waiting_for_import_lock_keeps_health_responsive(secondary_upload_library):
    import httpx

    client, _, ids = secondary_upload_library
    locked, health_finished = Event(), Event()
    health_during_import = []

    def hold_import_lock():
        with client.app.state.jobs._lock:
            locked.set()
            health_during_import.append(health_finished.wait(3))

    worker = Thread(target=hold_import_lock)
    worker.start()
    assert locked.wait(3)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app),
                                    base_url="http://127.0.0.1") as requests:
            async def heartbeat():
                # Give the upload a turn to reach its lock acquisition.
                await asyncio.sleep(0.05)
                try:
                    return await requests.get("/api/health")
                finally:
                    health_finished.set()

            return await asyncio.gather(
                requests.post("/api/videos/upload", params={
                    "filename": "secondary.mp4", "secondary_for": ids[0],
                }, content=b"synthetic concurrent upload"),
                heartbeat(),
            )

    try:
        uploaded, health = asyncio.run(exercise())
    finally:
        health_finished.set()
        worker.join(5)
    assert uploaded.status_code == 200, uploaded.text
    assert health.status_code == 200
    assert health_during_import == [True], "upload lock acquisition blocked the service event loop"


@pytest.mark.parametrize("phase", ["temporary_creation", "registration", "temporary_cleanup"])
def test_secondary_upload_disk_work_keeps_health_responsive(secondary_upload_library, monkeypatch, phase):
    import httpx

    client, store, ids = secondary_upload_library
    entered, health_finished = Event(), Event()
    health_during_disk_work, temporary_paths = [], []
    original_directory = api_main.TemporaryDirectory
    original_register = api_main.register_managed_video

    def pause():
        entered.set()
        health_during_disk_work.append(health_finished.wait(3))

    @contextmanager
    def directory(**kwargs):
        if phase == "temporary_creation":
            pause()
        with original_directory(**kwargs) as temporary:
            temporary_paths.append(Path(temporary))
            try:
                yield temporary
            finally:
                if phase == "temporary_cleanup":
                    pause()

    def register(*args, **kwargs):
        if phase == "registration":
            pause()
        return original_register(*args, **kwargs)

    monkeypatch.setattr(api_main, "TemporaryDirectory", directory)
    monkeypatch.setattr(api_main, "register_managed_video", register)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=client.app),
                                    base_url="http://127.0.0.1") as requests:
            async def heartbeat():
                try:
                    assert await asyncio.to_thread(entered.wait, 5)
                    return await requests.get("/api/health")
                finally:
                    health_finished.set()

            return await asyncio.gather(
                requests.post("/api/videos/upload", params={
                    "filename": "secondary.mp4", "secondary_for": ids[0],
                }, content=b"synthetic disk work upload"),
                heartbeat(),
            )

    try:
        uploaded, health = asyncio.run(exercise())
    finally:
        health_finished.set()
    assert uploaded.status_code == 200, uploaded.text
    assert health.status_code == 200
    assert health_during_disk_work == [True], f"{phase} blocked the service event loop"
    assert store.get_secondary_view(ids[0])["video_id"] == uploaded.json()["video_id"]
    assert temporary_paths and all(not path.exists() for path in temporary_paths)


@pytest.mark.parametrize("cancellation", ["asyncio", "anyio"])
def test_cancelled_secondary_upload_closes_file_before_removing_directory(
    secondary_upload_library, monkeypatch, cancellation,
):
    import anyio
    from starlette.requests import Request

    client, store, ids = secondary_upload_library
    original_directory, original_open = api_main.TemporaryDirectory, Path.open
    directories, contexts, files, closed_before_cleanup = [], [], [], []

    @contextmanager
    def directory(**kwargs):
        temporary = original_directory(**kwargs)
        directories.append(temporary)
        try:
            yield temporary.name
        finally:
            closed_before_cleanup.append(bool(files) and all(file.closed for file in files))
            temporary.cleanup()

    def make_directory(**kwargs):
        context = directory(**kwargs)
        contexts.append(context)  # Keep GC from masking skipped __exit__ calls.
        return context

    def open_file(path, *args, **kwargs):
        file = original_open(path, *args, **kwargs)
        if path.name == "secondary.mp4" and args == ("wb",):
            files.append(file)
        return file

    monkeypatch.setattr(api_main, "TemporaryDirectory", make_directory)
    monkeypatch.setattr(Path, "open", open_file)
    endpoint = next(route.endpoint for route in client.app.routes
                    if getattr(route, "path", None) == "/api/videos/upload")

    async def exercise():
        received = False
        scope = None

        async def receive():
            nonlocal received
            if not received:
                received = True
                return {"type": "http.request", "body": b"synthetic partial upload", "more_body": True}
            if cancellation == "asyncio":
                raise asyncio.CancelledError()
            scope.cancel()
            await anyio.lowlevel.checkpoint()
            raise AssertionError("cancelled stream continued")

        request = Request({"type": "http", "method": "POST"}, receive)
        if cancellation == "asyncio":
            with pytest.raises(asyncio.CancelledError):
                await endpoint(request, filename="secondary.mp4", secondary_for=ids[0])
        else:
            with anyio.CancelScope() as scope:
                await endpoint(request, filename="secondary.mp4", secondary_for=ids[0])
            assert scope.cancelled_caught

    try:
        asyncio.run(exercise())
        assert files and all(file.closed for file in files)
        assert closed_before_cleanup == [True]
        assert directories and all(not Path(directory.name).exists() for directory in directories)
        assert store.get_secondary_view(ids[0]) is None
        assert len(store.list_videos(include_secondary=True)) == 3
    finally:
        for file in files:
            file.close()
        for temporary in directories:
            temporary.cleanup()


def test_secondary_upload_stays_out_of_library_counts_search_and_folder_batches(secondary_upload_library):
    client, store, ids = secondary_upload_library
    folder = store.create_folder("Synthetic course")
    store.set_video_folder(ids[0], folder)
    response = upload_secondary(client, ids[0])
    assert response.status_code == 200, response.text
    secondary = response.json()["video"]["id"]
    assert response.json()["secondary_view"]["video_id"] == secondary
    assert store.get_video(secondary)["is_secondary"] == 1
    assert {row["id"] for row in store.list_videos()} == set(ids)
    assert {row["id"] for row in client.get("/api/videos").json()} == set(ids)
    assert client.get(f"/api/videos/{secondary}/stream").content == b"synthetic secondary upload"
    store.set_video_folder(secondary, folder)
    assert store.get_folder(folder)["video_count"] == 1
    assert [row["id"] for row in store.list_folder_videos(folder, recursive=True)] == [ids[0]]
    listing = client.get("/api/library", params={"folder_id": folder}).json()["items"]
    assert [item["video"]["id"] for item in listing] == [ids[0]]
    assert client.post(f"/api/folders/{folder}/process").json()["video_ids"] == [ids[0]]
    reordered = client.post("/api/library/reorder", json={
        "parent_id": folder, "ordered_items": [{"type": "video", "id": ids[0]}],
        "previous_items": [{"type": "video", "id": ids[0]}],
    })
    assert reordered.status_code == 200, reordered.text
    assert not store.has_transcript(secondary)
    assert not store.list_recent_jobs()
    store.mark_transcribed(secondary, [TranscriptSegment(1, 0, 1000, "secondary-only-search")])
    assert client.get("/api/library/search", params={"q": "secondary-only-search"}).json()["total"] == 0


def test_secondary_settings_recycles_the_dedicated_recording_and_records_undo(secondary_upload_library):
    client, store, ids = secondary_upload_library
    primary = ids[0]
    first = upload_secondary(client, primary).json()
    repeated = upload_secondary(client, primary).json()
    assert first["secondary_view"] == repeated["secondary_view"]
    assert repeated["existed"]
    secondary = first["video"]["id"]
    original = Path(first["video"]["video_path"])
    expected = original.read_bytes()
    store.set_secondary_view_offset(primary, 123, True)
    response = client.delete(f"/api/videos/{primary}/secondary-view")
    assert response.status_code == 200, response.text
    reopened = VideoStore(store.path)
    assert reopened.get_video(primary) is not None
    assert reopened.get_video(secondary) is None
    assert not original.exists()
    assert client.get("/api/library/undo/latest").json()["operation_id"] == response.json()["operation_id"]
    undo = client.post("/api/library/undo")
    assert undo.status_code == 200, undo.text
    assert original.read_bytes() == expected
    view = reopened.get_secondary_view(primary)
    assert (view["video_id"], view["offset_ms"], view["use_primary_audio"]) == (secondary, 123, 1)
    redo = client.post("/api/library/redo")
    assert redo.status_code == 200, redo.text
    assert reopened.get_secondary_view(primary) is None
    assert reopened.get_video(secondary) is None
    assert not original.exists()


@pytest.mark.parametrize("as_ordinary", [False, True])
def test_secondary_settings_only_unlinks_shared_or_ordinary_recordings(secondary_upload_library, as_ordinary):
    client, store, ids = secondary_upload_library
    primary, other, normal = ids
    if as_ordinary:
        secondary = normal
        store.set_secondary_view(primary, secondary)
    else:
        secondary = upload_secondary(client, primary).json()["video"]["id"]
    store.set_secondary_view(other, secondary)
    original = Path(store.get_video(secondary)["video_path"])
    response = client.delete(f"/api/videos/{primary}/secondary-view")
    assert response.json() == {"removed": True}
    assert store.get_secondary_view(primary) is None
    assert store.get_secondary_view(other)["video_id"] == secondary
    assert store.get_video(secondary) is not None and original.is_file()
    assert client.get("/api/library/undo/latest").json()["kind"] == "secondary_binding"
    assert client.post("/api/library/undo").is_success
    assert store.get_secondary_view(primary)["video_id"] == secondary
    assert client.post("/api/library/redo").is_success
    assert store.get_secondary_view(primary) is None
    assert store.get_secondary_view(other)["video_id"] == secondary
    assert original.is_file()


def test_secondary_undo_keeps_new_owner_binding_and_redo_cannot_delete_it(secondary_upload_library):
    client, store, ids = secondary_upload_library
    primary, newer, _ = ids
    old = upload_secondary(client, primary).json()["video"]["id"]
    assert client.delete(f"/api/videos/{primary}/secondary-view").status_code == 200
    store.set_secondary_view(primary, newer, 456)
    assert client.post("/api/library/undo").status_code == 200
    assert store.get_video(old) is not None
    assert store.get_secondary_view(primary)["video_id"] == newer
    latest = client.get("/api/library/redo/latest").json()
    assert client.post("/api/library/redo").status_code == 409
    assert client.get("/api/library/redo/latest").json() == latest
    assert store.get_secondary_view(primary)["video_id"] == newer


def test_secondary_upload_preserves_existing_primary_and_explicit_normal_import_promotes(secondary_upload_library):
    client, store, ids = secondary_upload_library
    normal = Path(store.get_video(ids[1])["video_path"]).read_bytes()
    linked = upload_secondary(client, ids[0], normal)
    assert linked.status_code == 200, linked.text
    assert linked.json()["secondary_view"]["video_id"] == ids[1]
    assert store.get_video(ids[1])["is_secondary"] == 0
    hidden = upload_secondary(client, ids[0]).json()["video"]["id"]
    promoted = client.post("/api/videos/upload", params={"filename": "secondary.mp4"},
                           content=b"synthetic secondary upload")
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["video"]["id"] == hidden
    assert store.get_video(hidden)["is_secondary"] == 0
    assert hidden in {row["id"] for row in VideoStore(store.path).list_videos()}
    assert store.get_secondary_view(ids[0])["video_id"] == hidden


def test_secondary_upload_rejects_main_recording_and_missing_parent_without_registration(secondary_upload_library):
    client, store, ids = secondary_upload_library
    before = dict(store.get_video(ids[0]))
    content = Path(before["video_path"]).read_bytes()
    assert upload_secondary(client, ids[0], content).status_code == 400
    assert dict(store.get_video(ids[0])) == before
    assert upload_secondary(client, 999).status_code == 404
    assert len(store.list_videos(include_secondary=True)) == 3
    assert store.get_secondary_view(ids[0]) is None


@pytest.mark.parametrize("independent_study", [False, True])
def test_legacy_secondary_migration_hides_unused_uploads_and_keeps_study_data(secondary_library, independent_study):
    _, store, ids = secondary_library
    store.set_secondary_view(ids[0], ids[1], 123)
    if independent_study:
        store.mark_transcribed(ids[1], [TranscriptSegment(1, 0, 1000, "Independent study")])
    with store.connect() as connection:
        connection.execute("ALTER TABLE videos DROP COLUMN is_secondary")
    for _ in range(2):
        store = VideoStore(store.path)
        assert bool(store.get_video(ids[1])["is_secondary"]) is not independent_study
        assert (ids[1] in {row["id"] for row in store.list_videos()}) is independent_study
        assert store.get_secondary_view(ids[0])["offset_ms"] == 123
        assert Path(store.get_video(ids[1])["video_path"]).is_file()


@pytest.mark.skipif(os.name != "nt", reason="Windows file sharing semantics")
def test_delete_secondary_with_open_stream_reports_retry_and_preserves_attachment(secondary_upload_library):
    client, store, ids = secondary_upload_library
    primary = ids[0]
    secondary = upload_secondary(client, primary).json()["video"]["id"]
    original = Path(store.get_video(secondary)["video_path"])
    stream = api_main._iter_file(original, 0, original.stat().st_size - 1, chunk_size=1)
    endpoint = f"/api/videos/{primary}/secondary-view"
    history = client.get("/api/library/undo/latest").json()
    try:
        assert next(stream) == b"s"
        blocked = client.delete(endpoint)
        assert blocked.status_code == 409
        assert "再点删除" in blocked.json()["detail"]
        assert original.read_bytes() == b"synthetic secondary upload"
        assert store.get_secondary_view(primary)["video_id"] == secondary
        assert client.get("/api/library/undo/latest").json() == history
    finally:
        stream.close()
    deleted = client.delete(endpoint)
    assert deleted.status_code == 200, deleted.text
    assert not original.exists()
    assert client.post("/api/library/undo").status_code == 200
    assert original.read_bytes() == b"synthetic secondary upload"
