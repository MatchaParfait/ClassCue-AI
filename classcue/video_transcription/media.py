"""Read a video audio track and manage its temporary WAV or model cache.
读取视频音轨，管理临时 WAV 和模型转写缓存。
"""

from pathlib import Path
from typing import Callable

from classcue.video_transcription.models import ModelBusyError, get_model, selected_model_id
from classcue.storage.directories import configured_audio_directory
from classcue.core import TranscriptSegment
from classcue.media import extract_audio
from classcue.paths import PROJECT_ROOT
from classcue.video_processing.control import ProcessingCancelled, ResourcePaused
from classcue.video_transcription.transcriber import ASRSetupError, transcribe_audio
from classcue.video_store import VideoStore


def audio_path(store: VideoStore, video) -> Path:
    directory = configured_audio_directory(PROJECT_ROOT, Path(store.path).resolve().parent)
    path = directory / Path(video["audio_path"]).name if directory else Path(video["audio_path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def transcribe_video_audio(
    video_path: Path,
    temporary_audio_path: Path,
    progress: Callable[[float, str], None] | None = None,
    asr_model_id: str | None = None,
    should_stop: Callable[[], bool] | None = None,
    qwen_options=None,
) -> tuple[list[TranscriptSegment], int]:
    """Read the video audio track directly; use a temporary WAV only for incompatible media."""
    kwargs = {"progress": progress}
    if should_stop is not None:
        kwargs["should_stop"] = should_stop
    if asr_model_id is not None:
        kwargs["model_id"] = asr_model_id
    engine = get_model(asr_model_id or selected_model_id()).engine
    if engine in {"qwen", "firered"}:
        kwargs["cache_directory"] = temporary_audio_path.parent / f"{engine}_jobs"
        if engine == "qwen" and qwen_options is not None:
            kwargs["qwen_options"] = qwen_options
        return transcribe_audio(video_path, **kwargs)
    temporary_audio_path.unlink(missing_ok=True)
    try:
        return transcribe_audio(video_path, **kwargs)
    except (ASRSetupError, ModelBusyError, ProcessingCancelled, ResourcePaused):
        raise
    except Exception as direct_error:
        if progress:
            progress(0.02, "直接读取视频音轨失败，正在使用临时 WAV 兼容模式...")
        try:
            extract_audio(video_path, temporary_audio_path, should_stop=should_stop)
            return transcribe_audio(temporary_audio_path, **kwargs)
        except (ASRSetupError, ModelBusyError, ProcessingCancelled, ResourcePaused):
            raise
        except Exception as fallback_error:
            raise RuntimeError(
                f"无法转写视频音轨；直接读取失败：{direct_error}；临时 WAV 回退失败：{fallback_error}"
            ) from fallback_error
        finally:
            temporary_audio_path.unlink(missing_ok=True)
