"""The desktop path button opens only the running service's video-library folder."""

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

import api.main as api
from classcue.desktop import runtime
from classcue.storage.application_data_migration import journal_path
from classcue.video_store import VideoStore
from scripts import desktop_app


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    project = tmp_path / "ClassCue"
    store = VideoStore(tmp_path / "library" / "project.db")
    monkeypatch.setattr(api, "DIRECTORY_PROJECT_ROOT", project)
    app = api.create_app(store)
    services = runtime.Services(project)
    services.origin = "http://127.0.0.1:8765"
    client = TestClient(app, base_url=services.origin)

    def request(url):
        assert url.startswith(services.origin + "/")
        response = client.get(urlsplit(url).path)
        response.raise_for_status()
        return response.json()

    identity = request(services.origin + "/api/health")
    runtime.atomic_json(project / ".runtime" / "frontend_state.json", identity)
    monkeypatch.setattr(runtime, "http_json", request)
    lifecycle = SimpleNamespace(services=services, ready=True, starting=False, exiting=False)
    window = SimpleNamespace(get_current_url=Mock(return_value=services.origin + "/settings"))
    native = desktop_app.NativeAPI(lifecycle, SimpleNamespace(window=window, boot_origin="about:blank"))
    explorer = Mock()
    monkeypatch.setattr(desktop_app.os, "startfile", explorer, raising=False)
    yield SimpleNamespace(native=native, lifecycle=lifecycle, project=project, store=store,
                          window=window, explorer=explorer, client=client)
    client.close()
    app.state.jobs.shutdown(wait=True)


def test_opens_effective_directory_on_each_click_and_creates_only_its_leaf(desktop, tmp_path):
    default = Path(desktop.store.path).parent / "videos"
    assert not default.exists()
    assert desktop.native.open_video_library() == {"ok": True}
    desktop.explorer.assert_called_once_with(str(default), "explore")
    assert default.is_dir()

    media = tmp_path / "新的存储目录"
    media.mkdir()
    config = desktop.project / "data" / "asr_storage.json"
    config.parent.mkdir(exist_ok=True)
    config.write_text(json.dumps({"media_storage_root": str(media)}), encoding="utf-8")
    current = desktop.client.get("/api/settings/directories").json()["video_library_dir"]
    assert current == str(media / "videos")
    desktop.native.open_video_library()
    desktop.explorer.assert_called_with(current, "explore")
    assert (media / "videos").is_dir()
    with pytest.raises(TypeError):
        desktop.native.open_video_library(str(default))


@pytest.mark.parametrize("problem", ["external-page", "not-ready", "wrong-instance", "media-migration",
                                      "app-migration", "not-directory", "access-denied"])
def test_refuses_unavailable_or_untrusted_locations(desktop, problem):
    folder = Path(desktop.store.path).parent / "videos"
    if problem == "external-page":
        desktop.window.get_current_url.return_value = "https://example.invalid/settings"
    elif problem == "not-ready":
        desktop.lifecycle.ready = False
    elif problem == "wrong-instance":
        runtime.atomic_json(desktop.project / ".runtime" / "frontend_state.json",
                            {"library_id": "not-this-library", "instance_id": "other"})
    elif problem == "media-migration":
        desktop.store.create_job("migration", "storage_migration")
    elif problem == "app-migration":
        runtime.atomic_json(journal_path(desktop.project), {"status": "copying"})
    elif problem == "not-directory":
        folder.write_text("keep", encoding="utf-8")
    else:
        desktop.explorer.side_effect = PermissionError("not allowed")
    with pytest.raises((RuntimeError, PermissionError)):
        desktop.native.open_video_library()
    if problem == "access-denied":
        desktop.explorer.assert_called_once_with(str(folder), "explore")
    else:
        desktop.explorer.assert_not_called()
    if problem == "not-directory":
        assert folder.read_text(encoding="utf-8") == "keep"


def test_directory_link_is_not_opened(desktop, tmp_path):
    folder = Path(desktop.store.path).parent / "videos"
    elsewhere = tmp_path / "other"
    elsewhere.mkdir()
    if os.name == "nt":
        # A same-volume junction does not require symlink privileges on Windows.
        subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(folder), str(elsewhere)],
                       check=True, capture_output=True)
    else:
        folder.symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(RuntimeError, match="无法打开当前视频库"):
        desktop.native.open_video_library()
    desktop.explorer.assert_not_called()


def test_open_does_not_recreate_a_moved_registered_video_library(desktop, tmp_path):
    import av
    from PIL import Image

    source = tmp_path / "lesson.mp4"
    with av.open(str(source), "w") as video:
        stream = video.add_stream("mpeg4", rate=5)
        stream.width = stream.height = 32
        stream.pix_fmt = "yuv420p"
        for packet in stream.encode(av.VideoFrame.from_image(Image.new("RGB", (32, 32)))):
            video.mux(packet)
        for packet in stream.encode():
            video.mux(packet)
    original = source.read_bytes()
    receipt = desktop.client.post("/api/videos/imports")
    assert receipt.status_code == 200, receipt.text
    imported = desktop.client.post("/api/videos/register", json={
        "path": str(source), "operation_id": receipt.json()["id"],
    })
    assert imported.status_code == 200, imported.text
    stored = Path(imported.json()["video"]["video_path"])
    assert desktop.client.get("/api/library/status").json()["video_count"] == 1
    folder = Path(desktop.client.get("/api/settings/directories").json()["video_library_dir"])
    relative = stored.relative_to(folder)
    renamed = tmp_path / "moved-library"
    folder.rename(renamed)
    with pytest.raises(RuntimeError, match="不会重新创建空目录"):
        desktop.native.open_video_library()
    desktop.explorer.assert_not_called()
    assert not folder.exists()
    assert (renamed / relative).read_bytes() == original


def test_a_secondary_only_registration_is_not_an_empty_library(desktop, tmp_path):
    folder = Path(desktop.store.path).parent / "videos"
    folder.mkdir()
    stored = folder / "alternate-view.mp4"
    stored.write_bytes(b"synthetic alternate-view fixture")
    desktop.store.create_video("test-secondary", stored.name, str(stored), "", 1000, secondary_only=True)
    assert desktop.client.get("/api/library/status").json()["video_count"] == 0
    folder.rename(tmp_path / "moved-secondary-library")
    with pytest.raises(RuntimeError, match="不会重新创建空目录"):
        desktop.native.open_video_library()
    assert not folder.exists()
    desktop.explorer.assert_not_called()
