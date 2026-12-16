import faulthandler
import io
import json
import os
import sqlite3
from pathlib import Path
import subprocess
import sys
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import api.main as api_main
from classcue.video_transcription import execution as transcription_execution
from classcue.video_transcription import media as transcription_media
from classcue.video_transcription import transcriber
from classcue.ai_connection.provider import ProviderProfile
from classcue.ai_connection.failure import ApiUnavailable, api_failure
from classcue.core import TranscriptSegment
from classcue.video_processing.control import ProcessingCancelled, ResourcePaused
from classcue.question_evidence.captures import QuestionCaptures
from classcue.recall_analysis.events import checkpoint_analysis_publication
from classcue.slides import runtime as slide_runtime
import classcue.video_processing.pipeline as video_pipeline
from classcue.video_import.managed_library import register_managed_video
from classcue.video_store import VideoStore
from classcue.video_processing.batch import make_batch, preview_directories


@pytest.fixture
def batch(tmp_path, monkeypatch):
    store = VideoStore(tmp_path / "workspace" / "project.db")
    profile = ProviderProfile(base_url="https://unused.example/v1", model="fake", max_retries=0)
    settings = SimpleNamespace(active_profile=profile)
    monkeypatch.setattr(api_main, "DIRECTORY_PROJECT_ROOT", tmp_path / "application")
    monkeypatch.setattr(api_main, "selected_model_id", lambda: "whisper-turbo")
    monkeypatch.setattr(api_main, "require_selectable_model", lambda _: None)
    monkeypatch.setattr(api_main, "require_prepared_asr_model", lambda _: None)
    monkeypatch.setattr("classcue.video_transcription.transcriber.require_prepared_asr_model", lambda _: None)
    monkeypatch.setattr(api_main, "load_provider_settings", lambda: settings)
    monkeypatch.setattr(api_main, "resolve_interface_key", lambda *_: "fixture-key")
    monkeypatch.setattr(api_main, "interface_provider", lambda _: "openai_compatible")
    monkeypatch.setattr(video_pipeline, "video_duration_ms", lambda _: 1000)
    asr_calls, ai_calls, ai_modes = [], [], []

    def transcribe(path, *_args, **_kwargs):
        asr_calls.append(Path(path).name)
        return [TranscriptSegment(1, 0, 1000, "会考，必须掌握")], 1000

    monkeypatch.setattr(transcription_media, "transcribe_video_audio", transcribe)
    outcomes = []
    keys = []

    class Judge:
        def __init__(self, mode):
            self.mode = mode

        def analyze_video(self, current_store, video_id, **_kwargs):
            ai_calls.append(video_id)
            ai_modes.append(self.mode)
            outcome = outcomes.pop(0) if outcomes else None
            if isinstance(outcome, BaseException):
                raise outcome
            current_store.set_analysis_run(video_id, self.mode, "completed", 0)
            return "completed", 0

        def close(self):
            pass

    def create(_profile, key, *_args, **_kwargs):
        keys.append(key)
        return Judge(_kwargs.get("mode", "medium_recall"))

    monkeypatch.setattr(api_main, "create_judge", create)
    application = api_main.create_app(store)
    with TestClient(application) as client:
        current = client.get("/api/settings/directories").json()
        values = {key: current[key] for key in ("asr_storage_root", "audio_cache_dir", "log_dir", "video_library_dir")}
        assert client.put("/api/settings/directories", json={**values, "delete_source_after_import": True}).status_code == 200
        yield SimpleNamespace(
            store=store, client=client, root=tmp_path, outcomes=outcomes,
            asr=asr_calls, ai=ai_calls, modes=ai_modes, keys=keys, application=application,
        )


def folder(batch, name="course", count=2):
    root = batch.root / name
    root.mkdir(parents=True)
    for index in range(count):
        (root / f"lesson-{index}.mp4").write_bytes(f"{name}-{index}".encode())
    return root


def wait(batch, job_id):
    barrier = batch.application.state.jobs.executor.submit(lambda: None)
    try:
        barrier.result(timeout=60)
    except TimeoutError:
        barrier.cancel()
        faulthandler.dump_traceback()
        row = batch.store.get_job(job_id)
        detail = {key: row[key] for key in ("status", "stage", "message", "error_message")} if row else None
        pytest.fail(f"Batch worker did not settle within 60s; job={job_id}; last_state={detail}")
    return batch.client.get(f"/api/jobs/{job_id}").json()


def test_batch_wait_reports_job_state_and_thread_stacks_on_timeout(monkeypatch):
    observed = []

    def result(*, timeout):
        observed.append(timeout)
        raise TimeoutError

    barrier = SimpleNamespace(result=result, cancel=lambda: observed.append("cancel"))
    fixture = SimpleNamespace(
        application=SimpleNamespace(state=SimpleNamespace(jobs=SimpleNamespace(
            executor=SimpleNamespace(submit=lambda _operation: barrier),
        ))),
        store=SimpleNamespace(get_job=lambda _id: {
            "status": "running", "stage": "importing",
            "message": "fixture still importing", "error_message": "",
        }),
    )
    monkeypatch.setattr(faulthandler, "dump_traceback", lambda: observed.append("threads"))
    with pytest.raises(pytest.fail.Exception, match="last_state=.*importing"):
        wait(fixture, "slow-fixture")
    assert observed == [60, "cancel", "threads"]


def start(batch, root):
    response = batch.client.post("/api/batch/process", json={"folders": [str(root)]})
    assert response.status_code == 202, response.text
    return wait(batch, response.json()["job_id"])


@pytest.mark.parametrize("extra", ["notes.txt", ".hidden", "nested/notes.txt", "nested/deeper/image.png"])
def test_strict_preview_and_process_have_zero_side_effects(batch, extra):
    root = folder(batch)
    other = folder(batch, "valid")
    (root / extra).parent.mkdir(parents=True, exist_ok=True)
    (root / extra).write_bytes(b"non video")
    response = batch.client.post("/api/batch/preview", json={"folders": [str(root), str(other)]})
    assert response.status_code == 200
    assert response.json()["valid"] is False
    assert str(Path(extra)) in response.json()["folders"][0]["examples"]
    assert len(list(root.glob("*.mp4"))) == 2
    assert batch.client.post("/api/batch/process", json={"folders": [str(other), str(root)]}).status_code == 400
    assert batch.store.list_videos() == []
    assert batch.store.list_folders() == []
    assert batch.store.latest_batch_job() is None
    assert len(list(other.glob("*.mp4"))) == 2


def test_pure_video_preview_deduplicates_directories_and_handles_empty(batch):
    root = folder(batch)
    result = preview_directories([str(root), str(root)])
    assert result["valid"] and len(result["folders"]) == 1
    assert result["folders"][0]["video_count"] == 2
    empty = batch.root / "empty"
    empty.mkdir()
    assert not preview_directories([str(empty)])["valid"]


def test_nested_import_preserves_tree_empty_folders_and_video_ownership(batch):
    root = folder(batch, "nested-course", 1)
    child = folder(batch, "nested-course/chapter", 1)
    deep = folder(batch, "nested-course/chapter/lesson", 1)
    (root / "empty" / "also-empty").mkdir(parents=True)
    preview = batch.client.post("/api/batch/preview", json={"folders": [str(root)]}).json()
    assert preview["valid"]
    assert preview["folders"][0]["video_count"] == 3
    assert preview["folders"][0]["subfolder_count"] == 4
    assert "directories" not in preview["folders"][0]
    job = start(batch, root)
    assert job["status"] == "completed"
    assert job["batch_summary"]["completed"] == 3
    top, = batch.store.list_folders()
    children = {row["name"]: row for row in batch.store.list_folders(top["id"])}
    assert set(children) == {"chapter", "empty"}
    leaf, = batch.store.list_folders(children["chapter"]["id"])
    empty_leaf, = batch.store.list_folders(children["empty"]["id"])
    assert empty_leaf["name"] == "also-empty"
    for source, logical in [(root, top), (child, children["chapter"]), (deep, leaf)]:
        video, = batch.store.list_folder_videos(logical["id"])
        assert Path(video["source_folder"]) == source
    response = batch.client.get(f'/api/library?folder_id={leaf["id"]}').json()
    assert [row["name"] for row in response["ancestors"]] == ["nested-course", "chapter", "lesson"]
    assert response["folder"]["parent_id"] == children["chapter"]["id"]


def test_import_only_registers_videos_without_running_asr_or_ai(batch):
    root = folder(batch, count=2)
    response = batch.client.post("/api/batch/process", json={
        "folders": [str(root)],
        "import_only": True,
    })
    assert response.status_code == 202, response.text
    job = wait(batch, response.json()["job_id"])
    assert job["status"] == "completed"
    assert job["import_only"] is True
    assert job["message"] == "已导入 2 个视频，尚未开始处理"
    assert job["batch_summary"]["completed"] == 0
    assert job["batch_summary"]["pending_asr"] == 2
    assert batch.asr == []
    assert batch.ai == []
    assert len(batch.store.list_videos()) == 2
    assert batch.client.post(f'/api/jobs/{job["id"]}/retry').status_code == 409


def test_new_batch_import_reuses_source_hash_and_verifies_copy(batch, monkeypatch):
    root = folder(batch, count=1)
    original_hash = batch.store.file_hash
    paths = []

    def file_hash(path):
        paths.append(Path(path))
        return original_hash(path)

    monkeypatch.setattr(batch.store, "file_hash", file_hash)
    response = batch.client.post("/api/batch/process", json={"folders": [str(root)], "import_only": True})
    job = wait(batch, response.json()["job_id"])
    assert job["status"] == "completed"
    assert len(batch.store.list_videos()) == 1
    assert [path.suffix for path in paths] == [".mp4", ".part"]
    assert batch.asr == batch.ai == []


def test_overlapping_source_selections_import_tree_only_once(batch):
    root = folder(batch, "overlapping", 1)
    child = folder(batch, "overlapping/child", 1)
    for paths in [[str(child), str(root), str(root)], [str(root), str(child)]]:
        preview = preview_directories(paths)
        assert preview["valid"] and len(preview["folders"]) == 1
        assert len(make_batch(preview, {})["entries"]) == 2
    response = batch.client.post("/api/batch/process", json={"folders": [str(child), str(root)]})
    assert response.status_code == 202, response.text
    assert wait(batch, response.json()["job_id"])["batch_summary"]["completed"] == 2
    top, = batch.store.list_folders()
    nested, = batch.store.list_folders(top["id"])
    assert nested["name"] == "child"


def test_reimport_reuses_nested_folders_and_keeps_user_names(batch):
    root = folder(batch, "reimport-tree", 0)
    child = folder(batch, "reimport-tree/chapter", 1)
    assert start(batch, root)["status"] == "completed"
    top, = batch.store.list_folders()
    nested, = batch.store.list_folders(top["id"])
    batch.store.update_folder(nested["id"], "renamed-chapter")
    (child / "new.mp4").write_bytes(b"new nested lesson")
    assert start(batch, root)["status"] == "completed"
    again, = batch.store.list_folders(top["id"])
    assert again["id"] == nested["id"] and again["name"] == "renamed-chapter"
    assert len(batch.store.list_folder_videos(again["id"])) == 2


