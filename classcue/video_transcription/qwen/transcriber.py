"""Qwen word alignment to the application's existing subtitle data contract.

Qwen 规范化模型的原生识别和对齐结果。
"""

from __future__ import annotations

from contextlib import contextmanager
from functools import partial
import math
import os
import gc
import sys
from pathlib import Path
from typing import Callable

from classcue.core import TranscriptSegment
from classcue.video_transcription.audio_decode import decode_audio
from classcue.video_transcription.subtitle_timing import QwenAlignmentError, aligned_segments


def recover_aligned_segments(
    model, text, items, waveform, *, allow_recovery=True, diagnostic=None,
) -> list[TranscriptSegment]:
    """Retry only end-boundary failures once, without changing the source timeline."""
    audio, rate = waveform
    duration = len(audio) / rate
    try:
        return aligned_segments(text, items, 0, duration)
    except QwenAlignmentError as error:
        if not allow_recovery or error.details["reason"] != "audio_end":
            raise
        original_error = error.details

    import numpy as np

    # Changing the trailing acoustic boundary can resolve the aligner's end drift.
    # Recovered timestamps must fit the ORIGINAL audio even before normalization.
    padding_samples = round(rate * .25)
    context = {"original_error": original_error, "padding_samples": padding_samples,
               "sample_rate": rate}
    if diagnostic:
        diagnostic({**context, "status": "retrying"})
    try:
        outputs = model.align(
            audio=[(np.pad(audio, (0, padding_samples)), rate)],
            text=[text], language="Chinese",
        )
        if len(outputs) != 1:
            raise ValueError("Unexpected alignment recovery output count")
        recovered = list(outputs[0].items)
        cues = aligned_segments(text, recovered, 0, duration)
        previous = 0.0
        for index, item in enumerate(recovered):
            start, end = float(item.start_time), float(item.end_time)
            if start < 0 or end > duration:
                raise QwenAlignmentError("recovery_bounds", index, start, end, previous, duration)
            previous = start
    except Exception as error:
        if diagnostic:
            diagnostic({**context, "status": "failed", "error_type": type(error).__name__,
                        "error": str(error)})
        raise
    if diagnostic:
        diagnostic({**context, "status": "recovered", "word_count": len(recovered),
                    "max_end_seconds": max((float(item.end_time) for item in recovered), default=0),
                    "zero_duration_words": sum(item.start_time == item.end_time for item in recovered)})
    return cues


@contextmanager
def _checkpoint_reader():
    if os.name != "nt":
        yield
        return
    from safetensors import safe_open
    from transformers import modeling_utils

    # Avoid the native crash observed with memory-mapped Windows checkpoint loading.
    previous = modeling_utils.safe_open
    modeling_utils.safe_open = partial(safe_open, backend="pread")
    try:
        yield
    finally:
        modeling_utils.safe_open = previous


def load_qwen_model(recognizer_path: str, aligner_path: str, *, load_aligner=True):
    os.environ.setdefault("ONEDNN_PRIMITIVE_CACHE_CAPACITY", "0")
    import torch
    from qwen_asr import Qwen3ASRModel

    cpu_threads = int(os.environ.get("QWEN_CPU_THREADS", "4"))
    if cpu_threads < 1:
        raise ValueError("QWEN_CPU_THREADS must be positive")
    torch.set_num_threads(cpu_threads)
    try:
        torch.set_num_interop_threads(1)
    except RuntimeError:
        # Inter-op configuration can only be set before parallel work starts.
        pass
    device = "cuda:0" if torch.cuda.is_available() else "cpu"
    # An 8 GB GPU has room for ASR; keep the aligner on CPU to avoid contention.
    aligner_device = device
    max_inference_batch_size = 1
    if device != "cpu" and torch.cuda.get_device_properties(0).total_memory < 12 * 1024**3:
        aligner_device = "cpu"
    elif device != "cpu":
        max_inference_batch_size = 2
    with _checkpoint_reader():
        return Qwen3ASRModel.from_pretrained(
            recognizer_path,
            dtype=torch.float16 if device != "cpu" else torch.float32,
            device_map=device,
            attn_implementation="sdpa",
            local_files_only=True,
            max_inference_batch_size=max_inference_batch_size,
            max_new_tokens=1024,
            forced_aligner=aligner_path if load_aligner else None,
            forced_aligner_kwargs={
                "dtype": torch.float16 if aligner_device != "cpu" else torch.float32,
                "device_map": aligner_device,
                "attn_implementation": "sdpa",
                "local_files_only": True,
            },
        )


