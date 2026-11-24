"""Prepare video jobs to resume or retry from their recorded progress.
根据视频任务已记录的进度准备续跑或重试。
"""

from classcue.video_processing.batch import DONE, batch_entry_needs_transcription, batch_pending_entries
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


def prepare_batch_retry(store: VideoStore, state: dict, *, status: str, force_retranscribe: bool) -> None:
    """Reopen unfinished entries at their next unfinished step."""
    pending = batch_pending_entries(state, store)
    if reason := batch_retry_block_reason(status, state, has_work=any(not error for _, error in pending)):
        raise ValueError(reason)
    for entry, error in pending:
        if error:
            if entry["status"] != "failed" or not entry.get("error"):
                entry.update(status="failed", error=error)
            continue
        if not entry.get("video_id"):
            entry["status"] = "pending_import"
        elif batch_entry_needs_transcription(store, entry, force_retranscribe):
            entry["status"] = "pending_asr"
        else:
            entry["status"] = "pending_ai"
        entry["error"] = ""
    state["api_error"] = ""
    _clear_previous_submission(state)


def prepare_batch_resume(state: dict, *, skip_current: bool) -> bool:
    """Apply the requested skip and report whether the batch has work left."""
    settled = DONE | {"failed"}
    if skip_current:
        index = state.get("current_index")
        if index is None:
            index = next((i for i, entry in enumerate(state["entries"]) if entry["status"] not in settled), None)
        if index is not None:
            state["entries"][index]["status"] = "skipped"
    _clear_previous_submission(state)
    return any(entry["status"] not in settled for entry in state["entries"])


def _clear_previous_submission(state: dict) -> None:
    # A successor has a new request identity, while the original consent rules still apply.
    if state.pop("mcp_request", None):
        state.setdefault("asr_preparation_requires_consent", True)