def test_importing_parent_after_child_attaches_existing_folder(batch):
    root = folder(batch, "parent-later", 0)
    child = folder(batch, "parent-later/child", 1)
    assert start(batch, child)["status"] == "completed"
    existing, = batch.store.list_folders()
    (root / "another.mp4").write_bytes(b"parent lesson")
    assert start(batch, root)["status"] == "completed"
    top, = batch.store.list_folders()
    attached, = batch.store.list_folders(top["id"])
    assert top["name"] == "parent-later" and attached["id"] == existing["id"]


def test_nested_directory_link_is_blocked_without_side_effects(batch):
    import os
    import subprocess

    root = folder(batch, "link-source")
    target = folder(batch, "link-target")
    link = root / "linked"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)
    try:
        result = preview_directories([str(root)])
        assert not result["valid"]
        assert "linked" in result["folders"][0]["examples"]
        assert batch.client.post("/api/batch/process", json={"folders": [str(root)]}).status_code == 400
        assert batch.store.list_videos() == [] and batch.store.list_folders() == []
    finally:
        # Remove only the link itself, never its target.
        if os.name == "nt":
            link.rmdir()
        else:
            link.unlink()


def test_library_folder_batch_includes_descendants_once(batch):
    ids = register_library_videos(batch)
    top = batch.store.create_folder("parent")
    child = batch.store.create_folder("child", top)
    deep = batch.store.create_folder("deep", child)
    for video_id, folder_id in zip(ids, [top, child, deep]):
        batch.store.set_video_folder(video_id, folder_id)
    response = batch.client.post("/api/batch/process", json={"folder_ids": [top, child], "video_ids": [ids[-1]]})
    assert response.status_code == 202, response.text
    assert response.json()["total"] == 3
    assert wait(batch, response.json()["job_id"])["batch_summary"]["completed"] == 3
    response = batch.client.post(f"/api/folders/{top}/process", json={})
    assert response.status_code == 202, response.text
    assert response.json()["video_ids"] == ids
    assert wait(batch, response.json()["job_id"])["status"] == "completed"


def test_custom_batch_retry_keeps_frozen_rules_after_edit_and_archival(batch, monkeypatch):
    ids = register_library_videos(batch, count=2)
    scheme = batch.client.post("/api/settings/recall-schemes", json={
        "name": "教师偏好", "base_mode": "medium_recall",
        "rules": [{"phrase": "拿笔画下来", "meaning": "emphasis"}], "notes": "原始偏好",
    }).json()
    mode = scheme["id"]
    snapshots = []
    original = api_main.create_judge
    def create(*args, **kwargs):
        snapshots.append(kwargs["scheme_snapshot"])
        return original(*args, **kwargs)
    monkeypatch.setattr(api_main, "create_judge", create)
    batch.outcomes.append(ApiUnavailable("测试 API 离线"))
    response = batch.client.post("/api/batch/process", json={"video_ids": ids, "analysis_modes": [mode]})
    assert response.status_code == 202, response.text
    job = wait(batch, response.json()["job_id"])
    assert job["status"] == "awaiting_api"
    assert len(batch.asr) == 2 and len(batch.ai) == 1
    batch.client.put(f"/api/settings/recall-schemes/{mode}", json={
        "name": "改名", "base_mode": "low_recall", "rules": [], "notes": "新偏好",
    })
    batch.client.delete(f"/api/settings/recall-schemes/{mode}")
    resumed = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert resumed.status_code == 202, resumed.text
    completed = wait(batch, resumed.json()["id"])
    assert completed["status"] == "completed", completed
    assert len(batch.asr) == 2
    assert all(snapshot["revision"] == 1 and snapshot["notes"] == "原始偏好" for snapshot in snapshots)
    assert batch.modes == [mode, mode, mode]
    assert batch.store.get_analysis_run(ids[0], "medium_recall") is None


def register_library_videos(batch, count=3):
    root = folder(batch, count=count)
    return [
        batch.client.post("/api/videos/register", json={"path": str(path)}).json()["video_id"]
        for path in sorted(root.glob("*.mp4"))
    ]


def start_operations(batch, entries, **overrides):
    callbacks = batch.application.state.course_batch_tools
    operations = {name for entry in entries for name in entry["operations"]}
    options = callbacks["options"]({
        "transcribe": "transcribe" in operations, "analyze": "analyze" in operations, **overrides,
    })
    return callbacks["start"](entries, options)["job_id"]


def test_explicit_batch_releases_asr_before_all_35_slide_jobs_without_ai(batch, monkeypatch):
    ids = register_library_videos(batch, count=36)
    operations = (["transcribe", "extract_slides"],) * 30 + (["extract_slides"],) * 5 + (["transcribe"],)
    entries = [{"video_id": video_id, "operations": steps} for video_id, steps in zip(ids, operations)]
    events = []
    original = transcription_media.transcribe_video_audio

    def transcribe(*args, **kwargs):
        if transcriber._loaded_model is None:
            events.append("load")
            monkeypatch.setattr(transcriber, "_loaded_model", object())
            monkeypatch.setattr(transcriber, "_loaded_session", transcriber._SESSION.get())
        events.append("ASR")
        return original(*args, **kwargs)

    original_unload = transcriber.unload_model

    def unload(*args, **kwargs):
        events.append("release")
        original_unload(*args, **kwargs)

    def prepare(_store, video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            assert transcriber._loaded_model is None
            events.append(("PPT", video_id))
            return {"status": "completed", "count": 0}
        return selection, extract

    def unexpected_ai():
        pytest.fail("ASR/PPT-only batch attempted to read AI provider settings")

    monkeypatch.setattr(transcription_media, "transcribe_video_audio", transcribe)
    monkeypatch.setattr(transcriber, "unload_model", unload)
    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    monkeypatch.setattr(api_main, "load_provider_settings", unexpected_ai)
    job = wait(batch, start_operations(batch, entries))
    assert job["batch_summary"]["completed"] == 36
    assert events == ["load", *["ASR"] * 31, "release", *(("PPT", video_id) for video_id in ids[:35])]
    assert job["batch_entries"][-1]["steps"][0]["name"] == "transcribe"
    assert job["batch_entries"][-2]["steps"] == [
        {"name": "extract_slides", "status": "completed", "error": "", "count": 0},
    ]


@pytest.mark.parametrize(("phase", "signal", "action"), [
    ("transcript", ResourcePaused, "resume"), ("slides", ResourcePaused, "resume"),
    ("slides", ProcessingCancelled, "retry"),
])
def test_explicit_batch_recovers_only_unfinished_steps(batch, monkeypatch, phase, signal, action):
    a, b, c = register_library_videos(batch)
    batch.store.mark_transcribed(c, [TranscriptSegment(1, 0, 1000, "预先保存的字幕")])
    events = []
    original = transcription_media.transcribe_video_audio

    def transcribe(*args, **kwargs):
        events.append("ASR")
        if phase == "transcript" and events.count("ASR") == 2:
            raise signal("模拟转写暂停")
        return original(*args, **kwargs)

    def prepare(_store, video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            events.append(("PPT", video_id))
            if phase == "slides" and video_id == b and events.count(("PPT", b)) == 1:
                raise signal("模拟 PPT 暂停")
            return {"status": "completed", "count": 1}
        return selection, extract

    monkeypatch.setattr(transcription_media, "transcribe_video_audio", transcribe)
    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    entries = [
        {"video_id": a, "operations": ["transcribe", "extract_slides"]},
        {"video_id": b, "operations": ["transcribe", "extract_slides"]},
        {"video_id": c, "operations": ["analyze"]},
    ]
    first = wait(batch, start_operations(batch, entries))
    assert first["status"] == ("resource_paused" if action == "resume" else "interrupted")
    assert first["batch_phase"] == phase
    assert not batch.ai
    followup = batch.client.post(f"/api/jobs/{first['id']}/{action}")
    assert followup.status_code == 202, followup.text
    completed = wait(batch, followup.json().get("job_id") or followup.json()["id"])
    assert completed["batch_summary"]["completed"] == 3
    assert batch.ai == [c]
    expected = ["ASR", "ASR", "ASR", ("PPT", a), ("PPT", b)] if phase == "transcript" else [
        "ASR", "ASR", ("PPT", a), ("PPT", b), ("PPT", b),
    ]
    assert events == expected


def test_explicit_batch_retries_a_ppt_publication_with_a_missing_image(batch, monkeypatch):
    video_id, = register_library_videos(batch, 1)
    slide_root = api_main.asr_storage.slide_directory(
        api_main.DIRECTORY_PROJECT_ROOT, batch.application.state.jobs.provider.data_root(),
    )
    image = slide_root / "synthetic.jpg"
    slide_root.mkdir(parents=True, exist_ok=True)
    calls = []

    def prepare(store, _video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            calls.append(video_id)
            image.write_bytes(b"synthetic screenshot")
            store.replace_video_slides(video_id, [{
                "start_ms": 0, "end_ms": 2000, "representative_ms": 1000,
                "image_path": image.name, "image_hash": "fixture", "cache_identity": "published",
                "duration_ms": 2000, "retention_class": "stable", "confidence": 1.0,
                "roi_json": "{}", "extraction_version": "fixture",
            }])
            return {"status": "completed", "count": 1}
        return selection, extract

    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    job = wait(batch, start_operations(batch, [{"video_id": video_id, "operations": ["extract_slides"]}]))
    assert job["batch_entries"][0]["steps"][0]["status"] == "completed", job
    assert not job["can_retry"]
    image.unlink()
    response = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert response.status_code == 202, response.text
    resumed = wait(batch, response.json()["id"])
    assert resumed["batch_summary"]["completed"] == 1
    assert calls == [video_id, video_id] and image.is_file()


def test_explicit_queued_force_retranscription_preserves_a_later_subtitle(batch, monkeypatch):
    active_id, requested_id = register_library_videos(batch, 2)
    batch.store.mark_transcribed(requested_id, [TranscriptSegment(1, 0, 1000, "原字幕")])
    started, proceed = Event(), Event()

    def prepare(_store, _video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            started.set()
            assert proceed.wait(timeout=30)
            return {"status": "completed", "count": 1}
        return selection, extract

    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    first = start_operations(batch, [{"video_id": active_id, "operations": ["extract_slides"]}])
    callbacks = batch.application.state.course_batch_tools
    entries = [{"video_id": requested_id, "operations": ["transcribe"]}]
    options = callbacks["options"]({"transcribe": True, "force_retranscribe": True})
    try:
        assert started.wait(timeout=10)
        warning = callbacks["retranscription_warning"](entries, options)
        with pytest.raises(api_main.HTTPException) as denied:
            callbacks["start"](entries, options)
        assert denied.value.status_code == 409
        second = callbacks["start"](entries, options, retranscription_confirmation=warning["confirmation"])["job_id"]
        assert first != second and batch.store.get_job(second)["status"] == "queued"
        batch.store.mark_transcribed(requested_id, [TranscriptSegment(1, 0, 1000, "更新后的字幕")])
    finally:
        proceed.set()
    result = wait(batch, second)
    assert result["batch_entries"][0]["steps"][0]["status"] == "failed"
    assert "已改变" in result["batch_entries"][0]["error"]
    assert batch.store.get_segments(requested_id)[0].text == "更新后的字幕"
    assert not batch.asr and not result["can_retry"]


def test_explicit_matched_import_reuses_saved_subtitles_without_asr_preparation(batch, monkeypatch):
    video_id, = register_library_videos(batch, 1)
    video = batch.store.get_video(video_id)
    batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "已有字幕")])
    source_root = batch.root / "duplicate"
    source_root.mkdir()
    duplicate = source_root / "same-content.mp4"
    duplicate.write_bytes(Path(video["video_path"]).read_bytes())
    callbacks = batch.application.state.course_batch_tools
    monkeypatch.setattr(api_main, "require_selectable_model", lambda _: pytest.fail("cached ASR needs no preparation"))
    entries = [{
        "video_id": None, "matched_video_id": video_id, "content_hash": video["content_hash"],
        "source_path": str(duplicate), "source_root": str(source_root), "operations": ["transcribe"],
    }]
    start = callbacks["start"](
        entries, callbacks["options"]({"transcribe": True}),
        mcp_request={"request_id": "duplicate-using-cached-asr"},
    )
    job = wait(batch, start["job_id"])
    assert job["batch_entries"][0]["steps"] == [
        {"name": "transcribe", "status": "skipped", "error": "", "count": 1},
    ]
    assert not batch.asr and duplicate.is_file()


@pytest.mark.parametrize(("uncached_first", "mode"), [(False, "medium_recall"), (True, "question_extraction")])
def test_explicit_analysis_reuses_matching_publication_without_api_key(batch, monkeypatch, uncached_first, mode):
    from classcue.recall_analysis.exam_point_judge import ExamPointJudge

    uncached, cached = register_library_videos(batch, 2)
    for video_id in (uncached, cached):
        batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "合成字幕")])
    profile = api_main.load_provider_settings().active_profile
    judge = ExamPointJudge(profile, "", mode=mode)
    config = judge._config(filter_formula_noise=False)
    signature = judge._production_snapshot(batch.store, cached, config)["snapshot_hash"]
    batch.store.publish_exam_results(cached, mode, [], signature, "published-fixture")
    monkeypatch.setattr(api_main, "resolve_interface_key", lambda *_: "")
    assigned_images = []
    monkeypatch.setattr("classcue.question_evidence.visuals.assign_after_extraction",
                        lambda _store, video_id, **_kwargs: assigned_images.append(video_id))
    callbacks = batch.application.state.course_batch_tools
    options = {"analyze": True, "analysis_modes": [mode]}
    assert callbacks["analysis_cached"](cached, callbacks["options"](options))
    ids = [uncached, cached] if uncached_first else [cached]
    entries = [{"video_id": item, "operations": ["analyze"]} for item in ids]
    result = wait(batch, start_operations(batch, entries, **options))
    assert result["status"] == ("awaiting_api" if uncached_first else "completed")
    assert result["batch_entries"][-1]["steps"][0]["status"] == "skipped"
    assert assigned_images == ([cached] if mode == "question_extraction" else [])
    assert not batch.ai and not batch.asr


