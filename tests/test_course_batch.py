"""MCP batch operations execute the existing batch engine with synthetic ASR/AI."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
from threading import Barrier, Event
from threading import Thread

import pytest

from classcue.video_transcription import media as transcription_media
from classcue.ai_connection.failure import ApiUnavailable
from classcue.course_mcp.connection import connection_token
from classcue.course_mcp.tools import CourseTools
from classcue.core import TranscriptSegment
from classcue.video_processing.control import ProcessingCancelled, ResourcePaused
from tests.test_web_batch import batch, folder, register_library_videos, wait


def groups_for(ids, *operations):
    return [{"video_ids": ids, "operations": list(operations or ("transcribe", "analyze"))}]


def invoke(batch, name, **arguments):
    response = batch.client.post(
        f"/api/course-tools/{name}",
        headers={"Authorization": f"Bearer {connection_token()}"},
        json={"library_id": batch.application.state.jobs.provider.library_id(), "arguments": arguments},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_legacy_retranscription_confirmation_is_shared_scoped_and_idempotent(batch):
    path, = folder(batch, count=1).glob("*.mp4")
    video_id = batch.store.create_video("digest", path.name, str(path), str(path.with_suffix(".wav")), 1000)
    batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "旧字幕")])
    state = {"kind": "batch", "version": 2, "options": {"force_retranscribe": True}, "folders": [],
             "entries": [{"video_id": video_id, "status": "pending_asr"}]}
    for job_id in ("old-1", "old-2"):
        batch.store.create_job(job_id, "batch_video_process")
        batch.store.update_job(job_id, status="interrupted", request_json=json.dumps(state))

    warning = invoke(batch, "get_job", job_id="old-1")["retranscription_warning"]
    assert warning == batch.client.get("/api/jobs/old-1").json()["retranscription_warning"]
    assert batch.client.post("/api/jobs/old-1/retry").status_code == 409
    assert batch.client.post("/api/jobs/old-2/retry", json={
        "retranscription_confirmation": warning["confirmation"],
    }).status_code == 409
    batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "后续修订")])
    rejected = batch.client.post("/api/course-tools/retry_batch",
        headers={"Authorization": f"Bearer {connection_token()}"},
        json={"library_id": batch.application.state.jobs.provider.library_id(), "arguments": {
            "job_id": "old-1", "request_id": "force-retry-request", "retranscription_confirmation": warning["confirmation"],
        }},
    )
    assert rejected.status_code == 409
    assert batch.asr == []

    current = invoke(batch, "get_job", job_id="old-1")["retranscription_warning"]
    assert current["confirmation"] != warning["confirmation"]
    args = {"job_id": "old-1", "request_id": "force-retry-request", "retranscription_confirmation": current["confirmation"]}
    started = invoke(batch, "retry_batch", **args)
    assert wait(batch, started["job_id"])["batch_summary"]["completed"] == 1
    replayed = invoke(batch, "retry_batch", **args)
    assert replayed["reused"] and replayed["job_id"] == started["job_id"]
    assert batch.asr == [path.name]
    assert batch.client.post("/api/jobs/old-1/retry").status_code == 409


def test_preview_is_read_only_recursive_and_discloses_existing_effects(batch):
    ids = register_library_videos(batch, count=3)
    parent = batch.store.create_folder("course")
    child = batch.store.create_folder("chapter", parent)
    batch.store.set_video_folder(ids[0], parent)
    batch.store.set_video_folder(ids[1], child)
    preview = invoke(batch, "preview_batch", groups=[{"course_id": f"folder:{parent}", "operations": ["transcribe", "analyze"]}])
    assert preview["valid"] and {item["video_id"] for item in preview["videos"]} == set(ids[:2])
    assert preview["effects"]["calls_ai_service"] and preview["effects"]["may_prepare_asr"]
    assert preview["options"]["analysis_modes"] == ["medium_recall"]
    assert preview["options"]["asr_model_id"] == "whisper-turbo"
    assert batch.store.latest_batch_job() is None
    assert batch.asr == batch.ai == []
    root_preview = invoke(batch, "preview_batch", groups=[{"course_id": "root", "operations": ["transcribe", "analyze"]}])
    assert [item["video_id"] for item in root_preview["videos"]] == [ids[2]]
    source = folder(batch, "to-import", 1)
    imported = invoke(batch, "preview_batch", groups=[{"input_directory": str(source)}], import_only=True)
    assert imported["import_count"] == 1 and imported["effects"]["moves_imported_sources"]
    assert not imported["effects"]["calls_ai_service"]
    assert (source / "lesson-0.mp4").is_file()


def test_mcp_full_batch_waits_for_preparation_confirmation(batch, monkeypatch):
    from contextlib import nullcontext
    from classcue.video_transcription import models as asr_models, transcriber
    from classcue.core import TranscriptSegment

    ids = register_library_videos(batch, count=1)

    def missing_weights(_model_id):
        raise transcriber.ASRPreparationRequired("模型权重未下载")

    monkeypatch.setattr(transcriber, "require_prepared_asr_model", missing_weights)
    request = {"groups": groups_for(ids), "request_id": "confirm-asr-batch"}
    response = batch.client.post(
        "/api/course-tools/start_batch_processing",
        headers={"Authorization": f"Bearer {connection_token()}"},
        json={"library_id": batch.application.state.jobs.provider.library_id(), "arguments": request},
    )
    assert response.status_code == 409
    assert "whisper-turbo:default" in response.json()["detail"]
    assert batch.store.latest_batch_job() is None

    permissions = []
    def prepare(*_args):
        permissions.append(asr_models.asr_preparation_allowed())

    def transcribe(path, _wav, *, asr_model_id, progress, should_stop, qwen_options=None):
        return transcriber.transcribe_audio(
            path, model_id=asr_model_id, progress=progress, should_stop=should_stop, qwen_options=qwen_options,
        )

    monkeypatch.setattr(transcription_media, "transcribe_video_audio", transcribe)
    monkeypatch.setattr(transcriber, "model_operation", lambda _: nullcontext())
    monkeypatch.setattr(transcriber, "prepare_asr_model", prepare)
    monkeypatch.setattr(transcriber, "_transcribe_whisper",
                        lambda *_: ([TranscriptSegment(1, 0, 1000, "合成字幕")], 1000))
    started = invoke(batch, "start_batch_processing", **request, asr_preparation_confirmation="whisper-turbo:default")
    job = wait(batch, started["job_id"])
    assert job["status"] == "completed" and job["batch_summary"]["completed"] == 1, job
    assert permissions == [True]


def test_mcp_full_batch_runs_existing_engine_and_replays_after_reopen(batch):
    ids = register_library_videos(batch, count=2)
    args = {"groups": groups_for(ids), "options": {"analysis_modes": ["medium_recall", "question_extraction"]},
            "request_id": "run-batch-0001"}
    started = invoke(batch, "start_batch_processing", **args)
    assert started["job_type"] == "batch_video_process"
    assert wait(batch, started["job_id"])["status"] == "completed"
    result = invoke(batch, "get_job", job_id=started["job_id"])
    assert result["summary"]["completed"] == 2
    assert result["next_action"] is None and not result["can_retry"]
    assert batch.modes == ["medium_recall", "question_extraction"] * 2
    assert len(batch.asr) == 2
    # New service instance, same persistent database; no in-memory deduplication.
    jobs = batch.application.state.jobs
    reopened = CourseTools(jobs.provider, jobs, ensure_changes=lambda: None,
                           origin="http://testserver", batch=batch.application.state.course_batch_tools)
    replay = reopened.call("start_batch_processing", args)
    assert replay["reused"] and replay["job_id"] == started["job_id"]
    assert len(batch.asr) == 2 and len(batch.ai) == 4
    changed = {**args, "options": {"analysis_modes": ["high_recall"]}}
    with pytest.raises(ValueError, match="request_id"):
        reopened.call("start_batch_processing", changed)
    with pytest.raises(ValueError, match="request_id"):
        reopened.call("retry_batch", {"job_id": started["job_id"], "request_id": args["request_id"]})


def test_grouped_batch_checks_analysis_dependency_after_merging_operations(batch, monkeypatch):
    from classcue.slides import extraction

    asr_id, ppt_id, ai_id = register_library_videos(batch, count=3)
    slide_calls = []

    def extract(_store, video_id, _root, **_kwargs):
        slide_calls.append(video_id)
        return {"status": "completed", "count": 2}

    monkeypatch.setattr(extraction, "extract_and_store_slides", extract)
    groups = [
        *groups_for([asr_id], "transcribe"),
        *groups_for([ppt_id, ppt_id], "extract_slides"),
        *groups_for([ai_id], "analyze"),
    ]
    blocked = invoke(batch, "preview_batch", groups=groups)
    assert not blocked["valid"] and blocked["missing_subtitles"][0]["video_id"] == ai_id
    jobs = batch.application.state.jobs
    service = CourseTools(jobs.provider, jobs, ensure_changes=lambda: None,
                          origin="http://testserver", batch=batch.application.state.course_batch_tools)
    with pytest.raises(ValueError, match="缺字幕"):
        service.call("start_batch_processing", {"groups": groups, "request_id": "mixed-mcp-batch"})
    assert batch.store.latest_batch_job() is None and batch.asr == batch.ai == slide_calls == []

    batch.store.mark_transcribed(ai_id, [TranscriptSegment(1, 0, 1000, "已有字幕")])
    groups.extend(groups_for([ppt_id], "extract_slides"))
    planned = invoke(batch, "preview_batch", groups=groups)
    assert planned["valid"] and planned["work_counts"] == {"transcribe": 1, "extract_slides": 1, "analyze": 1}
    started = invoke(batch, "start_batch_processing", groups=groups, request_id="mixed-mcp-batch")
    assert wait(batch, started["job_id"])["status"] == "completed"
    state = invoke(batch, "get_job", job_id=started["job_id"])
    assert {row["video_id"]: row["operations"] for row in state["entries"]} == {
        asr_id: ["transcribe"], ppt_id: ["extract_slides"], ai_id: ["analyze"],
    }
    assert all(set(step) <= {"name", "status", "count", "error"}
               for entry in state["entries"] for step in entry["steps"])
    assert batch.asr == ["lesson-0.mp4"] and slide_calls == [ppt_id] and batch.ai == [ai_id]
    replayed = invoke(batch, "start_batch_processing", groups=list(reversed(groups)), request_id="mixed-mcp-batch")
    assert replayed["reused"] and replayed["job_id"] == started["job_id"]


def test_missing_ppt_filter_excludes_valid_cached_items_and_can_submit_no_work(batch, monkeypatch):
    from classcue.slides import extraction

    cached, missing = register_library_videos(batch, count=2)
    course = batch.store.create_folder("合成课程")
    for video_id in (cached, missing):
        batch.store.set_video_folder(video_id, course)
    extracted = []
    monkeypatch.setattr(extraction, "has_cached_slides", lambda _store, video_id, *_args: video_id == cached)

    def extract(_store, video_id, _root, **_kwargs):
        extracted.append(video_id)
        return {"status": "completed", "count": 2}

    monkeypatch.setattr(extraction, "extract_and_store_slides", extract)
    groups = [{"course_id": f"folder:{course}", "operations": ["extract_slides"], "only_missing": "slides"}]
    preview = invoke(batch, "preview_batch", groups=groups)
    assert preview["groups"][0]["match_count"] == 2
    assert preview["groups"][0]["selected_count"] == preview["total"] == preview["work_counts"]["extract_slides"] == 1
    assert preview["existing_counts"]["extract_slides"] == 1 and not preview["effects"]["calls_ai_service"]
    started = invoke(batch, "start_batch_processing", groups=groups, request_id="missing-slides-001")
    assert wait(batch, started["job_id"])["status"] == "completed"
    assert [entry["video_id"] for entry in invoke(batch, "get_job", job_id=started["job_id"])["entries"]] == [missing]
    assert extracted == [missing]

    all_cached = [{"video_ids": [cached], "operations": ["extract_slides"], "only_missing": "slides"}]
    empty = invoke(batch, "preview_batch", groups=all_cached)
    assert empty["valid"] and empty["groups"][0]["match_count"] == 1 and empty["total"] == 0
    finished = invoke(batch, "start_batch_processing", groups=all_cached, request_id="missing-slides-002")
    assert wait(batch, finished["job_id"])["status"] == "completed"
    assert invoke(batch, "get_job", job_id=finished["job_id"])["entries"] == []
    assert extracted == [missing] and batch.asr == batch.ai == []


def test_directory_filter_uses_registered_identity_and_skips_import_of_cached_copy(batch, monkeypatch):
    from classcue.slides import extraction

    cached, = register_library_videos(batch, count=1)
    monkeypatch.setattr(extraction, "has_cached_slides", lambda _store, video_id, *_args: video_id == cached)
    directory = batch.root / "incoming"
    directory.mkdir()
    duplicate = directory / "duplicate.mp4"
    duplicate.write_bytes(Path(batch.store.get_video(cached)["video_path"]).read_bytes())
    groups = [{"input_directory": str(directory), "operations": ["extract_slides"], "only_missing": "slides"}]
    preview = invoke(batch, "preview_batch", groups=groups)
    assert preview["valid"] and preview["groups"][0]["match_count"] == 1 and preview["total"] == 0
    assert preview["import_count"] == 0 and not preview["effects"]["imports_sources"]
    job = invoke(batch, "start_batch_processing", groups=groups, request_id="cached-local-source")
    assert wait(batch, job["job_id"])["status"] == "completed"
    assert duplicate.is_file() and not batch.store.list_folders()


@pytest.mark.parametrize("source_change", [None, "changed", "removed"])
def test_local_duplicate_operations_require_verified_source_at_execution(batch, source_change):
    asr_id, = register_library_videos(batch, count=1)
    library_video = Path(batch.store.get_video(asr_id)["video_path"])
    incoming = batch.root / "incoming"
    incoming.mkdir()
    source = incoming / "copied-lesson.mp4"
    source.write_bytes(library_video.read_bytes())
    groups = [*groups_for([asr_id], "analyze"),
              {"input_directory": str(incoming), "operations": ["transcribe"]}]
    preview = invoke(batch, "preview_batch", groups=groups)
    assert preview["valid"] and preview["total"] == 1

    jobs = batch.application.state.jobs
    release = Event()
    jobs.executor.submit(release.wait, 10)
    try:
        started = invoke(batch, "start_batch_processing", groups=groups, request_id="verify-before-union")
        if source_change == "changed":
            source.write_bytes(b"different synthetic source")
        elif source_change == "removed":
            source.unlink()
    finally:
        release.set()

    result = wait(batch, started["job_id"])
    state = invoke(batch, "get_job", job_id=started["job_id"])
    if source_change is None:
        assert result["status"] == "completed" and batch.asr == [library_video.name] and batch.ai == [asr_id]
    else:
        assert not batch.asr and not batch.ai and not batch.store.has_transcript(asr_id)
        registered = next(entry for entry in state["entries"] if entry["video_id"] == asr_id)
        assert registered["operations"] == ["analyze"]


def test_slow_preview_keeps_job_cancellation_available(batch, monkeypatch):
    from classcue.video_import import managed_library

    video_id, = register_library_videos(batch, count=1)
    source = folder(batch, "slow-preview", 1)
    entered, release = Event(), Event()
    original_hash = managed_library.hash_video_source

    def paused_hash(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return original_hash(*args, **kwargs)

    monkeypatch.setattr(managed_library, "hash_video_source", paused_hash)
    jobs = batch.application.state.jobs
    unblock_worker = Event()
    jobs.executor.submit(unblock_worker.wait, 10)
    try:
        started = invoke(batch, "start_batch_processing", groups=groups_for([video_id], "transcribe"),
                         request_id="preview-cancel-test")
        with ThreadPoolExecutor(2) as requests:
            pending = requests.submit(invoke, batch, "preview_batch", groups=[{
                "input_directory": str(source), "operations": ["transcribe"],
            }])
            try:
                assert entered.wait(5)
                cancellation = requests.submit(invoke, batch, "cancel_job", job_id=started["job_id"])
                assert cancellation.result(timeout=5)["job_id"] == started["job_id"]
            finally:
                release.set()
            assert pending.result(timeout=5)["valid"]
    finally:
        unblock_worker.set()
    assert wait(batch, started["job_id"])["status"] == "interrupted"
    assert batch.asr == []


def test_concurrent_starts_share_idempotent_submission(batch, monkeypatch):
    video_id, = register_library_videos(batch, count=1)
    barrier = Barrier(2, timeout=5)
    original_plan = CourseTools._batch_plan

    def overlapping_plan(self, *args):
        plan = original_plan(self, *args)
        barrier.wait()
        return plan

    monkeypatch.setattr(CourseTools, "_batch_plan", overlapping_plan)
    arguments = {"groups": groups_for([video_id], "transcribe"), "request_id": "concurrent-start-001"}
    with ThreadPoolExecutor(2) as requests:
        first = requests.submit(invoke, batch, "start_batch_processing", **arguments)
        second = requests.submit(invoke, batch, "start_batch_processing", **arguments)
        responses = [first.result(timeout=10), second.result(timeout=10)]
    assert responses[0]["job_id"] == responses[1]["job_id"]
    assert {response["reused"] for response in responses} == {False, True}
    assert wait(batch, responses[0]["job_id"])["status"] == "completed" and batch.asr == ["lesson-0.mp4"]


def test_grouped_start_requires_current_overwrite_confirmation(batch):
    video_id, = register_library_videos(batch, count=1)
    batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 900, "旧字幕")])
    preview_args = {"groups": groups_for([video_id], "transcribe"), "options": {"force_retranscribe": True}}
    request = {**preview_args, "request_id": "confirm-overwrite-001"}
    old = invoke(batch, "preview_batch", **preview_args)["retranscription_warning"]["confirmation"]
    batch.store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 900, "后来修改")])
    jobs = batch.application.state.jobs
    rejected = batch.client.post("/api/course-tools/start_batch_processing",
        headers={"Authorization": f"Bearer {connection_token()}"},
        json={"library_id": jobs.provider.library_id(),
              "arguments": {**request, "retranscription_confirmation": old}},
    )
    assert rejected.status_code == 409 and batch.store.latest_batch_job() is None
    preview = invoke(batch, "preview_batch", **preview_args)
    current = preview["retranscription_warning"]["confirmation"]
    assert current != old and preview["effects"]["replaces_existing_transcripts"]
    started = invoke(batch, "start_batch_processing", **request, retranscription_confirmation=current)
    assert wait(batch, started["job_id"])["status"] == "completed"
    assert batch.asr == ["lesson-0.mp4"] and batch.ai == []
    replay = invoke(batch, "start_batch_processing", **request)
    assert replay["reused"] and replay["job_id"] == started["job_id"]


def test_retry_reuses_transcripts_and_completed_modes_and_is_idempotent(batch):
    ids = register_library_videos(batch, count=2)
    batch.outcomes.extend([None, ApiUnavailable("synthetic unavailable")])
    first = invoke(batch, "start_batch_processing", groups=groups_for(ids),
                   options={"analysis_modes": ["medium_recall", "low_recall"]},
                   request_id="first-batch-0001")
    assert wait(batch, first["job_id"])["status"] == "awaiting_api"
    retry = invoke(batch, "retry_batch", job_id=first["job_id"], request_id="retry-batch-0001")
    assert wait(batch, retry["job_id"])["status"] == "completed"
    assert len(batch.asr) == 2
    assert list(zip(batch.ai, batch.modes)).count((ids[0], "medium_recall")) == 1
    repeated = invoke(batch, "retry_batch", job_id=first["job_id"], request_id="retry-batch-0001")
    assert repeated["reused"] and repeated["job_id"] == retry["job_id"]
    state = json.loads(batch.store.get_job(retry["job_id"])["request_json"])
    assert state["mcp_request"]["request_id"] == "retry-batch-0001"


def test_mcp_can_query_and_retry_existing_ui_batch(batch):
    ids = register_library_videos(batch, count=1)
    batch.outcomes.append(ApiUnavailable("synthetic unavailable"))
    ui = batch.client.post("/api/batch/process", json={"video_ids": ids}).json()
    assert wait(batch, ui["job_id"])["status"] == "awaiting_api"
    assert invoke(batch, "get_job", job_id=ui["job_id"])["next_action"] == "retry_batch"
    retry = invoke(batch, "retry_batch", job_id=ui["job_id"], request_id="retry-ui-batch-001")
    assert wait(batch, retry["job_id"])["status"] == "completed"


def test_completed_partial_batch_advertises_retry_and_only_requeues_unfinished_video(batch):
    ids = register_library_videos(batch, count=2)
    batch.outcomes.extend([None, ValueError("synthetic analysis failure")])
    initial = batch.client.post("/api/batch/process", json={"video_ids": ids}).json()
    job_id = initial["job_id"]
    result = wait(batch, job_id)
    assert result["status"] == "completed" and result["can_retry"] is True
    assert batch.client.get("/api/batch/latest").json()["can_retry"] is True
    assert batch.client.get("/api/jobs/recent").json()[0]["can_retry"] is True
    status = invoke(batch, "get_job", job_id=job_id)
    assert status["can_retry"] is True and status["next_action"] == "retry_batch"
    assert status["summary"]["retryable"] == 1

    retry = invoke(batch, "retry_batch", job_id=job_id, request_id="retry-partial-0001")
    assert wait(batch, retry["job_id"])["batch_summary"]["completed"] == 2
    assert batch.ai == [*ids, ids[1]]
    assert len(batch.asr) == 2


def test_retry_is_rechecked_after_another_batch_finishes_analysis(batch):
    ids = register_library_videos(batch, count=1)
    batch.outcomes.append(ValueError("synthetic analysis failure"))
    first = batch.client.post("/api/batch/process", json={"video_ids": ids}).json()
    job_id = first["job_id"]
    assert wait(batch, job_id)["can_retry"] is True
    # The original job is in history and its row still says failed.
    batch.store.update_job(job_id, status="failed", error_message="original failure")
    second = batch.client.post("/api/batch/process", json={"video_ids": ids}).json()
    assert wait(batch, second["job_id"])["batch_summary"]["completed"] == 1

    retry = batch.client.post(f"/api/jobs/{job_id}/retry")
    assert retry.status_code == 409 and retry.json()["detail"] == "没有需要重试的视频"
    status = invoke(batch, "get_job", job_id=job_id)
    assert status["can_retry"] is False and status["next_action"] is None
    assert status["status"] == "failed" and status["error_message"] == "original failure"
    assert status["summary"]["retryable"] == 0
    assert batch.store.latest_batch_job()["id"] == second["job_id"]


def test_running_and_import_only_batch_do_not_advertise_retry(batch):
    path = folder(batch, count=1)
    batch.store.create_job("running", "batch_video_process")
    batch.store.update_job("running", status="running", request_json=json.dumps({
        "kind": "batch", "version": 2,
        "entries": [{"source_path": str(next(path.iterdir())), "source_root": str(path),
                     "video_id": None, "status": "pending_import"}],
    }))
    for status, import_only in [("running", False), ("completed", True)]:
        request = json.loads(batch.store.get_job("running")["request_json"])
        request["import_only"] = import_only
        batch.store.update_job("running", status=status, request_json=json.dumps(request))
        desktop = batch.client.get("/api/jobs/running").json()
        mcp = invoke(batch, "get_job", job_id="running")
        assert desktop["batch_summary"]["retryable"] == mcp["summary"]["retryable"] == 1
        assert desktop["can_retry"] is False and mcp["can_retry"] is False
        assert mcp["next_action"] is None
        assert batch.client.post("/api/jobs/running/retry").status_code == 409


def test_resume_resource_paused_batch_uses_existing_resume_and_replays(batch, monkeypatch):
    ids = register_library_videos(batch, count=1)
    original = transcription_media.transcribe_video_audio
    def paused(*_args, **_kwargs):
        raise ResourcePaused("synthetic memory pressure")
    monkeypatch.setattr(transcription_media, "transcribe_video_audio", paused)
    first = invoke(batch, "start_batch_processing", groups=groups_for(ids), request_id="paused-batch-001")
    paused_result = wait(batch, first["job_id"])
    assert paused_result["status"] == "resource_paused" and paused_result["can_retry"] is False
    paused_mcp = invoke(batch, "get_job", job_id=first["job_id"])
    assert paused_mcp["can_retry"] is False and paused_mcp["next_action"] == "resume_batch"
    monkeypatch.setattr(transcription_media, "transcribe_video_audio", original)
    resumed = invoke(batch, "resume_batch", job_id=first["job_id"], request_id="resume-batch-001")
    assert wait(batch, resumed["job_id"])["status"] == "completed"
    assert batch.store.get_job(first["job_id"])["stage"] == "resumed"
    again = invoke(batch, "resume_batch", job_id=first["job_id"], request_id="resume-batch-001")
    assert again["reused"] and again["job_id"] == resumed["job_id"]


def test_cancel_full_batch_preserves_completed_item_and_duplicate_start(batch, monkeypatch):
    ids = register_library_videos(batch, count=2)
    original = transcription_media.transcribe_video_audio
    entered, release = Event(), Event()
    count = 0
    def transcribe(*args, **kwargs):
        nonlocal count
        count += 1
        if count == 2:
            entered.set()
            assert release.wait(10)
            if kwargs["should_stop"]():
                raise ProcessingCancelled("synthetic cancel")
        return original(*args, **kwargs)
    monkeypatch.setattr(transcription_media, "transcribe_video_audio", transcribe)
    arguments = {"groups": groups_for(ids), "request_id": "cancel-batch-001"}
    try:
        first = invoke(batch, "start_batch_processing", **arguments)
        assert entered.wait(5)
        again = invoke(batch, "start_batch_processing", **arguments)
        assert again["reused"] and again["job_id"] == first["job_id"]
        invoke(batch, "cancel_job", job_id=first["job_id"])
    finally:
        release.set()
    assert wait(batch, first["job_id"])["status"] == "interrupted"
    assert batch.store.has_transcript(ids[0]) and not batch.store.has_transcript(ids[1])
    assert batch.ai == []
    assert invoke(batch, "cancel_job", job_id=first["job_id"])["status"] == "interrupted"


def test_import_only_uses_existing_move_and_does_not_call_asr_or_ai(batch):
    source = folder(batch, "import-only", 1)
    args = {"groups": [{"input_directory": str(source)}], "import_only": True, "request_id": "import-batch-001"}
    result = invoke(batch, "start_batch_processing", **args)
    assert wait(batch, result["job_id"])["status"] == "completed"
    assert not (source / "lesson-0.mp4").exists()
    assert len(batch.store.list_videos()) == 1 and batch.asr == batch.ai == []
    assert invoke(batch, "start_batch_processing", **args)["reused"]


@pytest.mark.parametrize("tool,arguments", [
    ("preview_batch", {}),
    ("preview_batch", {"groups": []}),
    ("preview_batch", {"groups": groups_for([True])}),
    ("preview_batch", {"groups": [{"video_ids": [1], "course_id": "root", "operations": ["transcribe"]}]}),
    ("preview_batch", {"groups": groups_for([1]), "options": {"force_retranscribe": "false"}}),
    ("preview_batch", {"groups": [{"input_directory": "relative/path"}], "import_only": True}),
    ("preview_batch", {"groups": groups_for([1]), "import_only": True}),
    ("preview_batch", {"groups": groups_for([1]), "options": {"analysis_modes": []}}),
    ("preview_batch", {"groups": groups_for([1]), "options": {"analysis_modes": ["unknown"]}}),
    ("preview_batch", {"groups": groups_for([1]), "options": {"asr_model_id": ""}}),
    ("preview_batch", {"groups": groups_for([1]), "options": {"api_key": "unexpected"}}),
    ("preview_batch", {"groups": groups_for([1], "transcribe", "transcribe")}),
    ("preview_batch", {"groups": [{**groups_for([1], "transcribe")[0], "only_missing": "slides"}]}),
    ("preview_batch", {"groups": groups_for([1], "extract_slides"), "options": {"force_retranscribe": True}}),
    ("start_batch_processing", {"groups": groups_for([1])}),
    ("retry_batch", {"job_id": "unknown", "request_id": "x"}),
])
def test_invalid_mcp_batch_parameters_fail_before_creating_jobs(batch, tool, arguments):
    response = batch.client.post(
        f"/api/course-tools/{tool}", headers={"Authorization": f"Bearer {connection_token()}"},
        json={"library_id": batch.application.state.jobs.provider.library_id(), "arguments": arguments})
    assert response.status_code == 422, response.text
    assert batch.store.latest_batch_job() is None and batch.asr == batch.ai == []


def test_batch_errors_and_job_type_boundaries(batch):
    ids = register_library_videos(batch, count=1)
    jobs = batch.application.state.jobs
    service = CourseTools(jobs.provider, jobs, ensure_changes=lambda: None,
                          origin="http://testserver", batch=batch.application.state.course_batch_tools)
    batch.store.create_job("other", "asr_prepare")
    for name in ["get_job", "cancel_job"]:
        with pytest.raises(KeyError):
            service.call(name, {"job_id": "other"})
    for name in ["retry_batch", "resume_batch"]:
        with pytest.raises(KeyError):
            service.call(name, {"job_id": "other", "request_id": "boundary-0001"})
    response = batch.client.post("/api/course-tools/preview_batch", headers={
        "Authorization": f"Bearer {connection_token()}"},
        json={"library_id": jobs.provider.library_id(),
              "arguments": {"groups": groups_for(ids), "options": {"analysis_modes": ["custom_" + "f" * 32]}}})
    assert response.status_code == 400


def test_batch_query_paginates_and_handles_legacy_empty_request_rows(batch):
    ids = register_library_videos(batch, count=3)
    batch.store.create_job("legacy_empty", "batch_video_process")
    batch.store.update_job("legacy_empty", status="completed")
    result = invoke(batch, "start_batch_processing", groups=groups_for(ids), request_id="paging-batch-001")
    wait(batch, result["job_id"])
    first = invoke(batch, "get_job", job_id=result["job_id"], limit=2)
    assert len(first["entries"]) == 2 and first["has_more"] and first["next_offset"] == 2
    second = invoke(batch, "get_job", job_id=result["job_id"], limit=2, offset=first["next_offset"])
    assert len(second["entries"]) == 1 and not second["has_more"]
    assert {entry["video_id"] for entry in first["entries"] + second["entries"]} == set(ids)
    state = json.loads(batch.store.get_job(result["job_id"])["request_json"])
    state["entries"][0]["steps"][0].update(status="failed", error="synthetic long failure " * 1000)
    state["api_error"] = "synthetic API failure " * 1000
    batch.store.update_job(result["job_id"], request_json=json.dumps(state))
    bounded = invoke(batch, "get_job", job_id=result["job_id"])
    assert len(bounded["entries"][0]["error"]) == 1000
    assert len(bounded["api_error"]) == 2000


def test_ui_retry_does_not_copy_original_mcp_identity(batch):
    ids = register_library_videos(batch, count=1)
    batch.outcomes.append(ApiUnavailable("synthetic unavailable"))
    first = invoke(batch, "start_batch_processing", groups=groups_for(ids), request_id="ui-retry-start-001")
    wait(batch, first["job_id"])
    ui_retry = batch.client.post(f"/api/jobs/{first['job_id']}/retry")
    assert ui_retry.status_code == 202
    new_id = ui_retry.json()["id"]
    wait(batch, new_id)
    assert "mcp_request" not in json.loads(batch.store.get_job(new_id)["request_json"])
    replay = invoke(batch, "start_batch_processing", groups=groups_for(ids), request_id="ui-retry-start-001")
    assert replay["job_id"] == first["job_id"] and replay["reused"]


def test_real_stdio_mcp_batch_reaches_authenticated_http_and_returns_tool_errors(batch, monkeypatch):
    """Only service discovery is redirected; production MCP, bridge and batch run."""
    import uvicorn
    import api.main as api_main
    import numpy as np
    from classcue.library_search import embedding_runtime as embeddings
    from classcue.slides import extraction
    from classcue.video_transcription import models, setup
    from tests.test_course_retrieval import seed_slides

    monkeypatch.setattr(models, "MODEL_ROOT", batch.root / "setup-models")
    monkeypatch.setattr(models, "SETTINGS_PATH", batch.root / "asr-settings.json")
    monkeypatch.setattr(setup, "_hardware", lambda: {"nvidia": None, "ram_mib": 16 * 1024})
    monkeypatch.setattr(setup, "_location", lambda _path: (1, "synthetic", 32 * setup.GIB))
    monkeypatch.setattr(setup, "_runtime_ready", lambda _target: False)
    monkeypatch.setattr(setup, "prepare_asr_model", lambda _model, _progress: None)
    monkeypatch.setattr(setup, "_verify", lambda _target, _stop: None)

    def synthetic_slides(store, video_id, root, **kwargs):
        seed_slides(store, root, video_id, length_ms=400)
        return {"status": "completed", "count": 2}

    monkeypatch.setattr(extraction, "extract_and_store_slides", synthetic_slides)
    monkeypatch.setattr(api_main, "video_preview_frame", lambda *_a, **_k:
                        api_main.asr_storage.slide_directory(
                            api_main.DIRECTORY_PROJECT_ROOT, batch.application.state.jobs.provider.data_root()) / "synthetic.jpg")
    semantic_state = {"ready": False}
    monkeypatch.setattr(embeddings, "model_status", lambda: {
        "ready": semantic_state["ready"], "device": "cpu", "model_version": "synthetic-v1",
        "model_id": embeddings.MODEL_ID, "dimensions": embeddings.DIMENSIONS, "bytes": 0})
    monkeypatch.setattr(embeddings, "prepare_model", lambda *_: semantic_state.update(ready=True))

    def semantic_encode(texts, **_kwargs):
        result = np.zeros((len(texts), embeddings.DIMENSIONS), dtype="<f4")
        result[:, 0] = 1
        return result
    monkeypatch.setattr(embeddings.encoder, "encode", semantic_encode)

    node = shutil.which("node")
    project = Path(__file__).resolve().parents[1]
    client_script = project / "integrations/agent/test/batch-protocol-client.mjs"
    sdk_manifest = client_script.parent.parent / "node_modules/@modelcontextprotocol/sdk/package.json"
    if not node or not sdk_manifest.is_file():
        message = "MCP batch integration requires Node.js and `npm --prefix integrations/agent ci`"
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail(message, pytrace=False)
        pytest.skip(message)
    ids = register_library_videos(batch, count=1)
    protocol_folder = batch.store.create_folder("synthetic protocol course")
    batch.store.set_video_folder(ids[0], protocol_folder)
    from classcue.playback.bookmarks import StudyBookmarkStore
    StudyBookmarkStore(batch.store).create(ids[0], 200, "自注意力：Q/K/V 计算示例")
    from classcue.core import TranscriptSegment
    bulk_ids = []
    for index in range(2):
        identity = batch.store.create_video(
            f"bulk-{index}", f"bulk-{index}.mp4", str(batch.root / f"bulk-{index}.mp4"),
            "unused.wav", 3600000)
        bulk_ids.append(identity)
        batch.store.mark_transcribed(identity, [
            TranscriptSegment(i + 1, i * 3550, (i + 1) * 3550, f"课堂原文{i}")
            for i in range(1014)])
        for question in range(35):
            batch.store.add_marker(identity, question * 1000, question * 1000 + 500,
                                   f"合成例题{question}", "", "原句", "例题", 0.9, "question_extraction")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
    # TestClient owns startup/teardown; this second HTTP listener shares that app.
    server = uvicorn.Server(uvicorn.Config(batch.application, lifespan="off", log_level="error"))
    thread = Thread(target=lambda: server.run(sockets=[listener]), daemon=True)
    thread.start()
    fake_install = batch.root / "mcp-test-install"
    (fake_install / "scripts").mkdir(parents=True)
    fixture_file = fake_install / "connection-fixture.json"
    fixture_file.write_text(json.dumps({
        "origin": origin, "library_id": batch.application.state.jobs.provider.library_id(),
        "token": connection_token(),
    }), encoding="utf-8")
    (fake_install / "scripts/classcue_mcp_tools.py").write_text(
        "import json, sys\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(project)!r})\n"
        "import classcue.course_mcp.connection as connection\n"
        "fixture = json.loads((Path(__file__).resolve().parents[1] / 'connection-fixture.json').read_text(encoding='utf-8'))\n"
        "connection.ensure_service = lambda: (fixture['origin'], fixture['library_id'])\n"
        "connection.connection_token = lambda: fixture['token']\n"
        "from scripts.classcue_mcp_tools import main\nmain()\n", encoding="utf-8")
    entry = fake_install / "integrations/agent/server.bundle.mjs"
    entry.parent.mkdir(parents=True)
    shutil.copyfile(project / "integrations/agent/server.bundle.mjs", entry)
    try:
        result = subprocess.run(
            [node, str(client_script), str(entry), sys.executable, str(ids[0]), *map(str, bulk_ids)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        evidence = json.loads(result.stdout)
        assert evidence == {
            "version": "0.14.0", "preview": True, "completed": True,
            "reused": True, "validationError": True, "requestConflict": True,
            "sequenceCompleted": True, "sequenceReused": True,
            "retrieval": True, "nativeImages": True, "analysis": True,
            "phoneticRetrieval": True,
            "jobDiscovery": True, "processingStatus": True, "bookmarks": True,
            "semanticSetup": True, "semanticReused": True, "semanticRetrieval": True,
            "bulkTranscript": True, "bulkAnalysis": True,
            "localSetup": True,
        }
        assert len(batch.asr) == len(batch.ai) == 1
    finally:
        server.should_exit = True
        thread.join(10)
        listener.close()
        assert not thread.is_alive()
