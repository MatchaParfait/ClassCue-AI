import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import api.main as api
from classcue.course_mcp.connection import connection_token
from classcue.video_store import VideoStore
from classcue.video_transcription import models, setup


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "DIRECTORY_PROJECT_ROOT", tmp_path / "application")
    monkeypatch.setattr(models, "SETTINGS_PATH", tmp_path / "asr-settings.json")
    monkeypatch.setattr(models, "MODEL_ROOT", tmp_path / "models")
    store = VideoStore(tmp_path / "library" / "project.db")
    app = api.create_app(store)
    mock = SimpleNamespace(gpu=None, ram=32 * 1024, free=40 * setup.GIB, ready=False, calls=[])
    monkeypatch.setattr(setup, "_hardware", lambda: {"nvidia": mock.gpu, "ram_mib": mock.ram})
    monkeypatch.setattr(setup, "_location", lambda _path: (1, "test-volume", mock.free))
    monkeypatch.setattr(setup, "_runtime_ready", lambda target: mock.ready)
    monkeypatch.setattr(setup, "_cuda_ready", lambda model_id: mock.gpu is not None)
    monkeypatch.setattr(models, "model_is_downloaded", lambda model_id: mock.ready)
    monkeypatch.setattr(setup, "require_prepared_asr_model", lambda model_id: None)
    monkeypatch.setattr(setup, "_verify", lambda target, stop: mock.calls.append(("verify", target.device)))

    def prepare(model_id, progress):
        selection = models.selection_snapshot()
        mock.calls.append(("prepare", model_id, selection["firered_device"], selection["dolphin_device"]))
        progress(.5, "合成下载")

    monkeypatch.setattr(setup, "prepare_asr_model", prepare)
    with TestClient(app) as client:
        mock.client = client
        mock.library_id = app.state.jobs.provider.library_id()
        mock.headers = {"Authorization": f"Bearer {connection_token()}"}
        mock.jobs = app.state.jobs
        yield mock


def call(session, tool, expected=200, **arguments):
    response = session.client.post(f"/api/course-tools/{tool}", headers=session.headers,
                                   json={"library_id": session.library_id, "arguments": arguments})
    assert response.status_code == expected, response.text
    return response.json()


def settled(session, job_id):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        job = call(session, "get_job", job_id=job_id)
        if job["status"] not in {"queued", "running"}:
            return job
        time.sleep(.02)
    pytest.fail("初始化任务未进入终态")


@pytest.mark.parametrize(("preference", "vram_mib", "model_id", "device"), [
    ("auto", 12 * 1024, setup.FIRERED, "gpu"),
    ("best", 6 * 1024, setup.DOLPHIN, "gpu"),
    ("fast", 12 * 1024, setup.DOLPHIN, "gpu"),
    ("auto", None, setup.DOLPHIN, "cpu"),
])
def test_planning_chooses_a_compatible_model_without_changes(session, preference, vram_mib, model_id, device):
    if vram_mib:
        session.gpu = {"name": "Synthetic", "driver": "test", "dedicated_memory_mib": vram_mib}
    plan = call(session, "plan_setup", goal="initialize", preference=preference)
    assert (plan["state"], plan["target"]["model_id"], plan["target"]["device"]) == ("actionable", model_id, device)
    assert not plan["current"]["configured"]
    assert not models.SETTINGS_PATH.exists()
    assert not session.jobs.provider.get().list_active_jobs()
    assert not session.calls


def test_install_submits_once_and_writes_selection_after_verification(session, monkeypatch):
    plan = call(session, "plan_setup", goal="initialize")
    args = {"plan_id": plan["plan_id"], "request_id": "initialize-cpu"}
    started = call(session, "start_setup", **args)
    job = settled(session, started["job_id"])
    assert job["setup_result"] == "ready_and_selected"
    assert models.saved_selection_state()[2]
    assert models.selected_model_id() == setup.DOLPHIN
    assert session.calls == [("prepare", setup.DOLPHIN, "gpu", "cpu"), ("verify", "cpu")]
    assert any(item["job_id"] == started["job_id"] for item in call(session, "list_jobs")["items"])
    assert session.client.get(f"/api/jobs/{started['job_id']}").json()["status"] == "completed"
    monkeypatch.setattr(setup, "monotonic", lambda: float("inf"))
    replayed = call(session, "start_setup", **args)
    assert replayed["job_id"] == started["job_id"]
    assert replayed["reused"]
    call(session, "start_setup", expected=409, **{**args, "plan_id": "0" * 32})


def test_feedback_can_prepare_alternative_without_switching(session):
    models.select_model(setup.DOLPHIN, dolphin_device="cpu")
    session.gpu = {"name": "Synthetic", "driver": "test", "dedicated_memory_mib": 12 * 1024}
    plan = call(session, "plan_setup", goal="improve_accuracy")
    assert plan["target"]["model_id"] == setup.FIRERED
    assert plan["activation"] == "prepare_only"
    job = call(session, "start_setup", plan_id=plan["plan_id"], request_id="accuracy-plan")
    assert settled(session, job["job_id"])["setup_result"] == "ready_only"
    assert models.selected_model_id() == setup.DOLPHIN
    assert session.calls[-1] == ("verify", "gpu")


