import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
import httpx
from starlette.requests import Request

import api.main as api_main
from classcue.video_processing import pipeline as video_pipeline
from classcue.core import TranscriptSegment
from classcue.video_import.operation import ImportOperation
from classcue.video_store import VideoStore


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setattr(api_main, "DIRECTORY_PROJECT_ROOT", tmp_path / "application")
    monkeypatch.setattr(video_pipeline, "video_duration_ms", lambda _: 1000)
    store = VideoStore(tmp_path / "library" / "project.db")
    source = tmp_path / "original.mp4"
    source.write_bytes(b"synthetic video")
    app = api_main.create_app(store)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, app=app, store=store, source=source,
                              root=store.path.parent / "videos")


def reserve(library):
    response = library.client.post("/api/videos/imports")
    assert response.status_code == 200, response.text
    identity = response.json()["id"]
    return library.app.state.video_imports.get(identity, library.store.path)


def send(library, operation):
    return library.client.post("/api/videos/register", json={
        "path": str(library.source), "operation_id": operation.id,
    })


def state(library, operation):
    response = library.client.get(f"/api/videos/imports/{operation.id}")
    assert response.status_code == 200, response.text
    return response.json()


def test_controlled_path_import_defaults_to_move_and_keeps_queryable_result(library):
    original = library.source.read_bytes()
    operation = reserve(library)
    response = send(library, operation)
    assert response.status_code == 200, response.text
    result = response.json()
    assert Path(result["video"]["video_path"]).read_bytes() == original
    assert not library.source.exists()
    assert state(library, operation)["status"] == "succeeded"
    assert state(library, operation)["result"] == result
    pending = library.client.get("/api/videos/imports").json()
    assert [item["id"] for item in pending] == [operation.id]
    assert pending[0]["filename"] == library.source.name
    assert library.client.post(f"/api/videos/imports/{operation.id}/acknowledge").status_code == 200
    assert library.client.get("/api/videos/imports").json() == []
    assert state(library, operation)["result"] == result
    again = library.client.post("/api/videos/register", json={
        "path": str(library.source), "filename": "different", "operation_id": operation.id,
    })
    assert again.status_code == 409
    assert len(library.store.list_videos()) == 1
    assert state(library, operation)["result"] == result


@pytest.mark.parametrize("controlled", [False, True])
def test_invalid_display_name_is_rejected_before_moving_source(library, controlled):
    operation = reserve(library) if controlled else None
    response = library.client.post("/api/videos/register", json={
        "path": str(library.source), "display_name": "   ",
        **({"operation_id": operation.id} if operation else {}),
    })
    assert response.status_code == 422
    assert library.source.read_bytes() == b"synthetic video"
    assert not library.store.list_videos()
    assert not list(library.root.rglob("*.mp4"))


def test_cancel_before_copy_prevents_late_request_from_starting(library):
    operation = reserve(library)
    cancelled = library.client.post(f"/api/videos/imports/{operation.id}/cancel")
    assert cancelled.json()["status"] == "cancelled"
    assert send(library, operation).status_code == 409
    assert library.source.is_file()
    assert not library.store.list_videos()
    assert not list(library.root.rglob("*.part"))
    assert not list(library.root.rglob("*.mp4"))


@pytest.mark.parametrize("phase", ["hash", "copy", "verify", "media", "publish", "commit"])
def test_cancel_waits_for_safe_boundary_and_preserves_only_committed_video(library, monkeypatch, phase):
    copy_block = 4 * 1024 * 1024
    if phase == "copy":
        # Only this phase needs an on-disk checkpoint between two writes.
        library.source.write_bytes(b"x" * (copy_block + 1))
    operation = reserve(library)
    unrelated = library.root / "unrelated.keep"
    unrelated.write_bytes(b"do not remove")
    paused, release = Event(), Event()
    stopped = False

    def pause():
        nonlocal stopped
        if not stopped:
            stopped = True
            paused.set()
            assert release.wait(10)

    checkpoint = operation.checkpoint
    file_hash = operation.file_hash
    begin_commit = operation.begin_commit
    create_video = library.store.create_video
    duration = video_pipeline.video_duration_ms

    def check_copy():
        if phase == "copy" and any(path.stat().st_size >= copy_block
                                   for path in library.root.rglob("*.part")):
            pause()
        checkpoint()

    def check_verification(path):
        if ((phase == "verify" and path.suffix == ".part")
                or (phase == "hash" and path == library.source)):
            pause()
        return file_hash(path)

    def check_commit():
        if phase == "publish":
            pause()
        begin_commit()

    def commit(*args, **kwargs):
        if phase == "commit":
            pause()
        return create_video(*args, **kwargs)

    def check_media(path):
        if phase == "media":
            pause()
        return duration(path)

    monkeypatch.setattr(operation, "checkpoint", check_copy)
    monkeypatch.setattr(operation, "file_hash", check_verification)
    monkeypatch.setattr(operation, "begin_commit", check_commit)
    monkeypatch.setattr(library.store, "create_video", commit)
    monkeypatch.setattr(video_pipeline, "video_duration_ms", check_media)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(send, library, operation)
        try:
            assert paused.wait(10), phase
            assert library.source.is_file()
            assert not library.store.list_videos()
            if phase == "copy":
                assert 0 < sum(path.stat().st_size for path in library.root.rglob("*.part")) < library.source.stat().st_size
            cancelled = library.client.post(f"/api/videos/imports/{operation.id}/cancel")
            assert cancelled.status_code == 200
            assert cancelled.json()["status"] == "cancelling"
            assert not future.done()
        finally:
            release.set()
        response = future.result(timeout=15)
    final = state(library, operation)
    assert not list(library.root.rglob("*.part"))
    assert unrelated.read_bytes() == b"do not remove"
    if phase == "commit":
        assert response.status_code == 200, response.text
        assert final["status"] == "succeeded"
        assert len(library.store.list_videos()) == 1
        assert Path(final["result"]["video"]["video_path"]).read_bytes() == b"synthetic video"
        assert not library.source.exists()
    else:
        assert library.source.is_file()
        assert response.status_code == 409, response.text
        assert final["status"] == "cancelled"
        assert final["result"] is None
        assert not library.store.list_videos()
        assert not list(library.root.rglob("*.mp4"))
        assert not [path for path in library.root.iterdir() if path.is_dir()]


