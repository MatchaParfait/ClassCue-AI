"""Run a saved transcript-only job and record the state needed after a pause.
执行已记录的仅转写任务，并保存资源暂停后需要的状态。
"""

from pathlib import Path

from classcue.video_transcription.models import frozen_selection
from classcue.video_processing.control import ResourcePaused
from classcue.video_store import VideoStore
from classcue.video_transcription.execution import ensure_video_transcript, retranscribe_video


def run_transcription_task(store: VideoStore, request: dict, update, should_cancel) -> dict:
    video_id = request["video_id"]
    video = store.get_video(video_id)
    if video is None:
        raise ValueError("视频不存在")
    options = request["options"]
    selection = request["asr_selection"]
    force_retranscribe = options["force_retranscribe"]
    if not force_retranscribe and not Path(video["video_path"]).is_file():
        raise ValueError("原视频已被移动或删除")

    def progress(value, message):
        update(value, message, "transcribing")

    with frozen_selection(selection, allow_preparation=False):
        try:
            if force_retranscribe:
                transcript = retranscribe_video(
                    store, video_id, selection["model_id"], progress=progress,
                    should_stop=should_cancel, qwen_options=options["qwen_options"],
                )
            else:
                transcript = ensure_video_transcript(
                    store, video, progress=progress, asr_model_id=selection["model_id"],
                    should_stop=should_cancel, qwen_options=options["qwen_options"],
                )
        except ResourcePaused as exc:
            if not force_retranscribe:
                store.set_status(video_id, "resource_paused")
            exc.resume_request = {**request, "video_status_before_pause": video["status"]}
            raise
        except Exception:
            if not force_retranscribe:
                current = store.get_video(video_id)
                if current is not None and current["status"] == "processing":
                    store.set_status(video_id, "failed")
            raise

    return {
        "status": "transcribed",
        "segment_count": transcript.segment_count,
        "committed": transcript.newly_saved,
    }
