"""Shared analysis preferences and historical course task recovery."""

import json

import pytest

import classcue.course_mcp.tools as tools
from classcue.video_store import VideoStore
from tests.test_course_batch import groups_for, invoke
from tests.test_web_batch import batch, register_library_videos, wait


def save_selection(batch, modes, revision=0):
    return batch.client.put("/api/settings/recall-selection", json={
        "library_id": batch.application.state.jobs.provider.library_id(),
        "analysis_modes": modes, "expected_revision": revision,
    })


def test_preferences_persist_per_library_and_reject_stale_writes(batch):
    initial = batch.client.get("/api/settings/recall-selection").json()
    assert initial["analysis_modes"] == ["medium_recall"] and initial["revision"] == 0
    assert not initial["initialized"]
    saved = save_selection(batch, ["high_recall", "question_extraction"])
    assert saved.status_code == 200
    assert VideoStore(batch.store.path).get_recall_selection()["analysis_modes"] == [
        "high_recall", "question_extraction"]
    assert save_selection(batch, ["low_recall"]).status_code == 409
    other = VideoStore(batch.root / "other" / "project.db")
    assert not other.get_recall_selection()["initialized"]
    payload = {**saved.json(), "library_id": "different", "expected_revision": 1}
    payload.pop("initialized")
    payload.pop("revision")
    assert batch.client.put("/api/settings/recall-selection", json=payload).status_code == 409
    assert save_selection(batch, ["unknown"], 1).status_code == 422
    assert save_selection(batch, ["strict_exam_intent"], 1).status_code == 422
    assert save_selection(batch, ["custom_" + "a" * 32], 1).status_code == 409


def test_batch_inherits_saved_modes_and_explicit_override_does_not_save(batch):
    ids = register_library_videos(batch, count=1)
    assert save_selection(batch, ["high_recall", "question_extraction"]).status_code == 200
    preview = invoke(batch, "preview_batch", groups=groups_for(ids))
    assert preview["analysis_modes_source"] == "app_saved"
    assert preview["options"]["analysis_modes"] == ["high_recall", "question_extraction"]
    assert preview["recall_selection_revision"] == 1
    start = invoke(batch, "start_batch_processing", groups=groups_for(ids), expected_recall_revision=1,
                   request_id="saved-mode-sequence-001")
    assert wait(batch, start["job_id"])["status"] == "completed"
    assert batch.modes == ["high_recall", "question_extraction"]
    override = invoke(batch, "preview_batch", groups=groups_for(ids), options={"analysis_modes": ["low_recall"]})
    assert override["analysis_modes_source"] == "explicit"
    assert batch.store.get_recall_selection()["analysis_modes"] == ["high_recall", "question_extraction"]
    save_selection(batch, ["low_recall"], 1)
    replay = invoke(batch, "start_batch_processing", groups=groups_for(ids), expected_recall_revision=1,
                    request_id="saved-mode-sequence-001")
    assert replay["reused"] and replay["job_id"] == start["job_id"]
    with pytest.raises(ValueError, match="已变化"):
        tools.CourseTools(batch.application.state.jobs.provider, batch.application.state.jobs,
                          origin="http://localhost", ensure_changes=lambda: None,
                          batch=batch.application.state.course_batch_tools).call(
                              "start_batch_processing", {"groups": groups_for(ids), "expected_recall_revision": 1,
                                                        "request_id": "stale-preview-001"})


def test_empty_saved_selection_never_falls_back_to_medium(batch):
    ids = register_library_videos(batch, count=1)
    assert save_selection(batch, []).status_code == 200
    response = batch.client.get("/api/settings/recall-selection").json()
    assert response["analysis_modes"] == []
    from classcue.course_mcp.connection import connection_token
    failed = batch.client.post("/api/course-tools/preview_batch", headers={
        "Authorization": f"Bearer {connection_token()}"}, json={
        "library_id": response["library_id"], "arguments": {"groups": groups_for(ids)}})
    assert failed.status_code == 409
    assert invoke(batch, "preview_batch", groups=groups_for(ids),
                  options={"analysis_modes": ["low_recall"]})["valid"]
    assert batch.store.latest_batch_job() is None


def test_saved_custom_scheme_is_validated_again_when_archived(batch):
    ids = register_library_videos(batch, count=1)
    scheme = batch.store.save_recall_scheme({
        "name": "synthetic scheme", "base_mode": "medium_recall", "rules": [], "notes": "",
    })
    assert save_selection(batch, [scheme["id"]]).status_code == 200
    assert invoke(batch, "preview_batch", groups=groups_for(ids))["options"]["analysis_modes"] == [scheme["id"]]
    batch.store.archive_recall_scheme(scheme["id"])
    service = tools.CourseTools(batch.application.state.jobs.provider, batch.application.state.jobs,
                                origin="http://localhost", ensure_changes=lambda: None,
                                batch=batch.application.state.course_batch_tools)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        service.call("preview_batch", {"groups": groups_for(ids)})
    assert error.value.status_code == 400 and "停用" in error.value.detail


def test_sequence_restart_preserves_completed_step_and_resets_running(batch):
    b = batch
    ids = register_library_videos(b, count=1)
    b.store.create_job("old_sequence", "course_sequence")
    b.store.update_job("old_sequence", status="running", request_json=json.dumps({
        "entries": [{"video_id": ids[0], "status": "running", "steps": [
            {"name": "transcribe", "status": "completed"}, {"name": "extract_slides", "status": "running"}]}]}))
    b.store.mark_jobs_interrupted()
    old = json.loads(b.store.get_job("old_sequence")["request_json"])
    assert old["entries"][0]["steps"] == [
        {"name": "transcribe", "status": "completed"}, {"name": "extract_slides", "status": "pending"}]


    result = invoke(b, "get_job", job_id="old_sequence")
    assert result["status"] == "interrupted" and result["entries"][0]["steps"] == old["entries"][0]["steps"]
    assert "old_sequence" in {item["job_id"] for item in invoke(b, "list_jobs")["items"]}