def test_cancel_does_not_wait_for_the_jobs_lock(library):
    operation = reserve(library)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with library.app.state.jobs._lock:
            future = pool.submit(send, library, operation)
            for _ in range(100):
                if operation.status == "running":
                    break
                Event().wait(0.01)
            assert operation.status == "running"
            assert library.client.post(f"/api/videos/imports/{operation.id}/cancel").status_code == 200
            assert future.result(timeout=5).status_code == 409
    assert state(library, operation)["status"] == "cancelled"
    assert library.source.is_file()
    assert not library.store.list_videos()


def test_failed_cancel_cleanup_blocks_new_import_until_retry_removes_partial(library, monkeypatch):
    # The write must reach the temporary file before the cancellation checkpoint.
    library.source.write_bytes(b"x" * (128 * 1024))
    operation = reserve(library)
    paused, release = Event(), Event()
    checkpoint = operation.checkpoint
    unlink = Path.unlink
    denied = []

    def check():
        if not paused.is_set() and any(path.stat().st_size for path in library.root.rglob("*.part")):
            paused.set()
            assert release.wait(10)
        checkpoint()

    def deny_first(path, *args, **kwargs):
        if path.suffix == ".part" and not denied:
            denied.append(path)
            raise PermissionError("synthetic temporary file lock")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(operation, "checkpoint", check)
    monkeypatch.setattr(Path, "unlink", deny_first)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(send, library, operation)
        try:
            assert paused.wait(10)
            assert library.client.post(f"/api/videos/imports/{operation.id}/cancel").status_code == 200
        finally:
            release.set()
        assert future.result(timeout=15).status_code == 409
    failed = state(library, operation)
    assert failed["status"] == "cleanup_failed"
    assert failed["remaining_bytes"] > 0
    assert failed["cleanup_errors"][0]["filename"].endswith(".part")
    assert library.client.get("/api/videos/imports").json()[0]["status"] == "cleanup_failed"
    assert library.client.post(f"/api/videos/imports/{operation.id}/acknowledge").status_code == 409
    assert denied[0].is_file()
    assert library.client.post("/api/videos/imports").status_code == 409
    assert library.client.post("/api/videos/register", json={"path": str(library.source)}).status_code == 409
    assert not library.store.list_videos()
    recovered = library.client.post(f"/api/videos/imports/{operation.id}/cleanup")
    assert recovered.status_code == 200
    assert recovered.json()["status"] == "cancelled"
    assert recovered.json()["remaining_bytes"] == 0
    assert not denied[0].exists()
    assert library.source.is_file()
    assert library.client.post("/api/videos/imports").status_code == 200