def test_settings_edit_while_verifying_wins(session, monkeypatch):
    verifying = threading.Event()
    release = threading.Event()

    def verify(_target, _stop):
        verifying.set()
        assert release.wait(5)

    monkeypatch.setattr(setup, "_verify", verify)
    plan = call(session, "plan_setup", goal="initialize")
    job = call(session, "start_setup", plan_id=plan["plan_id"], request_id="edit-during-setup")
    try:
        assert verifying.wait(5)
        models.select_model("whisper-turbo")
    finally:
        release.set()
    assert settled(session, job["job_id"])["setup_result"] == "ready_not_selected"
    assert models.selected_model_id() == "whisper-turbo"


def test_blocked_space_stale_settings_and_failed_validation_never_activate(session, monkeypatch):
    session.free = 2 * setup.GIB
    denied = call(session, "plan_setup", goal="initialize")
    assert denied["state"] == "blocked"
    assert any(reason["code"] == "insufficient_disk" for reason in denied["reasons"])
    session.free = 40 * setup.GIB
    original = call(session, "plan_setup", goal="initialize")
    models.select_model("whisper-turbo")
    stale = call(session, "start_setup", expected=409, plan_id=original["plan_id"], request_id="stale-settings")
    assert "plan_stale" in stale["detail"]

    def fail(_target, _stop):
        raise RuntimeError("合成 CUDA 检查失败")

    monkeypatch.setattr(setup, "_verify", fail)
    new = call(session, "plan_setup", goal="initialize",
               target={"model_id": setup.DOLPHIN, "device": "cpu"})
    job = call(session, "start_setup", plan_id=new["plan_id"], request_id="failed-probe")
    result = settled(session, job["job_id"])
    assert (result["status"], result["setup_error"]) == ("failed", "verification_failed")
    assert models.selected_model_id() == "whisper-turbo"


def test_saved_gpu_without_working_cuda_can_fall_back_to_dolphin_cpu(session, monkeypatch):
    models.select_model(setup.FIRERED, firered_device="gpu")
    session.gpu = {"name": "Synthetic", "driver": "test", "dedicated_memory_mib": 12 * 1024}
    session.ready = True
    monkeypatch.setattr(setup, "_cuda_ready", lambda model_id: False)
    plan = call(session, "plan_setup", goal="initialize")
    assert not plan["current"]["ready"]
    assert (plan["target"]["model_id"], plan["target"]["device"]) == (setup.DOLPHIN, "cpu")


def test_cuda_setup_failure_discloses_fallback_reason(session, monkeypatch):
    session.gpu = {"name": "Synthetic", "driver": "test", "dedicated_memory_mib": 6 * 1024}
    plan = call(session, "plan_setup", goal="initialize")
    assert plan["target"]["device"] == "gpu"

    def gpu_driver_failure(_model_id, _progress):
        raise setup.ASRCudaUnavailable("Dolphin 运行环境无法使用 CUDA")

    monkeypatch.setattr(setup, "prepare_asr_model", gpu_driver_failure)
    started = call(session, "start_setup", plan_id=plan["plan_id"], request_id="dolphin-cuda-failure")
    assert settled(session, started["job_id"])["setup_error"] == "cuda_unavailable"
    assert not models.saved_selection_state()[2]
    cpu = call(session, "plan_setup", goal="initialize", target={"model_id": setup.DOLPHIN, "device": "cpu"})
    assert cpu["state"] == "actionable"


def test_app_can_resume_interrupted_firered_setup_and_activate(session, monkeypatch):
    session.gpu = {"name": "Synthetic", "driver": "test", "dedicated_memory_mib": 12 * 1024}
    from classcue.video_transcription.model_downloads import PreparationPaused

    def download(_model, _progress):
        raise PreparationPaused("下载暂停")

    monkeypatch.setattr(setup, "prepare_asr_model", download)
    plan = call(session, "plan_setup", goal="initialize")
    started = call(session, "start_setup", plan_id=plan["plan_id"], request_id="firered-pause")
    assert settled(session, started["job_id"])["stage"] == "download_paused"
    monkeypatch.setattr(api, "download_snapshot", lambda model_id: {"resumable": True, "device": None})
    monkeypatch.setattr(setup, "prepare_asr_model", lambda model_id, progress: None)
    response = session.client.post(f"/api/asr/models/{setup.FIRERED}/download/resume")
    assert response.status_code == 202, response.text
    assert settled(session, response.json()["job_id"])["setup_result"] == "ready_and_selected"
    assert models.selected_model_id() == setup.FIRERED
