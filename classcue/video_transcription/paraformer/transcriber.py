"""Official BiCIF Paraformer timestamps and bounded CPU/CUDA batches.

Paraformer 规范化模型的原生识别和对齐结果。
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, replace
import json
import math
import os
from pathlib import Path
from classcue.storage.business_temp import WorkDirectory
from time import perf_counter
from types import SimpleNamespace
import wave

from classcue.core import TranscriptSegment
from classcue.video_transcription.audio_decode import stream_decode_audio_to_wav
from classcue.video_transcription.subtitle_timing import aligned_segments
from classcue.video_transcription.paraformer.routing import lower_batch_size
from classcue.video_processing.control import ResourcePaused


from classcue.video_transcription.fsmn_vad import (
    VAD_MAX_SEGMENT_MS, VAD_END_SILENCE_MS, detect_speech, ordered_interval_indices,
    validate_funasr_component, validate_vad_component,
)
from classcue.video_transcription.torch_worker import (
    DEFAULT_CPU_THREADS, is_cuda_oom, observe_encoder_batches, release_cuda_memory,
    runtime_environment, synchronize_device,
)


@dataclass
class ParaformerModels:
    recognizer: object
    vad: object
    cpu_threads: int
    device: str = "cpu"
    vad_device: str = "cpu"


def _validate_component(directory: str | Path, kind: str) -> Path:
    if kind == "vad":
        return validate_vad_component(directory)
    required = ["model.pt", "config.yaml", "configuration.json", "am.mvn"]
    if kind == "recognizer":
        required += ["tokens.json", "seg_dict"]
    path, config = validate_funasr_component(directory, kind, required)
    if kind == "recognizer" and (
        config.get("model") != "BiCifParaformer" or config.get("predictor") != "CifPredictorV3"
    ):
        raise ValueError("Reliable timestamps require official BiCifParaformer/CifPredictorV3 weights")
    return path


def load_paraformer_model(
    recognizer_path: str | Path, vad_path: str | Path, *, cpu_threads: int = DEFAULT_CPU_THREADS,
    device: str = "cpu", vad_device: str = "cpu",
) -> ParaformerModels:
    if vad_device not in ("cpu", "gpu"):
        raise ValueError("Paraformer VAD device must be cpu or gpu")
    if device == "cpu" and vad_device != "cpu":
        raise ValueError("CPU Paraformer requires CPU VAD")
    os.environ.update(runtime_environment(device, cpu_threads))
    recognizer_path = _validate_component(recognizer_path, "recognizer")
    vad_path = _validate_component(vad_path, "vad")
    import torch
    from funasr import AutoModel
    from classcue.video_transcription.funasr_checkpoint import reuse_funasr_checkpoint_tensors

    if device == "cpu" and torch.cuda.is_available():
        raise RuntimeError("CUDA must be hidden before importing torch")
    if device == "gpu" and not torch.cuda.is_available():
        raise RuntimeError("Paraformer GPU requires available CUDA; CPU fallback is disabled")
    torch.set_num_threads(cpu_threads)
    try:
        torch.set_num_interop_threads(1)
    except RuntimeError:
        pass
    options = {
        "device": "cuda:0" if device == "gpu" else "cpu",
        "ngpu": 1 if device == "gpu" else 0, "ncpu": cpu_threads, "hub": "ms",
        "disable_update": True, "check_latest": False, "disable_pbar": True,
        "trust_remote_code": False, "vad_model": None, "punc_model": None,
        "spk_model": None, "lm_model": None,
    }
    # CPU VAD avoids per-frame CUDA scalar reads without changing detection logic.
    vad_options = {
        **options, "device": "cuda:0" if vad_device == "gpu" else "cpu",
        "ngpu": 1 if vad_device == "gpu" else 0,
    }
    with reuse_funasr_checkpoint_tensors(AutoModel):
        recognizer = AutoModel(model=str(recognizer_path), **options)
        vad = AutoModel(
            model=str(vad_path), max_single_segment_time=VAD_MAX_SEGMENT_MS, **vad_options,
        )
    if vad.model.vad_opts.max_single_segment_time != VAD_MAX_SEGMENT_MS:
        raise RuntimeError("FSMN-VAD maximum segment length was not applied at construction")
    for model, component_device in ((recognizer, device), (vad, vad_device)):
        expected_device = "cuda" if component_device == "gpu" else "cpu"
        if any(parameter.device.type != expected_device for parameter in model.model.parameters()):
            raise RuntimeError(f"Paraformer parameters must stay on {expected_device}")
        model.model.eval()
    return ParaformerModels(recognizer, vad, cpu_threads, device, vad_device)


def timestamp_segments(
    output: dict, offset_ms: int, duration_ms: int, first_id: int = 1,
) -> list[TranscriptSegment]:
    raw_text = output.get("text", "")
    if not isinstance(raw_text, str):
        raise ValueError("Invalid Paraformer output text")
    timestamps = output.get("timestamp", [])
    if not raw_text.strip():
        if timestamps:
            raise ValueError("Paraformer returned timestamps without text")
        return []
    # BiCIF sentence_postprocess returns space-separated timestamp units,
    # including merged English subwords, not arbitrary character durations.
    tokens = raw_text.split()
    if not isinstance(timestamps, list) or len(tokens) != len(timestamps):
        raise ValueError("Paraformer timestamp units do not cover the full text")
    words = []
    for token, stamp in zip(tokens, timestamps):
        if not isinstance(stamp, (list, tuple)) or len(stamp) != 2:
            raise ValueError("Invalid Paraformer timestamp pair")
        start, end = map(float, stamp)
        if not math.isfinite(start) or not math.isfinite(end):
            raise ValueError("Nonfinite Paraformer timestamp")
        words.append(SimpleNamespace(text=token, start_time=start / 1000, end_time=end / 1000))
    text = ""
    previous = ""
    for token in tokens:
        if previous and previous[-1].isascii() and token[0].isascii():
            text += " "
        text += token
        previous = token
    return aligned_segments(text, words, offset_ms / 1000, duration_ms / 1000, first_id)


def transcribe_paraformer(
    model: ParaformerModels, audio_path: str | Path, progress=None, *,
    batch_size: int = 4, temporary_directory: str | Path | None = None,
    audit: dict | None = None, batch_order: str = "length",
) -> tuple[list[TranscriptSegment], int]:
    import numpy as np

    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError("batch_size must be a positive integer")
    ordered_interval_indices([], batch_order)
    audit = audit if audit is not None else {}
    audit.update({
        "backend": f"funasr-pytorch-{'cuda' if model.device == 'gpu' else 'cpu'}",
        "device": "cuda:0" if model.device == "gpu" else "cpu", "batch_size": batch_size,
        "vad_device": "cuda:0" if model.vad_device == "gpu" else "cpu",
        "cpu_threads": model.cpu_threads, "timestamp_source": "official-bicif",
        "vad_mode": "offline-file", "vad_end_silence_ms": VAD_END_SILENCE_MS,
        "vad_batch_size": batch_size, "vad_input_count": 1,
        "vad_max_segment_ms": VAD_MAX_SEGMENT_MS,
        "batch_order": batch_order, "estimated_padded_seconds": 0.0,
        "batch_sizes": [], "batches": [], "stage_seconds": {},
        "effective_batch_size": batch_size, "oom_recovery": [],
    })
    context = WorkDirectory("timeline.wav") if temporary_directory is None else nullcontext(
        str(temporary_directory)
    )
    with context as temporary:
        directory = Path(temporary)
        directory.mkdir(parents=True, exist_ok=True)
        wav_path = directory / "timeline.wav"
        started = perf_counter()
        duration_ms = stream_decode_audio_to_wav(audio_path, wav_path, progress)
        audit["stage_seconds"]["audio"] = perf_counter() - started
        synchronize_device(model)
        started = perf_counter()
        # FSMN-VAD accepts one file; its internal chunks are not a file batch.
        with observe_encoder_batches(model.vad) as vad_encoder_batches:
            intervals = detect_speech(model.vad, wav_path, progress, batch_size=batch_size)
        synchronize_device(model)
        audit["stage_seconds"]["vad"] = perf_counter() - started
        audit["vad_encoder_batch_sizes"] = vad_encoder_batches
        audit["speech_intervals_ms"] = intervals
        audit["speech_seconds"] = sum(end - start for start, end in intervals) / 1000
        input_order = ordered_interval_indices(intervals, batch_order)
        audit["input_order"] = input_order
        audit["stage_seconds"].update({"asr": 0.0, "validation": 0.0})
        raw_path = audit.get("raw_output_path")
        raw_context = nullcontext(None)
        if raw_path:
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)
            raw_context = Path(raw_path).open("w", encoding="utf-8")
        segments_by_interval = [[] for _ in intervals]
        with wave.open(str(wav_path), "rb") as source, raw_context as raw_output:
            index, current_batch_size = 0, batch_size
            while index < len(intervals):
                original_indices = input_order[index:index + current_batch_size]
                group = [intervals[original_index] for original_index in original_indices]
                audios = []
                for start, end in group:
                    source.setpos(round(start * 16))
                    samples = source.readframes(round((end - start) * 16))
                    audio = np.frombuffer(samples, dtype="<i2").astype(np.float32)
                    audio /= 32768
                    audios.append(audio)
                del audio
                synchronize_device(model)
                started = perf_counter()
                try:
                    with observe_encoder_batches(model.recognizer) as encoder_batches:
                        outputs = model.recognizer.generate(
                            input=audios, batch_size=current_batch_size, fs=16000,
                            output_timestamp=True, pred_timestamp=True,
                        )
                    synchronize_device(model)
                except Exception as exc:
                    if model.device != "gpu" or not is_cuda_oom(exc):
                        raise
                    elapsed = perf_counter() - started
                    next_size = lower_batch_size(min(current_batch_size, len(group)))
                    failure = {
                        "stage": "asr", "completed_intervals": index,
                        "failed_interval_indices": original_indices,
                        "batch_size": current_batch_size, "actual_batch_size": len(group),
                        "next_batch_size": next_size, "duration": elapsed,
                    }
                    audit["oom_recovery"].append(failure)
                    audit["stage_seconds"]["asr"] += elapsed
                    exc.__traceback__ = None
                    del audios
                    release_cuda_memory()
                    if next_size is None:
                        raise ResourcePaused(
                            "Paraformer GPU 在 BS1 仍显存不足，任务已暂停；请释放显存后继续。",
                            failure=failure,
                        ) from None
                    current_batch_size = next_size
                    audit["effective_batch_size"] = next_size
                    if progress:
                        progress(
                            .2 + .78 * index / len(intervals),
                            f"Paraformer CUDA OOM: retrying failed batch with BS{next_size}",
                        )
                    continue
                elapsed = perf_counter() - started
                audit["stage_seconds"]["asr"] += elapsed
                if len(outputs) != len(group):
                    raise ValueError("Paraformer batch output count does not match the input")
                if encoder_batches and encoder_batches != [len(group)]:
                    raise ValueError("Paraformer did not execute the requested true utterance batch")
                record = {
                    "index": len(audit["batches"]), "batch_size": len(group),
                    "target_batch_size": current_batch_size,
                    "original_indices": original_indices,
                    "input_seconds": [len(audio) / 16000 for audio in audios],
                    "output_count": len(outputs), "duration": elapsed,
                    "encoder_batch_sizes": encoder_batches,
                }
                record["estimated_padded_seconds"] = max(record["input_seconds"]) * len(group)
                audit["estimated_padded_seconds"] += record["estimated_padded_seconds"]
                audit["batch_sizes"].append(len(group))
                audit["batches"].append(record)
                started = perf_counter()
                for original_index, span, output in zip(original_indices, group, outputs):
                    if raw_output:
                        raw_output.write(json.dumps(
                            {"interval_index": original_index, "span_ms": span, "output": output},
                            ensure_ascii=True,
                        ) + "\n")
                        raw_output.flush()
                    segments_by_interval[original_index] = timestamp_segments(
                        output, span[0], span[1] - span[0],
                    )
                audit["stage_seconds"]["validation"] += perf_counter() - started
                if progress:
                    progress(.2 + .78 * (index + len(group)) / max(1, len(intervals)),
                             f"Paraformer {model.device.upper()}: "
                             f"{index + len(group)}/{len(intervals)} speech segments")
                del audios, outputs
                index += len(group)
        # Recognition order is independent of the original subtitle timeline.
        started = perf_counter()
        segments = [
            replace(segment, id=index)
            for index, segment in enumerate(
                (segment for group in segments_by_interval for segment in group), 1,
            )
        ]
        audit["stage_seconds"]["validation"] += perf_counter() - started
        if any(segment.start_ms < 0 or segment.end_ms > duration_ms + 1 for segment in segments):
            raise ValueError("Subtitle timestamp outside the original video timeline")
        return segments, duration_ms