def test_partial_upload_cancellation_closes_writer_and_removes_upload_directory(library):
    operation = reserve(library)
    endpoint = next(route.endpoint for route in library.app.routes
                    if getattr(route, "path", None) == "/api/videos/upload")

    async def exercise():
        delivered = False
        stalled = asyncio.Event()

        async def receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": b"partial synthetic upload", "more_body": True}
            await stalled.wait()
            return {"type": "http.request", "body": b"", "more_body": False}

        task = asyncio.create_task(endpoint(
            Request({"type": "http", "method": "POST"}, receive),
            filename="camera.mp4", secondary_for=None, operation_id=operation.id,
        ))
        for _ in range(100):
            if delivered and list(library.root.glob("classroom-upload-*")):
                await asyncio.sleep(0.02)
                break
            await asyncio.sleep(0.01)
        assert delivered
        operation.cancel()
        with pytest.raises(HTTPException) as error:
            await asyncio.wait_for(task, 10)
        assert error.value.status_code == 409

    asyncio.run(exercise())
    assert state(library, operation)["status"] == "cancelled"
    assert not list(library.root.glob("classroom-upload-*"))
    assert not list(library.root.rglob("*.mp4"))
    assert not library.store.list_videos()


@pytest.mark.parametrize("secondary", [False, True])
@pytest.mark.parametrize("controlled", [False, True])
def test_browser_video_upload_is_rejected_before_read_staging_or_receipt_change(library, monkeypatch, secondary, controlled):
    client = library.client
    target = {}
    if secondary:
        target["secondary_for"] = library.store.create_video("primary", "primary.mp4", str(library.source),
                                                             str(library.source.with_suffix(".wav")), 1000)
    receipt = None
    params = {"filename": "camera.mp4", **target}
    if controlled:
        reserved = client.post("/api/videos/imports", params=params)
        reserved.raise_for_status()
        receipt = reserved.json()
        params["operation_id"] = receipt["id"]
    root_existed = library.root.exists()

    def no_staging(*args, **kwargs):
        pytest.fail("web video uploads must not create a staging directory")

    def unread_body():
        pytest.fail("web video uploads must be rejected before consuming the request body")
        yield b"unused"

    monkeypatch.setattr(api_main, "TemporaryDirectory", no_staging)
    monkeypatch.setattr(api_main, "mkdtemp", no_staging)
    response = client.post("/api/videos/upload", params=params, content=unread_body(), headers={
        "Origin": str(client.base_url).rstrip("/"), "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty",
    })
    assert response.status_code == 403
    assert response.json() == {"detail": "请在 ClassCue-AI 桌面应用中导入视频"}
    assert library.root.exists() == root_existed
    assert not list(library.root.glob("classroom-upload-*"))
    assert len(library.store.list_videos()) == int(secondary)
    if secondary:
        assert library.store.get_secondary_view(target["secondary_for"]) is None
    if receipt is not None:
        assert client.get(f"/api/videos/imports/{receipt['id']}").json() == receipt


@pytest.mark.parametrize("caller", ["origin-header", "node-fetch"])
def test_programmatic_upload_keeps_the_existing_api(library, caller):
    client = library.client
    headers = ({"Origin": str(client.base_url).rstrip("/"), "User-Agent": "ClassCue import client"}
               if caller == "origin-header" else {"Sec-Fetch-Mode": "cors", "User-Agent": "node"})
    response = client.post("/api/videos/upload", params={"filename": "archive.mp4"},
                           headers=headers, content=library.source.read_bytes())
    assert response.status_code == 200, response.text
    assert Path(response.json()["video"]["video_path"]).read_bytes() == library.source.read_bytes()
    assert not response.json()["existed"]


def test_lost_upload_response_is_queryable_and_retry_preserves_one_video_and_learning(library, monkeypatch):
    operation = reserve(library)
    handle_request = library.client._transport.handle_request
    lost = False

    def drop_successful_response(request):
        nonlocal lost
        response = handle_request(request)
        if request.url.path == "/api/videos/upload" and response.status_code == 200 and not lost:
            lost = True
            response.close()
            raise httpx.ReadError("synthetic successful response lost", request=request)
        return response

    monkeypatch.setattr(library.client._transport, "handle_request", drop_successful_response)
    with pytest.raises(httpx.ReadError, match="response lost"):
        library.client.post("/api/videos/upload", params={
            "filename": "camera.mp4", "operation_id": operation.id,
        }, content=library.source.read_bytes())
    assert not list(library.root.glob("classroom-upload-*"))
    queried = state(library, operation)
    assert queried["status"] == "succeeded"
    identity = queried["result"]["video_id"]
    folder = library.store.create_folder("saved course")
    library.store.set_video_folder(identity, folder)
    library.store.update_video_display_name(identity, "saved title")
    library.store.mark_transcribed(identity, [TranscriptSegment(1, 0, 1000, "saved learning")])
    retry = reserve(library)
    response = library.client.post("/api/videos/upload", params={
        "filename": "another-name.mp4", "operation_id": retry.id,
    }, content=library.source.read_bytes())
    assert response.status_code == 200, response.text
    assert response.json()["existed"]
    assert response.json()["video_id"] == identity
    assert library.store.get_video(identity)["display_name"] == "saved title"
    assert library.store.get_video(identity)["library_folder_id"] == folder
    assert library.store.get_segments(identity)[0].text == "saved learning"
    assert len(library.store.list_videos()) == 1
    assert library.source.is_file()
    assert not list(library.root.glob("classroom-upload-*"))


