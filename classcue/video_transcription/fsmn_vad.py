"""Run and validate the offline FSMN speech detector.

运行离线 FSMN-VAD 并校验原时间轴上的语音区间。
"""

from pathlib import Path
import wave


VAD_MAX_SEGMENT_MS = 30000
VAD_END_SILENCE_MS = 800


def detect_speech(
    vad, wav_path: Path, progress=None, *, batch_size: int = 1,
) -> list[tuple[int, int]]:
    """Return complete official offline VAD intervals on the original timeline."""
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError("batch_size must be a positive integer")
    with wave.open(str(wav_path), "rb") as source:
        if (source.getframerate() != 16000 or source.getnchannels() != 1
                or source.getsampwidth() != 2 or not source.getnframes()):
            raise ValueError("Offline FSMN-VAD requires nonempty mono 16 kHz PCM16 audio")
        duration_ms = round(source.getnframes() * 1000 / 16000)
    if progress:
        progress(.04, f"FSMN-VAD detecting full offline file; requested BS={batch_size}")
    outputs = vad.generate(
        input=str(wav_path), is_final=True, is_streaming_input=False,
        chunk_size=60000, batch_size=batch_size, fs=16000, dynamic_silence=False,
        max_end_silence_time=VAD_END_SILENCE_MS,
    )
    if len(outputs) != 1:
        raise ValueError("Unexpected FSMN-VAD output count")
    intervals = outputs[0].get("value", [])
    if not isinstance(intervals, list):
        raise ValueError("Invalid offline FSMN-VAD intervals")
    for pair in intervals:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("Invalid FSMN-VAD interval")
        if any(isinstance(value, bool) or not isinstance(value, int) for value in pair):
            raise ValueError("Offline FSMN-VAD must return complete integer intervals")
    result = validate_intervals(intervals, duration_ms)
    if progress:
        progress(.20, f"FSMN-VAD offline: {len(result)} complete speech segments")
    return result


def validate_intervals(intervals, duration_ms: int) -> list[tuple[int, int]]:
    previous_end = 0
    result = []
    for start, end in intervals:
        if start < previous_end or end <= start or start < 0 or end > duration_ms + 30:
            raise ValueError("FSMN-VAD interval outside the original audio timeline")
        end = min(duration_ms, end)
        if end - start > 31000:
            raise ValueError("FSMN-VAD interval exceeds the bounded ASR segment duration")
        result.append((start, end))
        previous_end = end
    return result


def ordered_interval_indices(intervals, batch_order: str = "length") -> list[int]:
    if batch_order not in ("length", "time"):
        raise ValueError("batch_order must be length or time")
    indices = list(range(len(intervals)))
    if batch_order == "length":
        indices.sort(key=lambda index: intervals[index][1] - intervals[index][0])
    return indices


def validate_funasr_component(directory: str | Path, kind: str, required: list[str]) -> tuple[Path, dict]:
    import yaml

    path = Path(directory).resolve()
    for name in required:
        if not (path / name).is_file() or not (path / name).stat().st_size:
            raise ValueError(f"Paraformer local {kind} is incomplete: {path / name}")
    config = yaml.safe_load((path / "config.yaml").read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError(f"Invalid Paraformer local {kind} configuration")
    return path, config


def validate_vad_component(directory: str | Path) -> Path:
    path, config = validate_funasr_component(
        directory, "vad", ["model.pt", "config.yaml", "configuration.json", "am.mvn"],
    )
    if config.get("model") != "FsmnVADStreaming":
        raise ValueError("Paraformer requires the official FSMN-VAD component")
    return path