def test_explicit_import_resume_uses_the_checkpoint_after_source_is_moved(batch, monkeypatch):
    root = folder(batch, name="import-resume", count=1)
    source = next(root.iterdir())
    callbacks = batch.application.state.course_batch_tools
    entries = [{"video_id": None, "source_path": str(source), "source_root": str(root),
                "content_hash": batch.store.file_hash(source), "operations": ["transcribe"]}]
    original = transcription_media.transcribe_video_audio
    monkeypatch.setattr(transcription_media, "transcribe_video_audio",
                        lambda *_args, **_kwargs: (_ for _ in ()).throw(ResourcePaused("录音资源不足")))
    result = wait(batch, callbacks["start"](entries, callbacks["options"]({"transcribe": True}))["job_id"])
    assert result["status"] == "resource_paused", result
    assert not source.is_file()
    video_id = result["batch_entries"][0]["video_id"]
    assert video_id is not None and Path(batch.store.get_video(video_id)["video_path"]).is_file()
    monkeypatch.setattr(transcription_media, "transcribe_video_audio", original)
    response = batch.client.post(f"/api/jobs/{result['id']}/resume")
    assert response.status_code == 202, response.text
    resumed = wait(batch, response.json()["job_id"])
    assert resumed["batch_entries"][0]["video_id"] == video_id
    assert resumed["batch_entries"][0]["steps"][0]["status"] == "completed"
    assert len(batch.asr) == 1


def test_selected_video_ids_use_durable_batch_order_and_leave_unselected_videos_untouched(batch):
    ids = register_library_videos(batch)
    folder_id = batch.store.create_folder("selected")
    batch.store.set_video_folder(ids[0], folder_id)
    batch.store.set_video_folder(ids[2], folder_id)
    response = batch.client.post("/api/batch/process", json={"video_ids": [ids[2], ids[0], ids[2]]})
    assert response.status_code == 202, response.text
    assert response.json()["video_ids"] == [ids[2], ids[0]]
    assert response.json()["total"] == 2
    job = wait(batch, response.json()["job_id"])
    assert job["job_type"] == "batch_video_process"
    assert job["status"] == "completed"
    assert batch.ai == [ids[2], ids[0]]
    assert len(batch.asr) == 2
    assert batch.store.get_video(ids[1])["status"] == "uploaded"
    assert all(batch.store.get_video(id)["library_folder_id"] == folder_id for id in (ids[0], ids[2]))
    state = json.loads(batch.store.get_job(job["id"])["request_json"])
    assert state["version"] == 2
    assert [entry["video_id"] for entry in state["entries"]] == [ids[2], ids[0]]
    assert all(entry["source_path"] == "" and entry["status"] == "completed" for entry in state["entries"])


@pytest.mark.parametrize("legacy_retry", [False, True], ids=["current", "device-only-checkpoint"])
def test_ppt_only_batch_skips_asr_and_ai_and_retries_only_failed_extractions(batch, monkeypatch, legacy_retry):
    first, second = register_library_videos(batch, count=2)
    calls = []

    def prepare(_store, video_id, *_args, selection, **_kwargs):
        def extract(progress, _stop):
            calls.append((video_id, selection.backend, selection.min_stable_seconds))
            progress(.3, "正在检查画面")
            if len(calls) == 1:
                slide_runtime.save_selection(api_main.DIRECTORY_PROJECT_ROOT, backend="auto", min_stable_seconds=4)
                raise ValueError("测试提取失败")
            return {"status": "completed", "count": 2}
        return selection, extract

    def unexpected(*_args):
        pytest.fail("仅提取 PPT 时不应读取 ASR 或 AI 配置")

    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    monkeypatch.setattr(api_main, "require_prepared_asr_model", unexpected)
    monkeypatch.setattr(api_main, "load_provider_settings", unexpected)
    assert batch.client.put("/api/slides/selection", json={"backend": "cpu", "min_stable_seconds": 3}).is_success
    response = batch.client.post("/api/batch/process", json={
        "video_ids": [first, second], "process_transcript": False, "extract_slides": False,
    })
    assert response.status_code == 422
    payload = {"video_ids": [first, second], "process_transcript": False, "extract_slides": True}
    response = batch.client.post("/api/batch/process", json=payload)
    assert response.status_code == 202, response.text
    job = wait(batch, response.json()["job_id"])
    assert job["batch_summary"]["failed"] == 1 and job["can_retry"]
    assert job["batch_entries"][1]["steps"] == [{"name": "slides", "status": "completed", "count": 2}]
    checkpoint = json.loads(batch.store.get_job(job["id"])["request_json"])
    assert checkpoint["slide_selection"] == {"backend": "cpu", "min_stable_seconds": 3}
    if legacy_retry:
        checkpoint["slide_backend"] = checkpoint.pop("slide_selection")["backend"]
        batch.store.update_job(job["id"], request_json=json.dumps(checkpoint))
    retry = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    assert wait(batch, retry.json()["id"])["batch_summary"]["completed"] == 2
    assert calls == [(first, "cpu", 3), (second, "cpu", 3), (first, "cpu", 2 if legacy_retry else 3)]
    if not legacy_retry:
        new_batch = batch.client.post("/api/batch/process", json=payload)
        assert new_batch.status_code == 202, new_batch.text
        assert wait(batch, new_batch.json()["job_id"])["batch_summary"]["completed"] == 2
        assert calls[3:] == [(first, "auto", 4), (second, "auto", 4)]
    assert not batch.asr and not batch.ai
    assert not any(batch.store.has_transcript(id) for id in (first, second))