def test_pending_imports_are_scoped_to_the_current_library_and_keep_unconfirmed_results(library, tmp_path):
    own = reserve(library)
    foreign = library.app.state.video_imports.create(tmp_path / "another" / "project.db", tmp_path / "another" / "videos")
    assert [item["id"] for item in library.client.get("/api/videos/imports").json()] == [own.id]
    assert library.client.get(f"/api/videos/imports/{foreign.id}").status_code == 404
    assert library.client.post(f"/api/videos/imports/{own.id}/acknowledge").status_code == 409
    assert library.client.post(f"/api/videos/imports/{own.id}/cancel").status_code == 200
    assert library.client.get("/api/videos/imports").json()[0]["status"] == "cancelled"
    assert library.client.post(f"/api/videos/imports/{own.id}/acknowledge").status_code == 200
    assert library.client.get("/api/videos/imports").json() == []


def test_post_commit_receipt_error_then_retry_preserves_the_video_and_learning(library, monkeypatch):
    operation = reserve(library)
    committed = operation.committed

    def fail_receipt(*args):
        committed(*args)
        raise OSError("synthetic receipt failed after commit")

    monkeypatch.setattr(operation, "committed", fail_receipt)
    first = send(library, operation)
    assert first.status_code == 200, first.text
    identity = first.json()["video_id"]
    assert "receipt failed" in first.json()["video"]["storage_warning"]
    library.store.mark_transcribed(identity, [TranscriptSegment(1, 0, 1000, "saved learning")])
    library.store.update_video_display_name(identity, "keep this title")
    folder = library.store.create_folder("saved course")
    library.store.set_video_folder(identity, folder)
    second = send(library, reserve(library))
    assert second.status_code == 200, second.text
    assert second.json()["existed"]
    assert second.json()["video_id"] == identity
    assert len(library.store.list_videos()) == 1
    assert library.store.get_video(identity)["display_name"] == "keep this title"
    assert library.store.get_video(identity)["library_folder_id"] == folder
    assert library.store.get_segments(identity)[0].text == "saved learning"
    assert Path(second.json()["video"]["video_path"]).read_bytes() == library.source.read_bytes()
    assert library.source.is_file()


def test_missing_file_recovery_preserves_identity_folder_and_learning_results(library):
    backup = library.source.read_bytes()
    first = send(library, reserve(library)).json()
    video_id = first["video_id"]
    folder_id = library.store.create_folder("synthetic course")
    library.store.set_video_folder(video_id, folder_id)
    library.store.update_video_display_name(video_id, "saved name")
    library.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "synthetic transcript")])
    Path(first["video"]["video_path"]).unlink()
    assert not library.source.exists()
    library.source.write_bytes(backup)  # User supplies a fresh source for recovery.
    operation = reserve(library)
    response = send(library, operation)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["video_id"] == video_id
    assert result["existed"]
    assert "已恢复“saved name”" in result["video"]["storage_warning"]
    assert library.store.get_video(video_id)["library_folder_id"] == folder_id
    assert library.store.get_segments(video_id)[0].text == "synthetic transcript"
    assert Path(result["video"]["video_path"]).read_bytes() == library.source.read_bytes()
    assert library.source.is_file()
    assert len(library.store.list_videos()) == 1


def test_post_registration_error_keeps_the_committed_library_file(library, monkeypatch):
    digest = library.store.file_hash(library.source)
    identity = library.store.create_video(
        digest, "saved.mp4", str(library.root / digest / "saved.mp4"), "", 1000,
        secondary_only=True,
    )

    def fail(_identity):
        raise ValueError("synthetic post-commit promotion failure")

    monkeypatch.setattr(library.store, "promote_secondary_video", fail)
    operation = reserve(library)
    response = send(library, operation)
    assert response.status_code == 200, response.text
    assert response.json()["video_id"] == identity
    assert "收尾未完成" in response.json()["video"]["storage_warning"]
    assert state(library, operation)["status"] == "succeeded"
    managed = Path(library.store.get_video(identity)["video_path"])
    assert managed.read_bytes() == library.source.read_bytes()
    assert library.source.is_file()


def test_cleanup_does_not_delete_a_file_replaced_by_another_operation(library):
    operation = reserve(library)
    temporary = library.root / "owned.part"
    temporary.write_bytes(b"owned")
    operation.own(temporary)
    replacement = library.root / "other.part"
    replacement.write_bytes(b"other operation")
    replacement.replace(temporary)
    operation.cancel()
    result = operation.finish()
    assert result["status"] == "cleanup_failed"
    assert temporary.read_bytes() == b"other operation"
    assert "身份已变化" in result["cleanup_errors"][0]["error"]
