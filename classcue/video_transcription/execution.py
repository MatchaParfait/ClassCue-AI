"""Generate, reuse, or replace the official transcript of one video.
生成、复用或替换单个视频的正式字幕。
"""

from dataclasses import dataclass
from pathlib import Path
from sqlite3 import Row
import time
from typing import Callable

from classcue.video_transcription.models import get_model, selected_model_id
from classcue.core import TranscriptSegment
from classcue.diagnostics import get_logger, log_exception
from classcue.video_processing.control import ProcessingCancelled, ResourcePaused
from classcue.video_transcription.checkpoint_io import capture_transcript_checkpoints
from classcue.video_transcription.transcriber import asr_session
from classcue.video_store import VideoStore
from classcue.video_transcription import media


EMPTY_TRANSCRIPT = "未识别到可保存的字幕，请确认视频包含可识别的语音后重试"
LOGGER = get_logger("video_transcription")


@dataclass(frozen=True)
class TranscriptResult:
    """A readable transcript, with whether this call wrote it to the library."""

    segments: list[TranscriptSegment]
    newly_saved: bool

    @property
    def segment_count(self) -> int:
        return len(self.segments)


def _transcribe_and_save(
    store: VideoStore,
    video: Row,
    model_id: str,
    *,
    progress: Callable[[float, str], None] | None,
    should_stop: Callable[[], bool] | None,
    qwen_options,
    empty_error: str,
    replace: bool = False,
    keep_completed_on_stop: bool = False,
    batch_origin: str | None = None,
    expected_input: dict | None = None,
) -> TranscriptResult:
    started = time.perf_counter()
    with capture_transcript_checkpoints() as checkpoints:
        segments, _duration = media.transcribe_video_audio(
            Path(video["video_path"]), media.audio_path(store, video), progress=progress, asr_model_id=model_id,
            should_stop=should_stop,
            **({"qwen_options": qwen_options} if qwen_options is not None else {}),
        )
    if not keep_completed_on_stop and should_stop and should_stop():
        raise ProcessingCancelled("用户已请求停止转写")
    if not segments:
        raise ValueError(empty_error)
    checkpoint = {"checkpoint": checkpoints[0]} if len(checkpoints) == 1 else {}
    elapsed = time.perf_counter() - started
    if replace:
        if batch_origin is None:
            store.replace_transcript_for_reanalysis(video["id"], segments, model_id, **checkpoint)
        else:
            store.replace_transcript_for_reanalysis(
                video["id"], segments, model_id, batch_origin=batch_origin, expected_input=expected_input, **checkpoint,
            )
    else:
        store.mark_transcribed(video["id"], segments, model_id, **checkpoint)
    try:
        store.record_transcription_metrics(video["id"], elapsed)
    except Exception as exc:
        log_exception(LOGGER, "Could not record metrics for saved transcript", exc=exc, video_id=video["id"])
    return TranscriptResult(segments, newly_saved=True)


def ensure_video_transcript(
    store: VideoStore,
    video: Row,
    *,
    asr_model_id: str | None = None,
    progress: Callable[[float, str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    qwen_options=None,
    keep_completed_on_stop: bool = False,
) -> TranscriptResult:
    """Reuse saved segments, or generate and save them for a checked video."""
    segments = store.get_segments(video["id"])
    if segments:
        return TranscriptResult(segments, newly_saved=False)
    model_id = get_model(asr_model_id or selected_model_id()).id
    store.set_status(video["id"], "processing")
    if progress:
        progress(0, f"{video['filename']}：直接读取视频音轨")
    return _transcribe_and_save(
        store, video, model_id, progress=progress, should_stop=should_stop,
        qwen_options=qwen_options, empty_error=EMPTY_TRANSCRIPT, keep_completed_on_stop=keep_completed_on_stop,
    )


@asr_session()
def retranscribe_video(
    store: VideoStore,
    video_id: int,
    asr_model_id: str,
    progress: Callable[[float, str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    qwen_options=None,
    *,
    batch_origin: str | None = None,
    expected_input: dict | None = None,
) -> TranscriptResult:
    """Replace old results atomically only after a new transcription succeeds."""
    model_id = get_model(asr_model_id).id
    video = store.get_video(video_id)
    if not video:
        raise ValueError("视频记录不存在")
    if not Path(video["video_path"]).is_file():
        raise ValueError("找不到原视频")
    if batch_origin is not None and store.transcript_input(video_id, replacing=True) != expected_input:
        raise ValueError("视频或字幕在批次提交后已改变，保留当前结果")
    if not store.claim_retranscription(video_id):
        raise ValueError("该视频正在处理中，不能重新转写")
    try:
        return _transcribe_and_save(
            store, video, model_id, progress=progress, should_stop=should_stop, qwen_options=qwen_options,
            empty_error="新模型没有识别到字幕，原字幕和复习状态已保留。", replace=True,
            batch_origin=batch_origin, expected_input=expected_input,
        )
    except ResourcePaused:
        store.set_status(video_id, "resource_paused")
        raise
    except Exception:
        if batch_origin is None:
            store.set_status(video_id, video["status"])
        else:
            store.set_status_if_processing(video_id, video["status"])
        raise
