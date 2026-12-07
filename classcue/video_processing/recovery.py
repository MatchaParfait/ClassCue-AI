"""Prepare video jobs to resume or retry from their recorded progress.
根据视频任务已记录的进度准备续跑或重试。
"""

from copy import deepcopy
import hashlib
import json
from pathlib import Path

from classcue.video_processing import selected_batch
from classcue.video_processing.batch import (
    DONE, batch_entry_needs_transcription, batch_has_pending_slides, batch_pending_entries,
    batch_transcript_input,
)
from classcue.video_store import VideoStore


def release_paused_video(store: VideoStore, job_type: str | None, video_id: int | None, request: dict) -> None:
    """Release the video held by a paused transcription or batch job."""
    if job_type == "video_transcribe" and video_id is not None:
        store.release_resource_paused_video(video_id, request.get("video_status_before_pause"))
    elif job_type == "batch_video_process":
        index = request.get("current_index")
        entries = request.get("entries", [])
        if isinstance(index, int) and 0 <= index < len(entries):
            entry = entries[index]
            if entry.get("video_id"):
                store.release_resource_paused_video(entry["video_id"], entry.get("video_status_before_pause"))


def batch_retry_block_reason(status: str, state: dict, *, has_work: bool) -> str:
    """Explain why this batch cannot open a new retry queue."""
    if status in {"queued", "running", "resource_paused"}:
        return "请先完成或停止当前任务"
    if state.get("import_only"):
        return "这是仅导入批次，请在视频库选择视频后开始处理"
    return "" if has_work else "没有需要重试的视频"


def _legacy_retranscription_warning(store, state, pending, source_job_id, *, freeze=False):
    if state.get("retranscription_origin") or not state.get("options", {}).get("force_retranscribe"):
        return None
    uncertain = {}
    for entry, error in pending:
        if error or entry.get("retranscribed"):
            continue
        if not entry.get("video_id"):
            # The old import may have registered a duplicate before recording
            # its video ID. It can still resolve to a video with subtitles.
            source = entry.get("source_path", "")
            try:
                info = Path(source).stat()
                media = [info.st_size, info.st_mtime_ns]
            except OSError:
                media = None  # Registered-copy recovery already has a saved digest.
            digest = entry.get("content_hash") or ""
            existing = store.get_video_by_hash(digest) if digest else None
            snapshot = batch_transcript_input(store, existing["id"], replacing=True) if existing is not None else None
            if freeze:
                entry["legacy_import_confirmation"] = {"media": media, "video_id": existing["id"] if existing is not None else None,
                                                       "input": snapshot}
            uncertain[f"source:{source}"] = [digest, media, snapshot]
            continue
        video_id = entry["video_id"]
        snapshot = batch_transcript_input(store, video_id, replacing=True)
        if freeze:
            entry["retranscription_input"] = snapshot
        if snapshot and (snapshot["revision"] is not None or snapshot["has_review"]):
            uncertain[f"video:{video_id}"] = snapshot
    if not uncertain:
        return None
    scope = [str(store.path.resolve()), source_job_id, uncertain]
    token = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
    return {
        "message": f"旧批次有 {len(uncertain)} 项缺少重转完成记录。继续可能覆盖现有字幕及关联复习结果。",
        "confirmation": token,
    }


def _require_retranscription_confirmation(warning, confirmation: str | None) -> None:
    if warning and warning["confirmation"] != confirmation:
        raise ValueError(warning["message"] + " 请重新读取任务详情并确认后再提交。")


def batch_recovery_warnings(store: VideoStore, state: dict, *, status: str, job_id: str, can_retry: bool) -> dict:
    if state.get("retranscription_origin") or not state.get("options", {}).get("force_retranscribe"):
        return {}
    if can_retry:
        pending = batch_pending_entries(state, store, source_job_id=job_id)
        if warning := _legacy_retranscription_warning(store, state, pending, job_id):
            return {"retranscription_warning": warning}
    if status == "resource_paused":
        warnings = {}
        pending = batch_pending_entries(state, store, source_job_id=job_id)
        eligible = [(entry, error) for entry, error in pending if entry["status"] != "failed"]
        if warning := _legacy_retranscription_warning(store, state, eligible, job_id):
            warnings["retranscription_warning"] = warning
            skipped = deepcopy(state)
            _skip_current_batch_entry(skipped)
            pending = batch_pending_entries(skipped, store, source_job_id=job_id)
            if skip_warning := _legacy_retranscription_warning(
                store, skipped, [(entry, error) for entry, error in pending if entry["status"] != "failed"], job_id,
            ):
                warnings["skip_retranscription_warning"] = skip_warning
        return warnings
    return {}


