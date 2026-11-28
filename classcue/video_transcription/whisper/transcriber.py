"""Run CTranslate2 Whisper and map its native word timestamps.

运行 CTranslate2 Whisper 并转换原生字词时间戳。
"""

from classcue.core import TranscriptSegment
from classcue.video_processing.control import ProcessingCancelled
from classcue.video_transcription.whisper.backend import whisper_backend
from classcue.video_transcription.errors import ASRSetupError
from classcue.video_transcription.models import get_model


def load_whisper_model(recognizer_path, device, compute_type):
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise ASRSetupError("未安装 faster-whisper，请先运行 pip install -r requirements.txt") from exc
    return WhisperModel(
        str(recognizer_path), device=device, compute_type=compute_type, local_files_only=True,
    )


def transcribe_whisper(audio_path, model_id, progress, should_stop, *, load_model, operation_lock):
    backend = whisper_backend()
    with operation_lock:
        if should_stop and should_stop():
            raise ProcessingCancelled("用户已请求停止处理")
        if progress:
            progress(0.03, f"准备 {get_model(model_id).label}（{backend.device} · {backend.compute_type}）...")
        try:
            model = load_model(model_id, backend.device, backend.compute_type)
        except Exception as exc:
            raise ASRSetupError(f"Whisper 模型加载失败：{exc}") from exc
        segments_iter, info = model.transcribe(
            str(audio_path), language="zh", word_timestamps=True, vad_filter=True, beam_size=5
        )
        result: list[TranscriptSegment] = []
        estimated_duration = float(info.duration or 1.0)
        for index, segment in enumerate(segments_iter, start=1):
            if should_stop and should_stop():
                raise ProcessingCancelled("用户已请求停止处理")
            start_ms, end_ms = int(segment.start * 1000), int(segment.end * 1000)
            words = [
                {"word": word.word, "start": word.start, "end": word.end, "probability": word.probability}
                for word in (segment.words or [])
            ]
            result.append(TranscriptSegment(index, start_ms, end_ms, segment.text.strip(), words))
            if progress:
                progress(
                    min(0.98, 0.06 + segment.end / estimated_duration * 0.92),
                    f"已转写 {index} 段 · {int(segment.end)} 秒",
                )
    duration_ms = int(estimated_duration * 1000)
    if result:
        duration_ms = max(duration_ms, result[-1].end_ms)
    return result, duration_ms