def test_ppt_result_survives_an_ai_outage_and_is_reused_on_retry(batch, monkeypatch):
    ids = register_library_videos(batch, count=2)
    calls = []

    def prepare(_store, video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            calls.append(video_id)
            return {"status": "cached", "count": 1}
        return selection, extract

    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    batch.outcomes.append(ApiUnavailable("测试 AI 不可用", status_code=503))
    response = batch.client.post("/api/batch/process", json={"video_ids": ids, "extract_slides": True})
    assert response.status_code == 202, response.text
    job = wait(batch, response.json()["job_id"])
    assert job["status"] == "awaiting_api"
    assert calls == ids and len(batch.asr) == 2
    assert all(entry["steps"][0]["status"] == "skipped" for entry in job["batch_entries"])
    retry = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    assert wait(batch, retry.json()["id"])["batch_summary"]["completed"] == 2
    assert calls == ids and len(batch.asr) == 2


@pytest.mark.parametrize("model", ["fireredasr2-aed", "whisper-turbo"])
def test_combined_batch_keeps_asr_until_all_analysis_is_done(batch, monkeypatch, model):
    ids = register_library_videos(batch, count=2)
    events = []
    original = transcription_media.transcribe_video_audio

    def transcribe(*args, **kwargs):
        if transcriber._loaded_model is None:
            events.append("asr-load")
            monkeypatch.setattr(transcriber, "_loaded_model", object())
            monkeypatch.setattr(transcriber, "_loaded_key", (model, "fixture"))
            monkeypatch.setattr(transcriber, "_loaded_session", transcriber._SESSION.get())
        else:
            events.append("asr-reuse")
        events.append(("asr", ids[len(batch.asr)]))
        return original(*args, **kwargs)

    original_unload = transcriber.unload_model

    def unload(*args, **kwargs):
        events.append("asr-release")
        original_unload(*args, **kwargs)

    def prepare(_store, video_id, *_args, selection, **kwargs):
        assert not kwargs["check_cuda_on_prepare"]

        def extract(_progress, _stop):
            assert transcriber._loaded_model is None
            if video_id == ids[0]:
                events.append("ppt-start")
            events.append(("ppt", video_id))
            return {"status": "completed", "count": 1}

        return selection, extract

    def analyze(store, video_id, judge, **kwargs):
        events.append(("ai", video_id))
        return judge.analyze_video(store, video_id, **kwargs)

    monkeypatch.setattr(transcription_media, "transcribe_video_audio", transcribe)
    monkeypatch.setattr(transcriber, "unload_model", unload)
    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    monkeypatch.setattr("classcue.video_processing.batch.analyze_prepared_video_once", analyze)
    response = batch.client.post("/api/batch/process", json={
        "video_ids": ids, "extract_slides": True, "asr_model_id": model,
    })
    assert response.status_code == 202, response.text
    assert wait(batch, response.json()["job_id"])["batch_summary"]["completed"] == 2
    assert events == [
        "asr-load", ("asr", ids[0]), ("ai", ids[0]), "asr-reuse", ("asr", ids[1]), ("ai", ids[1]),
        "asr-release", "ppt-start", ("ppt", ids[0]), ("ppt", ids[1]),
    ]


def test_combined_batch_with_bad_ai_settings_continues_and_preserves_ppt_error(batch, monkeypatch):
    ids = register_library_videos(batch, count=2)
    calls = []

    def bad_settings():
        raise ValueError("无法读取 AI 服务配置")

    def prepare(_store, video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            calls.append(video_id)
            if video_id == ids[0] and calls.count(video_id) == 1:
                raise ValueError("没有稳定的 PPT 画面")
            return {"status": "completed", "count": 1}
        return selection, extract

    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    with monkeypatch.context() as unavailable:
        unavailable.setattr(api_main, "load_provider_settings", bad_settings)
        response = batch.client.post("/api/batch/process", json={"video_ids": ids, "extract_slides": True})
        assert response.status_code == 202, response.text
        job = wait(batch, response.json()["job_id"])
    assert calls == ids and len(batch.asr) == 2 and not batch.ai
    assert job["status"] == "awaiting_api" and job["batch_summary"]["awaiting_ai"] == 2
    assert job["batch_entries"][0]["steps"] == [
        {"name": "slides", "status": "failed"}, {"name": "ai", "status": "pending"},
    ]
    retry = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    assert wait(batch, retry.json()["id"])["batch_summary"]["completed"] == 2
    assert calls == [*ids, ids[0]] and len(batch.asr) == 2 and batch.ai == ids


def test_combined_batch_retries_failed_retranscription_and_defers_images(batch, monkeypatch):
    ids = register_library_videos(batch, count=2)
    for video_id in ids:
        batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "旧字幕")])
    calls, image_calls = [], []
    original = transcription_media.transcribe_video_audio

    def fail_once(*args, **kwargs):
        if not calls:
            calls.append("failed")
            raise ValueError("不能解码音轨")
        return original(*args, **kwargs)

    def prepare(store, video_id, *_args, selection, assign_images, **_kwargs):
        def extract(_progress, _stop):
            calls.append((video_id, assign_images, store.get_segments(video_id)[0].text))
            return {"status": "completed", "count": 1}
        return selection, extract

    def assign(store, video_id, **_kwargs):
        image_calls.append((video_id, store.get_segments(video_id)[0].text))

    monkeypatch.setattr(transcription_media, "transcribe_video_audio", fail_once)
    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    monkeypatch.setattr("classcue.question_evidence.visuals.assign_after_extraction", assign)
    response = batch.client.post("/api/batch/process", json={
        "video_ids": ids, "extract_slides": True, "force_retranscribe": True,
    })
    assert response.status_code == 202, response.text
    job = wait(batch, response.json()["job_id"])
    assert batch.ai == [ids[1]]
    assert calls == ["failed", (ids[0], False, "旧字幕"), (ids[1], True, "会考，必须掌握")]
    assert job["batch_entries"][0]["steps"] == [
        {"name": "slides", "status": "completed", "count": 1}, {"name": "transcribe", "status": "failed"},
    ]
    retry = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    assert wait(batch, retry.json()["id"])["batch_summary"]["completed"] == 2
    assert batch.ai == [ids[1], ids[0]]
    assert len(calls) == 3 and image_calls == [(ids[0], "会考，必须掌握")]