def transcribe_qwen(
    model,
    audio_path: str | Path,
    progress: Callable[[float, str], None] | None = None,
    *,
    audio_profile: str = "general",
    skip_non_speech: bool | None = None,
    chunk_seconds: float = 90,
    batch_size: int = 2,
    speech_padding_seconds: float = .3,
    min_removed_seconds: float = 1.5,
    silence_report: dict | None = None,
) -> tuple[list[TranscriptSegment], int]:
    from classcue.video_transcription.qwen.silence import resolve_silence_skipping

    skip_non_speech = resolve_silence_skipping(
        audio_profile, skip_non_speech=skip_non_speech,
    )
    if silence_report is not None:
        silence_report["routing"] = {
            "audio_profile": audio_profile, "skip_non_speech": skip_non_speech,
        }
    audio = decode_audio(audio_path)
    duration = len(audio) / 16000
    if skip_non_speech:
        return _transcribe_with_silence_skipping(
            model, audio, progress, chunk_seconds, batch_size,
            speech_padding_seconds, min_removed_seconds, silence_report,
        )
    if progress:
        progress(0.02, "Qwen 官方长音频转写与时间对齐")

    # Let Qwen's official wrapper split long input, batch ASR/alignment, and
    # merge timestamps back onto the original audio timeline.
    outputs = model.transcribe(
        audio=(audio, 16000),
        language="Chinese",
        return_time_stamps=True,
    )
    if len(outputs) != 1:
        raise ValueError("Qwen 返回了非预期数量的转写结果。")

    output = outputs[0]
    alignment = output.time_stamps
    items = list(alignment.items) if alignment is not None else []
    result = aligned_segments(output.text, items, 0.0, duration, 1)
    if progress:
        progress(0.98, f"Qwen 官方长音频转写完成，共 {len(result)} 段")
    return result, round(duration * 1000)


def _transcribe_with_silence_skipping(
    model, audio, progress, chunk_seconds, batch_size, padding, minimum, report,
):
    from classcue.storage.business_temp import WorkDirectory
    import wave
    import numpy as np
    from classcue.video_transcription.qwen.boundaries import plan_spans
    from classcue.video_transcription.qwen.silence import build_silence_plan, compact_audio, restore_segments
    from classcue.video_transcription.qwen.vad import detect_speech

    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    if progress:
        progress(.02, "FireRedVAD 检测人声与无人声区域")
    with WorkDirectory("timeline.wav") as temporary:
        wav_path = Path(temporary) / "timeline.wav"
        with wave.open(str(wav_path), "wb") as target:
            target.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            target.writeframes((np.clip(audio, -1, 32767 / 32768) * 32768).astype("<i2").tobytes())
        vad = detect_speech(wav_path, "firered")
    spans = plan_spans(audio, 16000, chunk_seconds, "firered", vad["speech_intervals"])
    plan = build_silence_plan(
        spans, len(audio), 16000, vad["speech_intervals"], enabled=True,
        padding_seconds=padding, min_removed_seconds=minimum,
    )
    warnings, segments = [], []
    if report is not None:
        report.update({"vad": vad, "silence": plan, "mapping_warnings": warnings})
    chunks = [c for c in plan["chunks"] if c["input_samples"]]
    previous = model.max_inference_batch_size
    model.max_inference_batch_size = batch_size
    try:
        for index in range(0, len(chunks), batch_size):
            from classcue.video_transcription.memory import ensure_memory_headroom
            ensure_memory_headroom()
            group = chunks[index:index + batch_size]
            outputs = model.transcribe(
                audio=[(compact_audio(audio, c), 16000) for c in group],
                language="Chinese", return_time_stamps=True,
            )
            if len(outputs) != len(group):
                raise ValueError("Unexpected Qwen batch output count")
            for chunk, output in zip(group, outputs):
                items = list(output.time_stamps.items) if output.time_stamps is not None else []
                cues = aligned_segments(output.text, items, 0, chunk["input_samples"] / 16000)
                for cue in restore_segments(cues, chunk, 16000, len(audio), warnings=warnings):
                    segments.append(TranscriptSegment(
                        len(segments) + 1, cue.start_ms, cue.end_ms, cue.text, cue.words,
                    ))
            if progress:
                progress(.1 + .88 * (index + len(group)) / max(1, len(chunks)),
                         f"Qwen 无人声跳过转写 {index + len(group)}/{len(chunks)}")
            del outputs, group
            _release_qwen_workspace()
    finally:
        model.max_inference_batch_size = previous
    return segments, round(len(audio) * 1000 / 16000)


def _release_qwen_workspace():
    gc.collect()
    torch = sys.modules.get("torch")
    if torch is not None and torch.cuda.is_available():
        torch.cuda.empty_cache()


def transcribe_qwen_batch(model, audio_paths, batch_size: int = 2, progress=None):
    """Batch independent timeline-preserving chunks through the official API."""
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    audios = [decode_audio(path) for path in audio_paths]
    if not audios:
        return []
    previous = model.max_inference_batch_size
    model.max_inference_batch_size = batch_size
    try:
        if progress:
            progress(.02, f"Qwen batch: {len(audios)} chunks, BS={batch_size}")
        outputs = model.transcribe(
            audio=[(audio, 16000) for audio in audios],
            language="Chinese", return_time_stamps=True,
        )
        if len(outputs) != len(audios):
            raise ValueError("Unexpected Qwen batch output count")
        results = []
        for audio, output in zip(audios, outputs):
            duration = len(audio) / 16000
            alignment = output.time_stamps
            items = list(alignment.items) if alignment is not None else []
            segments = aligned_segments(output.text, items, 0, duration, 1)
            results.append((segments, round(duration * 1000)))
        if progress:
            progress(1, "Qwen batch complete")
        return results
    finally:
        model.max_inference_batch_size = previous
        _release_qwen_workspace()
