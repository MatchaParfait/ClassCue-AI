from __future__ import annotations

import importlib
import threading
import time

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from classcue.ai_connection.provider import ProviderProfile, ProviderSettings
from classcue.question_evidence.analysis import QuestionMaterial
from tests.test_question_analysis import FakeModel, add_slide, questions


def wait(client, job_id):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = client.get("/api/jobs/" + job_id).json()
        if result["status"] not in {"queued", "running"}:
            return result
        time.sleep(.02)
    pytest.fail("Synthetic question job did not complete")


@pytest.fixture
def api(questions, monkeypatch):
    repo, marker, video = questions
    # These tests exercise API routes independently of the desktop SPA fallback.
    monkeypatch.setattr("classcue.desktop.frontend_host.mount_frontend", lambda *_: None)
    module = importlib.import_module("api.questions")
    settings = ProviderSettings(profile=ProviderProfile(model="fake-vision", base_url="https://model.example/v1"))
    monkeypatch.setattr(module, "load_provider_settings", lambda: settings)
    monkeypatch.setattr(module, "resolve_interface_key", lambda *_: "synthetic-key")

    class Model(FakeModel):
        calls = 0

        def __init__(self, *_args):
            super().__init__()

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def analyze(self, snapshot, images):
            Model.calls += 1
            return super().analyze(snapshot, images)

    monkeypatch.setattr(module, "QuestionModel", Model)
    with TestClient(create_app(repo.store)) as client:
        yield client, repo, marker, video, Model


def test_material_read_write_and_analysis_are_marker_scoped(api):
    client, repo, marker, video, model = api
    url = f"/api/markers/{marker}/question"
    assert client.get(url).status_code == 200
    assert model.calls == 0
    other = repo.store.add_marker(video, 5000, 9000, "其他考点", "", "", "重点", .7)
    assert client.put(url, json={"text": "已知关系模式和依赖，求候选键", "slide_ids": []}).status_code == 200
    assert client.get(f"/api/markers/{other}/question").json()["material"]["text"] == ""
    started = client.post(url + "/analyze")
    assert started.status_code == 202
    assert wait(client, started.json()["job_id"])["status"] == "completed"
    state = client.get(url).json()
    assert state["runs"][0]["target"]["requirements"][0]["depth"] == "example"
    assert "synthetic-key" not in str(state)
    assert client.get(f"/api/markers/{other}/question").json()["runs"] == []


def test_invalid_inputs_and_cross_video_slide_rejected_without_model(api, tmp_path):
    client, repo, marker, _, model = api
    url = f"/api/markers/{marker}/question"
    other = repo.store.create_video("other", "other.mp4", "other.mp4", "other.wav", 10000)
    slide = add_slide(repo, other, tmp_path / "slides")
    assert client.put(url, json={"slide_ids": [slide]}).status_code == 400
    for payload in [{"slide_ids": [True]}, {"slide_ids": [1, 1]}, {"path": "private.png"}, {"text": "x" * 12001}]:
        assert client.put(url, json=payload).status_code == 422
    assert client.get("/api/markers/999/question").status_code == 404
    assert model.calls == 0


def test_question_analysis_uses_existing_global_job_lock(api):
    client, repo, marker, video, model = api
    release, entered = threading.Event(), threading.Event()

    def operation(*_):
        entered.set()
        assert release.wait(5)

    job = client.app.state.jobs.submit("synthetic", video, operation)
    try:
        assert entered.wait(3)
        assert client.post(f"/api/markers/{marker}/question/analyze").status_code == 409
        assert client.put(f"/api/markers/{marker}/question", json={"text": "new"}).status_code == 409
        assert model.calls == 0
    finally:
        release.set()
        wait(client, job)


def test_missing_selected_image_does_not_submit_job(api, tmp_path):
    client, repo, marker, video, model = api
    slide = add_slide(repo, video, tmp_path / "different-root")
    repo.save_material(marker, QuestionMaterial(slide_ids=[slide]))
    result = client.post(f"/api/markers/{marker}/question/analyze")
    assert result.status_code == 400
    assert "图片" in result.json()["detail"]
    assert model.calls == 0 and repo.runs(marker) == []


def test_retired_search_endpoints_are_unavailable(api):
    client, _, marker, _, model = api
    assert client.get("/api/bilibili/account").status_code == 404
    assert client.post(f"/api/markers/{marker}/bilibili/plan", json={"consent": True}).status_code == 404
    assert model.calls == 0