def test_interrupted_second_pass_retries_only_remaining_slides(batch, monkeypatch):
    ids = register_library_videos(batch, count=2)
    calls = []

    def prepare(_store, video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            calls.append(video_id)
            if video_id == ids[1] and calls.count(video_id) == 1:
                raise ProcessingCancelled("测试中断")
            return {"status": "completed", "count": 1}
        return selection, extract

    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    batch.outcomes.append(ApiUnavailable("测试中途断线"))
    response = batch.client.post("/api/batch/process", json={"video_ids": ids, "extract_slides": True})
    assert response.status_code == 202, response.text
    job = wait(batch, response.json()["job_id"])
    assert job["status"] == "interrupted" and job["batch_phase"] == "slides"
    retry = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    job = wait(batch, retry.json()["id"])
    assert job["status"] == "awaiting_api"
    assert calls == [*ids, ids[1]] and len(batch.asr) == 2 and batch.ai == [ids[0]]
    retry = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    assert wait(batch, retry.json()["id"])["batch_summary"]["completed"] == 2


def test_resumed_ppt_pass_preserves_results_after_subtitles_change(batch, monkeypatch):
    first, second = register_library_videos(batch, count=2)
    calls = []

    def prepare(_store, video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            calls.append(video_id)
            if len(calls) == 1:
                raise ProcessingCancelled("fixture stop during PPT")
            return {"status": "completed", "count": 1}
        return selection, extract

    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    start = batch.client.post("/api/batch/process", json={
        "video_ids": [first, second], "extract_slides": True, "force_retranscribe": True,
    })
    job = wait(batch, start.json()["job_id"])
    assert job["status"] == "interrupted" and calls == [first]
    batch.store.mark_transcribed(first, [TranscriptSegment(1, 0, 1000, "较新的字幕")])
    retry = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    job = wait(batch, retry.json()["id"])
    assert calls == [first, second]
    assert job["batch_entries"][0]["status"] == "failed"
    assert "视频或字幕在批次提交后已改变" in job["batch_entries"][0]["error"]
    assert batch.store.get_segments(first)[0].text == "较新的字幕"


def test_ppt_retry_can_finish_images_after_screenshots_were_published(batch, monkeypatch):
    video_id, = register_library_videos(batch, count=1)
    calls = []

    def prepare(store, _video_id, *_args, selection, **_kwargs):
        def extract(_progress, should_stop):
            if not calls:
                calls.append("saved")
                job_id = store.latest_batch_job()["id"]
                batch.application.state.jobs._cancel_events[job_id].set()
                assert should_stop()
                return {"status": "completed", "count": 1}
            calls.append("cached-and-images-assigned")
            return {"status": "cached", "count": 1}
        return selection, extract

    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    start = batch.client.post("/api/batch/process", json={"video_ids": [video_id], "extract_slides": True})
    job = wait(batch, start.json()["job_id"])
    assert job["status"] == "interrupted"
    assert not job["batch_entries"][0].get("steps")
    retry = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    job = wait(batch, retry.json()["id"])
    assert calls == ["saved", "cached-and-images-assigned"]
    assert job["batch_entries"][0]["steps"] == [{"name": "slides", "status": "skipped", "count": 1}]
    assert batch.ai == [video_id]


def test_skipping_the_last_paused_slide_keeps_earlier_ai_retryable(batch, monkeypatch):
    first, second = register_library_videos(batch, count=2)
    calls = []

    def prepare(_store, video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            calls.append(video_id)
            if video_id == second:
                raise ResourcePaused("fixture PPT pause")
            return {"status": "completed", "count": 1}
        return selection, extract

    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    batch.outcomes.append(ApiUnavailable("offline"))
    start = batch.client.post("/api/batch/process", json={"video_ids": [first, second], "extract_slides": True})
    job = wait(batch, start.json()["job_id"])
    assert job["status"] == "resource_paused"
    resume = batch.client.post(f"/api/jobs/{job['id']}/resume", json={"skip_current": True})
    assert resume.status_code == 202, resume.text
    job = wait(batch, resume.json()["job_id"])
    assert job["status"] == "awaiting_api"
    assert job["batch_entries"][1]["status"] == "skipped"
    retry = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    assert wait(batch, retry.json()["id"])["batch_summary"]["completed"] == 1
    assert calls == [first, second] and batch.ai == [first, first]


@pytest.mark.parametrize("same_publication", [True, False])
def test_retry_uses_only_the_current_batch_analysis_publication(batch, monkeypatch, same_publication):
    video_id, = register_library_videos(batch, count=1)
    calls = []

    def analyze(store, current_video, _judge, **kwargs):
        mode = kwargs["analysis_mode"]
        checkpoint_analysis_publication(current_video, mode, "fixture-attempt")
        published = "fixture-attempt" if same_publication else "another-task"
        store.publish_exam_results(current_video, mode, [], "fixture-signature", published)
        raise ProcessingCancelled("fixture stop before the batch saves the result")

    def prepare(_store, current_video, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            calls.append(current_video)
            return {"status": "completed", "count": 1}
        return selection, extract

    monkeypatch.setattr("classcue.video_processing.batch.analyze_prepared_video_once", analyze)
    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    start = batch.client.post("/api/batch/process", json={"video_ids": [video_id], "extract_slides": True})
    job = wait(batch, start.json()["job_id"])
    assert job["status"] == "interrupted" and not calls
    monkeypatch.setattr(api_main, "resolve_interface_key", lambda *_: "")
    retry = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    job = wait(batch, retry.json()["id"])
    assert job["status"] == ("completed" if same_publication else "awaiting_api")
    assert calls == [video_id]


def test_batch_checkpoint_failure_unlocks_the_video_and_stops_later_work(batch, monkeypatch):
    first, second = register_library_videos(batch, count=2)
    original = batch.store.update_job
    failed = False

    def update(job_id, **kwargs):
        nonlocal failed
        if not failed and (request := kwargs.get("request_json")):
            entry = json.loads(request)["entries"][0]
            if entry["status"] == "pending_ai" and batch.store.get_video(first)["status"] == "processing":
                failed = True
                raise sqlite3.OperationalError("fixture save error")
        return original(job_id, **kwargs)

    monkeypatch.setattr(batch.store, "update_job", update)
    monkeypatch.setattr(api_main, "prepare_extraction", lambda *_a, **_k: pytest.fail("unexpected PPT"))
    start = batch.client.post("/api/batch/process", json={"video_ids": [first, second], "extract_slides": True})
    job = wait(batch, start.json()["job_id"])
    assert failed and job["status"] == "failed" and "无法保存批处理进度" in job["error_message"]
    assert batch.store.get_video(first)["status"] == "transcribed"
    assert not batch.store.has_transcript(second) and not batch.ai


def test_local_ai_input_error_keeps_later_videos_and_slides_running(batch, monkeypatch):
    ids = register_library_videos(batch, count=2)
    calls = []

    def prepare(_store, video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            calls.append(video_id)
            return {"status": "completed", "count": 1}
        return selection, extract

    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    batch.outcomes.append(ApiUnavailable("fixture input too long", status_code=400, code="context_length_exceeded"))
    start = batch.client.post("/api/batch/process", json={"video_ids": ids, "extract_slides": True})
    job = wait(batch, start.json()["job_id"])
    assert job["status"] == "completed" and job["batch_summary"]["failed"] == 1
    assert job["batch_summary"]["awaiting_ai"] == 0 and batch.ai == calls == ids


def test_combined_batch_publishes_replacement_before_ppt_and_retries_ppt_without_analysis(batch, monkeypatch):
    ids = register_library_videos(batch, count=2)
    for video_id in ids:
        batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "旧字幕")])
    calls = []

    def prepare(store, video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            assert store.get_segments(video_id)[0].text == "会考，必须掌握"
            calls.append(video_id)
            if video_id == ids[0] and calls.count(video_id) == 1:
                raise ValueError("没有稳定的 PPT 画面")
            return {"status": "completed", "count": 1}
        return selection, extract

    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    response = batch.client.post("/api/batch/process", json={
        "video_ids": ids, "extract_slides": True, "force_retranscribe": True,
    })
    assert response.status_code == 202, response.text
    job = wait(batch, response.json()["job_id"])
    assert job["batch_summary"]["failed"] == 1
    assert job["batch_entries"][0]["error"] == "PPT 提取失败：没有稳定的 PPT 画面"
    assert batch.ai == ids and calls == ids and len(batch.asr) == 2
    retry = batch.client.post(f"/api/jobs/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    assert wait(batch, retry.json()["id"])["batch_summary"]["completed"] == 2
    assert batch.ai == ids and calls == [*ids, ids[0]] and len(batch.asr) == 2


def test_selected_video_trash_validates_the_full_selection_and_undo_restores_one_operation(batch, monkeypatch):
    from classcue.library_edit import recovery

    ids = register_library_videos(batch)
    source_paths = {video_id: Path(batch.store.get_video(video_id)["video_path"]) for video_id in ids}
    monkeypatch.setattr(recovery, "recycle_directory", lambda _path: None)
    rejected = batch.client.post("/api/library/trash", json={"video_ids": [ids[0], max(ids) + 1]})
    assert rejected.status_code == 400
    assert all(path.is_file() for path in source_paths.values())
    removed = batch.client.post("/api/library/trash", json={"video_ids": [ids[0], ids[2], ids[0]]})
    assert removed.status_code == 200, removed.text
    assert removed.json()["videos"] == 2
    assert [row["id"] for row in batch.store.list_videos()] == [ids[1]]
    undo = batch.client.post("/api/library/undo")
    assert undo.status_code == 200, undo.text
    assert undo.json()["operation_id"] == removed.json()["operation_id"]
    assert all(batch.store.get_video(video_id) is not None for video_id in ids)
    assert all(path.is_file() for path in source_paths.values())
    redo = batch.client.post("/api/library/redo")
    assert redo.status_code == 200, redo.text
    assert [row["id"] for row in batch.store.list_videos()] == [ids[1]]


def test_multiple_recall_modes_share_one_transcription_per_video(batch):
    ids = register_library_videos(batch, count=2)
    response = batch.client.post("/api/batch/process", json={
        "video_ids": ids, "analysis_modes": ["high_recall", "medium_recall", "low_recall"],
    })
    assert wait(batch, response.json()["job_id"])["status"] == "completed"
    assert len(batch.asr) == 2
    assert batch.ai == [ids[0]] * 3 + [ids[1]] * 3
    assert batch.modes == ["high_recall", "medium_recall", "low_recall"] * 2
    for video_id in ids:
        assert all(batch.store.get_analysis_run(video_id, mode)["status"] == "completed"
                   for mode in ["high_recall", "medium_recall", "low_recall"])


def test_multi_recall_retry_skips_modes_already_completed_in_this_batch(batch):
    ids = register_library_videos(batch, count=2)
    batch.outcomes.extend([None, ApiUnavailable("fixture offline")])
    response = batch.client.post("/api/batch/process", json={
        "video_ids": ids, "analysis_modes": ["medium_recall", "low_recall"],
    })
    job = wait(batch, response.json()["job_id"])
    assert job["status"] == "awaiting_api"
    assert len(batch.asr) == 2
    state = json.loads(batch.store.get_job(job["id"])["request_json"])
    assert state["entries"][0]["completed_modes"] == ["medium_recall"]
    retry = batch.client.post(f'/api/jobs/{job["id"]}/retry')
    assert wait(batch, retry.json()["id"])["status"] == "completed"
    assert list(zip(batch.ai, batch.modes)).count((ids[0], "medium_recall")) == 1
    assert batch.modes == ["medium_recall", "low_recall", "low_recall", "medium_recall", "low_recall"]
    assert len(batch.asr) == 2


def test_selected_batch_reuses_subtitles_and_retries_only_unfinished_ai(batch):
    ids = register_library_videos(batch, count=2)
    batch.store.mark_transcribed(ids[0], [TranscriptSegment(1, 0, 1000, "cached subtitle")])
    batch.outcomes.append(ApiUnavailable("fixture offline"))
    response = batch.client.post("/api/batch/process", json={"video_ids": ids})
    job = wait(batch, response.json()["job_id"])
    assert job["status"] == "awaiting_api"
    assert len(batch.asr) == 1
    assert job["batch_summary"]["awaiting_ai"] == 2
    retry = batch.client.post(f'/api/jobs/{job["id"]}/retry')
    assert retry.status_code == 202
    assert wait(batch, retry.json()["id"])["status"] == "completed"
    assert len(batch.asr) == 1


def test_selected_and_folder_inputs_deduplicate_registered_videos(batch):
    ids = register_library_videos(batch, count=2)
    folder_id = batch.store.create_folder("course")
    for id in ids:
        batch.store.set_video_folder(id, folder_id)
    response = batch.client.post("/api/batch/process", json={"video_ids": ids, "folder_ids": [folder_id]})
    assert response.status_code == 202
    assert response.json()["total"] == 2
    assert wait(batch, response.json()["job_id"])["batch_summary"]["completed"] == 2
    assert len(batch.asr) == 2


@pytest.mark.parametrize("values", [[], [0], [-1], [True], ["1"], [1.5]])
def test_selected_batch_rejects_invalid_id_lists_before_creating_jobs(batch, values):
    response = batch.client.post("/api/batch/process", json={"video_ids": values})
    assert response.status_code == 422
    assert batch.store.latest_batch_job() is None
    assert batch.asr == batch.ai == []


def test_selected_batch_validates_all_records_and_files_before_submitting(batch):
    ids = register_library_videos(batch)
    assert batch.client.post("/api/batch/process", json={"video_ids": [ids[0], 999999]}).status_code == 404
    Path(batch.store.get_video(ids[1])["video_path"]).unlink()
    assert batch.client.post("/api/batch/process", json={"video_ids": [ids[0], ids[1]]}).status_code == 400
    batch.store.set_status(ids[2], "processing")
    assert batch.client.post("/api/batch/process", json={"video_ids": [ids[0], ids[2]]}).status_code == 409
    assert batch.store.latest_batch_job() is None
    assert batch.asr == batch.ai == []


@pytest.mark.parametrize("status", ["running", "resource_paused"])
def test_selected_batch_cannot_start_while_another_job_is_running_or_paused(batch, status):
    ids = register_library_videos(batch, count=2)
    batch.store.create_job("busy", "video_process", ids[0])
    batch.store.update_job("busy", status=status)
    assert batch.client.post("/api/batch/process", json={"video_ids": ids}).status_code == 409
    assert batch.asr == batch.ai == []


def test_import_is_persisted_before_source_deletion(batch, monkeypatch):
    root = folder(batch)
    original = Path.unlink
    receipts = []

    def unlink(path, *args, **kwargs):
        if path.parent == root:
            state = json.loads(batch.store.latest_batch_job()["request_json"])
            entry = next(entry for entry in state["entries"] if entry["source_path"] == str(path))
            assert entry["video_id"] and entry["status"] == "pending_asr"
            assert batch.store.get_video(entry["video_id"])["library_folder_id"]
            receipts.append(entry["video_id"])
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    job = start(batch, root)
    assert job["status"] == "completed"
    assert job["batch_summary"]["completed"] == 2
    assert len(receipts) == 2 and not list(root.iterdir())
    assert "2 个完成" in job["message"]


def test_copy_batch_retains_sources_and_retry_reuses_library_and_subtitles(batch):
    root = folder(batch)
    data = batch.client.get("/api/settings/directories").json()
    payload = {key: data[key] for key in ("asr_storage_root", "audio_cache_dir", "log_dir", "video_library_dir")}
    payload["delete_source_after_import"] = False
    assert batch.client.put("/api/settings/directories", json=payload).status_code == 200
    batch.outcomes.append(ApiUnavailable("fixture API unavailable"))
    job = start(batch, root)
    assert job["status"] == "awaiting_api"
    assert len(batch.asr) == 2
    assert len(list(root.glob("*.mp4"))) == 2
    for source in root.iterdir():
        source.unlink()
    response = batch.client.post(f'/api/jobs/{job["id"]}/retry')
    assert response.status_code == 202, response.text
    retried = wait(batch, response.json()["id"])
    assert retried["status"] == "completed"
    assert len(batch.asr) == 2
    for video in batch.store.list_videos():
        assert Path(video["video_path"]).is_file()


def test_cross_batch_same_name_and_renamed_source_folder(batch):
    first = folder(batch, "first/course", 1)
    second = folder(batch, "second/course", 1)
    start(batch, first)
    start(batch, second)
    folders = batch.store.list_folders()
    assert {row["name"] for row in folders} == {"course", "course (1)"}
    original_id = next(row["id"] for row in folders if row["name"] == "course")
    batch.store.update_folder(original_id, "user-renamed")
    (first / "new.mp4").write_bytes(b"new content")
    start(batch, first)
    assert len(batch.store.list_folders()) == 2
    assert len(batch.store.list_folder_videos(original_id)) == 2


def test_same_request_same_name_does_not_merge(batch):
    one = folder(batch, "one/course", 1)
    two = folder(batch, "two/course", 1)
    response = batch.client.post("/api/batch/process", json={"folders": [str(one), str(two)]})
    wait(batch, response.json()["job_id"])
    assert {row["name"] for row in batch.store.list_folders()} == {"course", "course (1)"}


def test_duplicate_keeps_original_path_folder_and_review_edits(batch):
    one = folder(batch, "one", 1)
    start(batch, one)
    video = batch.store.list_videos()[0]
    marker = batch.store.add_marker(video["id"], 0, 500, "exam", "", "", "", .9, "medium_recall")
    batch.store.set_marker_jump_time(marker, 100)
    two = folder(batch, "two", 0)
    source = two / "other-name.mp4"
    source.write_bytes(Path(video["video_path"]).read_bytes())
    job = start(batch, two)
    updated = batch.store.get_video(video["id"])
    assert updated["video_path"] == video["video_path"]
    assert updated["library_folder_id"] == video["library_folder_id"]
    assert updated["filename"] == video["filename"]
    assert source.exists()
    assert len(batch.asr) == 1
    assert batch.store.list_markers(video["id"])[0]["user_start_ms"] == 100
    assert "重复视频" in job["batch_entries"][0]["warning"]


@pytest.mark.parametrize("failure", [
    ConnectionError("offline"), TimeoutError("timeout"), ApiUnavailable("missing settings"),
    # HTTP statuses share the same batch recovery path after classification.
    ApiUnavailable("HTTP 429", status_code=429),
])
def test_api_failure_finishes_all_asr_then_retry_uses_latest_key(batch, monkeypatch, failure):
    root = folder(batch, count=3)
    batch.outcomes.append(failure)
    job = start(batch, root)
    assert job["status"] == "awaiting_api"
    assert len(batch.asr) == 3 and len(batch.ai) == 1
    assert job["batch_summary"]["awaiting_ai"] == 3
    assert all(row["status"] == "transcribed" for row in batch.store.list_videos())
    assert all(batch.store.get_segments(row["id"]) for row in batch.store.list_videos())
    assert not list(root.iterdir())
    video = batch.store.list_videos()[0]
    renamed = Path(video["video_path"]).with_name("renamed.mp4")
    Path(video["video_path"]).rename(renamed)
    batch.store.update_video_file(video["id"], renamed)
    monkeypatch.setattr(api_main, "resolve_interface_key", lambda *_: "new-key")
    response = batch.client.post(f'/api/jobs/{job["id"]}/retry')
    assert response.status_code == 202
    result = wait(batch, response.json()["id"])
    assert result["status"] == "completed"
    assert result["batch_summary"]["completed"] == 3
    assert len(batch.asr) == 3 and len(batch.ai) == 4
    assert batch.keys == ["fixture-key", "new-key"]
    assert batch.client.get("/api/batch/latest").json()["id"] == result["id"]


def test_missing_configuration_does_not_block_asr(batch, monkeypatch):
    monkeypatch.setattr(api_main, "resolve_interface_key", lambda *_: "")
    job = start(batch, folder(batch))
    assert job["status"] == "awaiting_api"
    assert len(batch.asr) == 2 and batch.ai == []


def test_running_batch_uses_original_connection_after_global_switch(batch, monkeypatch):
    settings = SimpleNamespace(active_profile=ProviderProfile(base_url="https://original.test/v1", model="original"))
    monkeypatch.setattr(api_main, "load_provider_settings", lambda: settings)
    monkeypatch.setattr(api_main, "resolve_interface_key", lambda profile, _: f"{profile.model}-key")
    original_factory = api_main.create_judge
    used = []

    def create(profile, key, *args, **kwargs):
        used.append((profile.model, key))
        # Another settings request switches the global connection during this job.
        settings.active_profile = ProviderProfile(base_url="https://new.test/v1", model="new")
        return original_factory(profile, key, *args, **kwargs)

    monkeypatch.setattr(api_main, "create_judge", create)
    job = start(batch, folder(batch, count=3))
    assert job["batch_summary"]["completed"] == 3
    assert used and all(item == ("original", "original-key") for item in used)
    start(batch, folder(batch, name="next-job", count=1))
    assert used[-1] == ("new", "new-key")

def test_retry_saved_subtitles_does_not_require_asr_model(batch, monkeypatch):
    batch.outcomes.append(ConnectionError("offline"))
    job = start(batch, folder(batch))
    monkeypatch.setattr(transcription_execution, "get_model", lambda *_: pytest.fail("Saved subtitles must not look up ASR"))
    monkeypatch.setattr(api_main, "require_selectable_model", lambda *_: pytest.fail("Saved subtitles must not validate ASR"))
    response = batch.client.post(f'/api/jobs/{job["id"]}/retry')
    assert response.status_code == 202
    assert wait(batch, response.json()["id"])["batch_summary"]["completed"] == 2
    assert len(batch.asr) == 2

def test_asr_timeout_is_not_misclassified_as_api_outage(batch, monkeypatch):
    original = transcription_media.transcribe_video_audio
    first = True

    def transcribe(*args, **kwargs):
        nonlocal first
        if first:
            first = False
            raise TimeoutError("ASR decoder timeout")
        return original(*args, **kwargs)

    monkeypatch.setattr(transcription_media, "transcribe_video_audio", transcribe)
    job = start(batch, folder(batch))
    assert job["status"] == "completed"
    assert job["batch_summary"]["failed"] == 1
    assert job["batch_summary"]["completed"] == 1
    assert len(batch.ai) == 1


def test_semantic_error_is_local_and_successful_items_not_retried(batch):
    batch.outcomes.append(ValueError("invalid evidence"))
    job = start(batch, folder(batch))
    assert job["status"] == "completed"
    assert job["batch_summary"]["failed"] == 1
    assert job["batch_summary"]["completed"] == 1
    assert len(batch.ai) == 2
    response = batch.client.post(f'/api/jobs/{job["id"]}/retry')
    retried = wait(batch, response.json()["id"])
    assert retried["batch_summary"]["completed"] == 2
    assert len(batch.ai) == 3 and len(batch.asr) == 2


@pytest.mark.parametrize("extract_slides", [False, True], ids=["asr", "asr-and-ppt"])
def test_resource_pause_preserves_complete_queue_and_ai_waiting(batch, monkeypatch, extract_slides):
    original = transcription_media.transcribe_video_audio
    calls = 0
    slide_calls = []

    def prepare(_store, video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            slide_calls.append((video_id, selection.backend, selection.min_stable_seconds))
            return {"status": "completed", "count": 1}
        return selection, extract

    def pause(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise ResourcePaused("fixture out of memory")
        return original(*args, **kwargs)

    monkeypatch.setattr(transcription_media, "transcribe_video_audio", pause)
    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    batch.outcomes.append(ConnectionError("offline"))
    assert batch.client.put("/api/slides/selection", json={"backend": "cpu", "min_stable_seconds": 4}).is_success
    response = batch.client.post("/api/batch/process", json={
        "folders": [str(folder(batch, count=3))], "extract_slides": extract_slides,
    })
    assert response.status_code == 202, response.text
    job = wait(batch, response.json()["job_id"])
    assert job["status"] == "resource_paused"
    request = json.loads(batch.store.get_job(job["id"])["request_json"])
    assert len(request["entries"]) == 3
    assert request["entries"][0]["status"] == "pending_ai"
    assert batch.client.put("/api/slides/selection", json={"backend": "auto", "min_stable_seconds": 2}).is_success
    response = batch.client.post(f'/api/jobs/{job["id"]}/resume', json={"skip_current": True})
    assert response.status_code == 202, response.text
    resumed = wait(batch, response.json()["job_id"])
    assert resumed["batch_summary"]["completed"] == 2
    assert resumed["batch_summary"]["skipped"] == 1
    assert len(batch.asr) == 2
    if extract_slides:
        assert slide_calls == [
            (resumed["batch_entries"][index]["video_id"], "cpu", 4) for index in (0, 2)
        ]
    else:
        assert not slide_calls


def test_forced_batch_resume_retranscribes_only_entries_still_using_old_subtitles(batch, monkeypatch):
    from classcue.video_transcription import models as asr_models

    settings = batch.root / "asr-selection.json"
    monkeypatch.setattr(asr_models, "SETTINGS_PATH", settings)
    settings.write_text('{"dolphin_device":"cpu"}', encoding="utf-8")
    root = folder(batch, count=3)
    ids = []
    for path in sorted(root.glob("*.mp4")):
        video_id = batch.store.create_video(path.stem, path.name, str(path), str(path.with_suffix(".wav")), 1000)
        batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "旧字幕")])
        batch.store.set_analysis_run(video_id, "medium_recall", "completed", 0)
        batch.store.set_status(video_id, "review_ready")
        ids.append(video_id)
    attempts = []

    def transcribe(path, *_args, **kwargs):
        attempts.append((Path(path).stem, kwargs["asr_model_id"], asr_models.selected_dolphin_device()))
        if len(attempts) == 2:
            raise ResourcePaused("fixture out of memory")
        return [TranscriptSegment(1, 0, 1000, f"{Path(path).stem} 的新字幕")], 1000

    monkeypatch.setattr(transcription_media, "transcribe_video_audio", transcribe)
    response = batch.client.post("/api/batch/process", json={
        "video_ids": ids, "asr_model_id": "dolphin-small-cn", "force_retranscribe": True,
    })
    assert response.status_code == 202, response.text
    paused = wait(batch, response.json()["job_id"])
    assert paused["status"] == "resource_paused"
    assert [entry["status"] for entry in paused["batch_entries"]] == ["completed", "pending_asr", "pending_asr"]
    assert batch.store.get_segments(ids[1])[0].text == "旧字幕"
    assert batch.store.get_analysis_run(ids[1], "medium_recall")["status"] == "completed"
    settings.write_text('{"dolphin_device":"gpu"}', encoding="utf-8")

    resumed = batch.client.post(f'/api/jobs/{paused["id"]}/resume')
    assert resumed.status_code == 202, resumed.text
    assert wait(batch, resumed.json()["job_id"])["batch_summary"]["completed"] == 3
    assert attempts == [(name, "dolphin-small-cn", "cpu") for name in ("lesson-0", "lesson-1", "lesson-1", "lesson-2")]
    assert [batch.store.get_segments(video_id)[0].text for video_id in ids] == [
        f"lesson-{index} 的新字幕" for index in range(3)
    ]


def test_forced_batch_retry_only_runs_ai_after_saving_new_subtitles(batch, monkeypatch):
    path = next(folder(batch, count=1).glob("*.mp4"))
    video_id = batch.store.create_video(path.stem, path.name, str(path), str(path.with_suffix(".wav")), 1000)
    batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "旧字幕")])
    batch.outcomes.append(ConnectionError("fixture AI unavailable"))
    response = batch.client.post("/api/batch/process", json={"video_ids": [video_id], "force_retranscribe": True})
    assert response.status_code == 202, response.text
    waiting = wait(batch, response.json()["job_id"])
    assert waiting["status"] == "awaiting_api"
    saved = batch.store.get_segments(video_id)
    assert saved[0].text != "旧字幕"

    monkeypatch.setattr(api_main, "require_prepared_asr_model", lambda *_: pytest.fail("AI-only retry checked ASR"))
    response = batch.client.post(f'/api/jobs/{waiting["id"]}/retry')
    assert response.status_code == 202, response.text
    assert wait(batch, response.json()["id"])["batch_summary"]["completed"] == 1
    assert batch.store.get_segments(video_id) == saved
    assert batch.asr == [path.name]
    assert batch.ai == [video_id, video_id]