def prepare_batch_retry(
    store: VideoStore, state: dict, *, status: str, force_retranscribe: bool, source_job_id: str,
    confirmation: str | None = None,
) -> None:
    """Reopen unfinished entries at their next unfinished step."""
    pending = batch_pending_entries(state, store, source_job_id=source_job_id)
    if reason := batch_retry_block_reason(status, state, has_work=any(not error for _, error in pending)):
        raise ValueError(reason)
    if state.get("version") == 3:
        for entry, error in pending:
            if error:
                entry.update(status="failed", error=error, blocked_error=True)
            else:
                selected_batch.reopen_entry(entry)
        state["api_error"] = ""
        state.pop("batch_phase", None)
        state["current_index"] = None
        _clear_previous_submission(state)
        return
    _require_retranscription_confirmation(
        _legacy_retranscription_warning(store, state, pending, source_job_id, freeze=True), confirmation,
    )
    slides_only = status in {"failed", "interrupted"} and state.get("batch_phase") == "slides" and any(
        not error and batch_has_pending_slides(entry) for entry, error in pending
    )
    for entry, error in pending:
        if error:
            if entry["status"] != "failed" or not entry.get("error"):
                entry.update(status="failed", error=error)
            continue
        if slides_only:
            continue
        entry.get("step_errors", {}).pop("slides", None)
        if not entry.get("video_id"):
            entry["status"] = "pending_import"
        elif not state.get("process_transcript", True):
            entry["status"] = "pending_ppt"
        elif batch_entry_needs_transcription(store, entry, force_retranscribe):
            entry["status"] = "pending_asr"
        else:
            entry["status"] = "pending_ai"
        entry["error"] = ""
    state["api_error"] = ""
    if not slides_only:
        state.pop("batch_phase", None)
    _clear_previous_submission(state)


def _skip_current_batch_entry(state: dict) -> bool:
    index = state.get("current_index")
    if index is None:
        index = next((i for i, entry in enumerate(state["entries"]) if entry["status"] not in DONE | {"failed"}), None)
    if index is not None:
        entry = state["entries"][index]
        if state.get("version") == 3:
            entry["skipped_by_user"] = True
            for step in entry["steps"]:
                if step["status"] in {"pending", "running"}:
                    step.update(status="skipped", error="")
            selected_batch.refresh_entry(entry)
        else:
            entry["status"] = "skipped"
        return True
    return False


def prepare_batch_resume(
    store: VideoStore, state: dict, *, skip_current: bool, source_job_id: str, confirmation: str | None = None,
) -> bool:
    """Apply the requested skip and report whether the batch has work left."""
    settled = DONE | {"failed"}
    skipped = skip_current and _skip_current_batch_entry(state)
    if state.get("version") == 3:
        pending = batch_pending_entries(state, store, source_job_id=source_job_id)
        _clear_previous_submission(state)
        return skipped or any(
            step["status"] in {"pending", "running"} or entry["status"] == "pending_import"
            for entry, blocked in pending if not blocked for step in entry["steps"]
        ) or any(entry["status"] == "pending_import" and not blocked for entry, blocked in pending)
    pending_slides = state.get("extract_slides") and any(map(batch_has_pending_slides, state["entries"]))
    if state.get("batch_phase") == "slides":
        _clear_previous_submission(state)
        return skipped or pending_slides
    if not state.get("options", {}).get("force_retranscribe"):
        _clear_previous_submission(state)
        return pending_slides or any(entry["status"] not in settled for entry in state["entries"])
    pending = batch_pending_entries(state, store, source_job_id=source_job_id)
    eligible = [(entry, error) for entry, error in pending if entry["status"] != "failed"]
    _require_retranscription_confirmation(
        _legacy_retranscription_warning(store, state, eligible, source_job_id, freeze=True), confirmation,
    )
    _clear_previous_submission(state)
    # Missing sources are handed to the worker so their errors appear in the
    # successor, even when all remaining sources have disappeared.
    return pending_slides or any(entry["status"] not in settled for entry in state["entries"])


def _clear_previous_submission(state: dict) -> None:
    # A successor has a new request identity, while the original consent rules still apply.
    if state.pop("mcp_request", None):
        state.setdefault("asr_preparation_requires_consent", True)