def force_batch_crash(root, point, extract_slides=False):
    """Subprocess entry. Exit between SQL writes or immediately after commit."""
    root = Path(root)
    store = VideoStore(root / "workspace" / "project.db")
    api_main.DIRECTORY_PROJECT_ROOT = root / "app"
    api_main.selected_model_id = lambda: "whisper-turbo"
    api_main.require_selectable_model = lambda _: None
    api_main.require_prepared_asr_model = lambda _: None
    transcription_media.transcribe_video_audio = lambda *_a, **_k: (
        [TranscriptSegment(1, 0, 1000, "首次重转字幕")], 1000,
    )
    path = root / "crash-video.mp4"
    path.write_bytes(b"synthetic source")
    video_id = store.create_video("crash-digest", path.name, str(path), str(path.with_suffix(".wav")), 1000)
    store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "旧字幕")])
    store.set_analysis_run(video_id, "medium_recall", "completed", 0)
    store.set_status(video_id, "review_ready")

    if point == "before":
        connect = store.connect

        def connect_with_exit():
            db = connect()
            db.set_trace_callback(lambda sql: os._exit(73) if sql.startswith("INSERT INTO batch_transcript_publications") else None)
            return db

        store.connect = connect_with_exit
    else:
        replace = store.replace_transcript_for_reanalysis

        def replace_then_exit(*args, **kwargs):
            replace(*args, **kwargs)
            os._exit(73)

        store.replace_transcript_for_reanalysis = replace_then_exit
    app = api_main.create_app(store)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        response = client.post("/api/batch/process", json={
            "video_ids": [video_id], "force_retranscribe": True, "extract_slides": extract_slides,
        })
        assert response.status_code == 202, response.text
        app.state.jobs.executor.submit(lambda: None).result(timeout=25)
    raise AssertionError("worker did not reach the crash point")


@pytest.mark.parametrize("point", ["before", "after"])
@pytest.mark.parametrize("extract_slides", [False, True], ids=["asr", "asr-and-ppt"])
def test_forced_batch_crash_retries_only_uncommitted_subtitle_publication(batch, monkeypatch, point, extract_slides):
    root = batch.root / f"crash-{point}"
    root.mkdir()
    child = subprocess.run(
        [sys.executable, "-c", "from tests.test_web_batch import force_batch_crash; import sys; "
         "force_batch_crash(sys.argv[1], sys.argv[2], sys.argv[3] == 'True')", str(root), point, str(extract_slides)],
        timeout=40,
    )
    assert child.returncode == 73
    store = VideoStore(root / "workspace" / "project.db")
    origin = store.latest_batch_job()
    entry, = json.loads(origin["request_json"])["entries"]
    assert not entry.get("retranscribed")
    video_id = entry["video_id"]
    committed = point == "after"
    first_result = store.get_segments(video_id)[0].text
    assert first_result == ("首次重转字幕" if committed else "旧字幕")
    assert (store.get_analysis_run(video_id, "medium_recall") is None) == committed
    assert bool(store.batch_transcript_publications(origin["id"])) == committed
    if committed:
        monkeypatch.setattr(api_main, "require_prepared_asr_model", lambda *_: pytest.fail("AI-only retry checked ASR"))

    slide_calls = []

    def prepare(_store, video_id, *_args, selection, **_kwargs):
        def extract(_progress, _stop):
            slide_calls.append(video_id)
            return {"status": "completed", "count": 1}
        return selection, extract

    monkeypatch.setattr(api_main, "prepare_extraction", prepare)
    app = api_main.create_app(store)
    with TestClient(app) as client:
        restarted = SimpleNamespace(store=store, application=app, client=client)
        interrupted = client.get(f"/api/jobs/{origin['id']}").json()
        assert interrupted["status"] == "interrupted"
        assert "retranscription_warning" not in interrupted
        batch.outcomes.extend([ConnectionError("unavailable"), ConnectionError("still unavailable")])
        previous = origin["id"]
        for _ in range(2):
            retry_from = previous if extract_slides else origin["id"]
            response = client.post(f"/api/jobs/{retry_from}/retry")
            assert response.status_code == 202, response.text
            previous = response.json()["id"]
            assert wait(restarted, previous)["status"] == "awaiting_api"
        response = client.post(f"/api/jobs/{previous}/retry")
        assert response.status_code == 202, response.text
        assert wait(restarted, response.json()["id"])["batch_summary"]["completed"] == 1
        # The direct successor knows the PPT outcome. An earlier snapshot may
        # still check the slide cache because it predates that outcome.
        retry_from = previous if extract_slides else origin["id"]
        assert client.post(f"/api/jobs/{retry_from}/retry").status_code == 409
    assert batch.asr == ([] if committed else ["crash-video.mp4"])
    assert slide_calls == ([video_id] if extract_slides else [])
    assert store.get_segments(video_id)[0].text == ("首次重转字幕" if committed else "会考，必须掌握")
    assert (root / "crash-video.mp4").read_bytes() == b"synthetic source"


def test_old_forced_batch_resume_without_warning_if_only_ambiguous_item_is_skipped(batch):
    paths = sorted(folder(batch, count=2).glob("*.mp4"))
    current, remaining = [
        batch.store.create_video(path.stem, path.name, str(path), str(path.with_suffix(".wav")), 1000)
        for path in paths
    ]
    batch.store.mark_transcribed(current, [TranscriptSegment(1, 0, 1000, "保留的字幕")])
    state = {"kind": "batch", "version": 2, "options": {"force_retranscribe": True}, "current_index": 0, "folders": [],
             "entries": [{"video_id": video_id, "status": "pending_asr"} for video_id in (current, remaining)]}
    batch.store.create_job("old-paused", "batch_video_process")
    batch.store.update_job("old-paused", status="resource_paused", request_json=json.dumps(state))
    job = batch.client.get("/api/jobs/old-paused").json()
    assert job["retranscription_warning"]["confirmation"]
    assert "skip_retranscription_warning" not in job
    assert batch.client.post("/api/jobs/old-paused/resume").status_code == 409
    response = batch.client.post("/api/jobs/old-paused/resume", json={"skip_current": True})
    assert response.status_code == 202, response.text
    assert wait(batch, response.json()["job_id"])["batch_summary"]["skipped"] == 1
    assert batch.asr == [paths[1].name]
    assert batch.store.get_segments(current)[0].text == "保留的字幕"


def test_legacy_retry_warns_for_registered_copy_before_recording_its_video_id(batch):
    root = folder(batch, count=1)
    source, = root.glob("*.mp4")
    state = make_batch(preview_directories([str(root)]), {"force_retranscribe": True})
    digest = batch.store.file_hash(source)
    library_root = Path(batch.client.get("/api/settings/directories").json()["video_library_dir"])
    video_id, copy, _, _ = register_managed_video(batch.store, source, batch.root / "audio", library_root)
    batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "要保留的字幕")])
    state["entries"][0]["content_hash"] = digest
    assert not source.exists()
    batch.store.create_job("old-import", "batch_video_process")
    batch.store.update_job("old-import", status="interrupted", request_json=json.dumps(state))
    warning = batch.client.get("/api/jobs/old-import").json()["retranscription_warning"]
    assert batch.client.post("/api/jobs/old-import/retry").status_code == 409
    assert batch.store.get_segments(video_id)[0].text == "要保留的字幕"

    response = batch.client.post("/api/jobs/old-import/retry", json={
        "retranscription_confirmation": warning["confirmation"],
    })
    assert response.status_code == 202, response.text
    outcome = wait(batch, response.json()["id"])
    assert outcome["batch_summary"]["completed"] == 1, outcome["batch_entries"]
    assert batch.asr == [Path(batch.store.get_video(video_id)["video_path"]).name]


@pytest.mark.parametrize("during_asr", [False, True])
def test_capture_added_after_warning_is_preserved(batch, monkeypatch, during_asr):
    path, = folder(batch, count=1).glob("*.mp4")
    video_id = batch.store.create_video("digest", path.name, str(path), str(path.with_suffix(".wav")), 1000)
    batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "旧字幕")])
    marker_id = batch.store.create_manual_question(video_id, 500)["id"]
    job_id = "old-capture"
    state = {"kind": "batch", "version": 2, "options": {"force_retranscribe": True}, "folders": [],
             "entries": [{"video_id": video_id, "status": "pending_asr"}]}
    batch.store.create_job(job_id, "batch_video_process")
    batch.store.update_job(job_id, status="interrupted", request_json=json.dumps(state))
    warning = batch.client.get(f"/api/jobs/{job_id}").json()["retranscription_warning"]
    capture_ids = []

    def capture_png():
        image = io.BytesIO()
        Image.new("RGB", (12, 12)).save(image, format="PNG")
        return image.getvalue()

    if during_asr:
        def transcribe(*_args, **_kwargs):
            # The HTTP route already rejects edits during ASR. Exercise the
            # database guard against a write from another store instance.
            capture = QuestionCaptures(VideoStore(batch.store.path)).add(marker_id, 500, capture_png())
            capture_ids.append(capture["id"])
            return [TranscriptSegment(1, 0, 1000, "将冲突的字幕")], 1000

        monkeypatch.setattr(transcription_media, "transcribe_video_audio", transcribe)
    else:
        capture = batch.client.post(f"/api/markers/{marker_id}/question/captures?captured_at_ms=500",
                                    headers={"Content-Type": "image/png"}, content=capture_png())
        assert capture.status_code == 201, capture.text
        capture_ids.append(capture.json()["id"])
        current = batch.client.get(f"/api/jobs/{job_id}").json()["retranscription_warning"]
        assert current["confirmation"] != warning["confirmation"]
    response = batch.client.post(f"/api/jobs/{job_id}/retry", json={
        "retranscription_confirmation": warning["confirmation"],
    })
    if during_asr:
        assert response.status_code == 202, response.text
        result = wait(batch, response.json()["id"])
        assert result["batch_summary"]["failed"] == 1
        assert "保留当前结果" in result["batch_entries"][0]["error"]
    else:
        assert response.status_code == 409
    capture_id, = capture_ids
    assert batch.client.get(f"/api/markers/{marker_id}/question/captures/{capture_id}").status_code == 200
    assert batch.store.get_segments(video_id)[0].text == "旧字幕"
    assert not batch.store.batch_transcript_publications(job_id)


def test_legacy_retry_protects_duplicate_discovered_after_confirmation(batch):
    root = folder(batch, count=2)
    source = root / "lesson-0.mp4"
    state = make_batch(preview_directories([str(root)]), {"force_retranscribe": True})
    duplicate = batch.root / "duplicate.mp4"
    duplicate.write_bytes(source.read_bytes())
    library_root = Path(batch.client.get("/api/settings/directories").json()["video_library_dir"])
    video_id, copy, _, _ = register_managed_video(batch.store, duplicate, batch.root / "audio", library_root)
    batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "提示前字幕")])
    job_id = "old-unhashed"
    batch.store.create_job(job_id, "batch_video_process")
    batch.store.update_job(job_id, status="interrupted", request_json=json.dumps(state))
    warning = batch.client.get(f"/api/jobs/{job_id}").json()["retranscription_warning"]
    batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "提示后修订")])

    response = batch.client.post(f"/api/jobs/{job_id}/retry", json={
        "retranscription_confirmation": warning["confirmation"],
    })
    assert response.status_code == 202, response.text
    result = wait(batch, response.json()["id"])
    assert result["batch_summary"]["completed"] == 1
    assert result["batch_summary"]["failed"] == 1
    blocked, = [entry for entry in result["batch_entries"] if entry["video_id"] == video_id]
    assert "单独发起重新转写" in blocked["error"]
    assert not result["can_retry"]
    assert batch.client.post(f"/api/jobs/{result['id']}/retry").status_code == 409
    assert source.is_file() and copy.is_file()
    assert batch.store.get_segments(video_id)[0].text == "提示后修订"
    assert batch.asr == ["lesson-1.mp4"]


@pytest.mark.parametrize("changed", ["media", "transcript", "manual_marker"])
def test_forced_batch_retry_preserves_results_changed_after_job_submission(batch, monkeypatch, changed):
    path, = folder(batch, count=1).glob("*.mp4")
    video_id = batch.store.create_video("digest", path.name, str(path), str(path.with_suffix(".wav")), 1000)
    batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "旧字幕")])
    if changed == "manual_marker":
        transcribe = transcription_media.transcribe_video_audio

        def fail_decode(*_args, **_kwargs):
            raise ValueError("fixture decode failure")

        monkeypatch.setattr(transcription_media, "transcribe_video_audio", fail_decode)
    batch.outcomes.append(ConnectionError("fixture unavailable"))
    response = batch.client.post("/api/batch/process", json={"video_ids": [video_id], "force_retranscribe": True})
    job_id = response.json()["job_id"]
    wait(batch, job_id)

    if changed == "media":
        path.write_bytes(b"replacement media of a different size")
    elif changed == "transcript":
        batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "后续修订版")])
    else:
        monkeypatch.setattr(transcription_media, "transcribe_video_audio", transcribe)
        batch.store.add_marker(video_id, 0, 900, "手动添加的题目", "", "", "MANUAL-fixture", 1.0)

    segments = batch.store.get_segments(video_id)
    job = batch.client.get(f"/api/jobs/{job_id}").json()
    assert not job["can_retry"]
    assert "保留当前结果" in job["batch_entries"][0]["error"]
    assert batch.client.post(f"/api/jobs/{job_id}/retry").status_code == 409
    assert batch.store.get_segments(video_id) == segments
    assert batch.asr == ([] if changed == "manual_marker" else [path.name])


@pytest.mark.parametrize("nested", [False, True])
def test_restart_recovers_import_manifest_without_original_source(batch, nested):
    root = folder(batch, count=0 if nested else 1)
    source_directory = folder(batch, "course/chapter", 1) if nested else root
    options = api_main.VideoProcessPayload(asr_model_id="whisper-turbo")
    state = make_batch(preview_directories([str(root)]), options.model_dump())
    entry = state["entries"][0]
    entry["content_hash"] = batch.store.file_hash(Path(entry["source_path"]))
    folder_id = batch.store.import_folder(root)
    if nested:
        folder_id = batch.store.import_folder(source_directory, folder_id)
    video_id, _path, _, _ = register_managed_video(
        batch.store, entry["source_path"], batch.root / "audio", batch.root / "library",
    )
    batch.store.set_video_folder(video_id, folder_id)
    batch.store.create_job("interrupted-import", "batch_video_process")
    batch.store.update_job("interrupted-import", status="running", request_json=json.dumps(state))
    assert not Path(entry["source_path"]).exists()
    batch.store.mark_jobs_interrupted()
    response = batch.client.post("/api/jobs/interrupted-import/retry")
    assert response.status_code == 202
    result = wait(batch, response.json()["id"])
    assert result["status"] == "completed" and result["batch_summary"]["completed"] == 1
    assert len(batch.store.list_videos()) == 1
    assert batch.store.get_video(video_id)["library_folder_id"] == folder_id


def test_database_reopen_recovers_ids_of_inflight_batch(batch):
    root = folder(batch)
    batch.outcomes.append(ConnectionError("offline"))
    job = start(batch, root)
    batch.store.update_job(job["id"], status="running")
    state = json.loads(batch.store.get_job(job["id"])["request_json"])
    batch.store.set_status(state["entries"][0]["video_id"], "processing")
    reopened = VideoStore(batch.store.path)
    assert reopened.mark_jobs_interrupted() == 1
    assert reopened.get_video(state["entries"][0]["video_id"])["status"] == "failed"
    assert len(json.loads(reopened.get_job(job["id"])["request_json"])["entries"]) == 2
    response = batch.client.post(f'/api/jobs/{job["id"]}/retry')
    result = wait(batch, response.json()["id"])
    assert result["batch_summary"]["completed"] == 2
    assert len(batch.asr) == 2


def test_missing_video_cannot_be_reimported_from_empty_source(batch):
    job = start(batch, folder(batch, count=1))
    assert batch.client.post(f'/api/jobs/{job["id"]}/retry').status_code == 409


@pytest.mark.parametrize("nested", [False, True])
def test_all_directories_rechecked_by_worker_before_moves(batch, monkeypatch, nested):
    root = folder(batch)
    destination = root / "deep" / "nested" if nested else root
    destination.mkdir(parents=True, exist_ok=True)
    application = batch.application
    original = application.state.jobs.submit

    def submit(*args, **kwargs):
        (destination / "added-after-preview.txt").write_bytes(b"non-video")
        return original(*args, **kwargs)

    monkeypatch.setattr(application.state.jobs, "submit", submit)
    job = start(batch, root)
    assert job["status"] == "failed"
    assert not batch.store.list_videos()
    assert not batch.store.list_folders()
    assert len(list(root.glob("*.mp4"))) == 2


def test_import_source_migration_only_backfills_unambiguous_folders(tmp_path):
    store = VideoStore(tmp_path / "legacy.db")
    single = store.create_folder("single")
    mixed = store.create_folder("mixed")
    shared = store.create_folder("shared")
    unknown = store.create_folder("unknown")
    specifications = [
        (single, tmp_path / "one"), (mixed, tmp_path / "two"), (mixed, tmp_path / "three"),
        (shared, tmp_path / "two"), (unknown, tmp_path / "four"), (unknown, None),
    ]
    for index, (folder_id, source) in enumerate(specifications):
        path = tmp_path / f"{index}.mp4"
        video_id = store.create_video(str(index), path.name, str(path), "audio.wav", 1000)
        store.set_video_folder(video_id, folder_id)
        with store.connect() as connection:
            connection.execute("UPDATE videos SET source_folder = ? WHERE id = ?", (str(source) if source else "", video_id))
    with store.connect() as connection:
        connection.execute("DROP INDEX folders_by_import_source")
        connection.execute("ALTER TABLE video_folders DROP COLUMN import_source")
    migrated = VideoStore(store.path)
    assert migrated.import_folder(tmp_path / "one") == single
    assert migrated.get_folder(mixed)["import_source"] is None
    assert migrated.get_folder(shared)["import_source"] is None
    assert migrated.get_folder(unknown)["import_source"] is None
    assert len(migrated.list_videos()) == len(specifications)


def test_deleted_record_and_missing_file_do_not_block_remaining(batch):
    batch.outcomes.append(ConnectionError("offline"))
    job = start(batch, folder(batch, count=3))
    videos = batch.store.list_videos()
    with batch.store.connect() as connection:
        connection.execute("DELETE FROM videos WHERE id = ?", (videos[0]["id"],))
    Path(videos[1]["video_path"]).unlink()
    status = batch.client.get(f'/api/jobs/{job["id"]}').json()
    assert status["can_retry"] is True and status["batch_summary"]["retryable"] == 1
    response = batch.client.post(f'/api/jobs/{job["id"]}/retry')
    result = wait(batch, response.json()["id"])
    assert result["batch_summary"]["failed"] == 2
    assert result["batch_summary"]["completed"] == 1
    assert result["can_retry"] is False
    assert {entry["error"] for entry in result["batch_entries"] if entry["status"] == "failed"} == {
        "视频记录已删除", "视频文件已被移动或删除",
    }
    assert len(batch.asr) == 3


@pytest.mark.parametrize("available_as", ["source", "registered_copy", "registered_copy_with_directory_at_source"])
def test_retry_recovers_failed_import_from_source_or_registered_copy(batch, available_as):
    source = next(folder(batch, count=1).iterdir())
    state = make_batch(preview_directories([str(source.parent)]), {})
    entry = state["entries"][0]
    entry.update(status="failed", error="synthetic import failure")
    if available_as != "source":
        from classcue.video_import.managed_library import hash_video_source

        entry["content_hash"], _ = hash_video_source(batch.store, source)
        batch.client.post("/api/videos/register", json={"path": str(source)}).raise_for_status()
        assert not source.exists()
        if available_as == "registered_copy_with_directory_at_source":
            source.mkdir()
    batch.store.create_job("failed-import", "batch_video_process")
    batch.store.update_job("failed-import", status="failed", request_json=json.dumps(state))

    result = batch.client.get("/api/jobs/failed-import").json()
    assert result["can_retry"] is True and result["batch_summary"]["retryable"] == 1
    response = batch.client.post("/api/jobs/failed-import/retry")
    assert response.status_code == 202, response.text
    assert wait(batch, response.json()["id"])["batch_summary"]["completed"] == 1
    assert len(batch.store.list_videos()) == len(batch.ai) == len(batch.asr) == 1
    if available_as == "registered_copy_with_directory_at_source":
        assert source.is_dir()


def test_missing_import_source_without_registered_copy_is_not_retryable(batch):
    source = next(folder(batch, count=1).iterdir())
    state = make_batch(preview_directories([str(source.parent)]), {})
    source.unlink()
    batch.store.create_job("missing-source", "batch_video_process")
    batch.store.update_job("missing-source", status="interrupted", request_json=json.dumps(state))

    result = batch.client.get("/api/jobs/missing-source").json()
    assert result["can_retry"] is False and result["batch_summary"]["retryable"] == 0
    assert result["batch_summary"]["pending_asr"] == 1
    assert batch.client.post("/api/jobs/missing-source/retry").status_code == 409
    assert batch.store.latest_batch_job()["id"] == "missing-source"


def test_cancellation_preserves_queue_and_can_retry(batch):
    batch.outcomes.append(ProcessingCancelled("stop"))
    job = start(batch, folder(batch))
    assert job["status"] == "interrupted"
    assert len(job["batch_entries"]) == 2
    response = batch.client.post(f'/api/jobs/{job["id"]}/retry')
    result = wait(batch, response.json()["id"])
    assert result["batch_summary"]["completed"] == 2
    assert len(batch.asr) == 2


def test_legacy_batch_retries_current_paths(batch):
    root = folder(batch, count=1)
    path = next(root.iterdir())
    video_id = batch.store.create_video("legacy", path.name, str(path), "audio.wav", 1000)
    batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "saved")])
    batch.store.create_job("legacy", "batch_video_process")
    batch.store.update_job("legacy", status="failed", request_json=json.dumps({
        "kind": "batch", "items": [[video_id, "old-missing-path.mp4"]], "options": {},
    }))
    response = batch.client.post("/api/jobs/legacy/retry")
    assert response.status_code == 202
    assert wait(batch, response.json()["id"])["batch_summary"]["completed"] == 1
    assert batch.asr == []


def test_legacy_completed_batch_exposes_failed_items_and_preserves_success(batch):
    root = folder(batch)
    ids = []
    for index, path in enumerate(sorted(root.iterdir())):
        video_id = batch.store.create_video(f"legacy-{index}", path.name, str(path), "audio.wav", 1000)
        batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "saved")])
        ids.append(video_id)
    batch.store.set_analysis_run(ids[0], "medium_recall", "completed", 0)
    batch.store.set_status(ids[0], "review_ready")
    batch.store.set_status(ids[1], "failed")
    batch.store.create_job("legacy-ended", "batch_video_process")
    batch.store.update_job("legacy-ended", status="completed", request_json=json.dumps({
        "kind": "batch", "items": [[video_id, "missing.mp4"] for video_id in ids],
        "options": {"analysis_mode": "medium_recall"},
    }))
    latest = batch.client.get("/api/batch/latest").json()
    assert latest["batch_summary"]["completed"] == 1
    assert latest["batch_summary"]["awaiting_ai"] == 1
    assert latest["can_retry"] is True
    response = batch.client.post("/api/jobs/legacy-ended/retry")
    assert wait(batch, response.json()["id"])["batch_summary"]["completed"] == 2
    assert batch.ai == [ids[1]]
    assert batch.asr == []


def test_api_failure_classification_is_structural():
    for status in (400, 401, 403, 404, 429, 500, 503):
        rejected = RuntimeError("not classified by text")
        rejected.status_code = status
        assert api_failure(rejected) is rejected
        typed = ApiUnavailable(f"HTTP {status}", status_code=status)
        assert api_failure(typed) is typed
        wrapped = RuntimeError("sanitized")
        wrapped.__cause__ = rejected
        assert api_failure(wrapped) is rejected
    assert api_failure(ValueError("API timeout 401")) is None
