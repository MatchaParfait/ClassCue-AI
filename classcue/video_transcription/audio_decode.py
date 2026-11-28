"""Decode ASR audio while preserving the source media timeline.

为 ASR 解码音频并保留原媒体时间轴。
"""

from pathlib import Path
from typing import Callable


def decode_audio(path: str | Path):
    """Decode to mono 16 kHz with PyAV, preserving silence on the original timeline."""
    import av
    import numpy as np

    arrays = []
    written = 0
    with av.open(str(path)) as container:
        if not container.streams.audio:
            raise ValueError("文件没有音频轨道。")
        origin = (container.start_time or 0) / av.time_base
        resampler = av.AudioResampler(format="fltp", layout="mono", rate=16000)

        def append_frame(converted) -> None:
            nonlocal written
            samples = converted.to_ndarray().reshape(-1)
            position = written
            if converted.pts is not None and converted.time_base is not None:
                position = round((float(converted.pts * converted.time_base) - origin) * 16000)
            if position > written:
                arrays.append(np.zeros(position - written, dtype=np.float32))
                written = position
            if position < written:
                samples = samples[written - position:]
            if len(samples):
                arrays.append(samples)
                written += len(samples)

        for frame in container.decode(audio=0):
            for converted in resampler.resample(frame):
                append_frame(converted)
        for converted in resampler.resample(None):
            append_frame(converted)
    if not arrays:
        raise ValueError("音频轨道为空。")
    return np.concatenate(arrays).astype(np.float32, copy=False)


def stream_decode_audio_to_wav(
    path: str | Path,
    output_path: str | Path,
    progress: Callable[[float, str], None] | None = None,
    *,
    should_stop: Callable[[], bool] | None = None,
) -> int:
    """Stream audio into a 16-bit WAV on the original timeline.

    Unlike ``decode_audio`` this never retains the complete resampled signal in
    a NumPy array. PTS gaps are written as bounded zero chunks so long videos
    do not create a second full-size buffer before VAD starts.
    """
    import av
    import numpy as np
    import wave
    import logging
    import math
    from classcue.video_processing.control import ProcessingCancelled

    def check_stop():
        if should_stop and should_stop():
            raise ProcessingCancelled("用户已请求停止处理")

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    emitted = False
    last_reported = -1.0
    corrupt_packets = 0
    corrupt_seconds = 0.0
    consecutive_seconds = 0.0
    damaged_until = None
    last_frame_end = None
    with av.open(str(path)) as container:
        if not container.streams.audio:
            raise ValueError("文件没有音频轨道。")
        origin = (container.start_time or 0) / av.time_base
        source_duration = (getattr(container, "duration", None) or 0) / av.time_base
        resampler = av.AudioResampler(format="fltp", layout="mono", rate=16000)
        with wave.open(str(output_path), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16000)

            def write_silence(count: int) -> None:
                chunk_samples = 4 * 16000
                zero_chunk = np.zeros(chunk_samples, dtype="<i2").tobytes()
                remaining = count
                while remaining:
                    check_stop()
                    size = min(remaining, chunk_samples)
                    output.writeframes(zero_chunk[:size * 2])
                    remaining -= size

            def append_frame(converted) -> None:
                nonlocal written, emitted, last_reported
                samples = converted.to_ndarray().reshape(-1).astype(np.float32, copy=False)
                position = written
                if converted.pts is not None and converted.time_base is not None:
                    position = round(
                        (float(converted.pts * converted.time_base) - origin) * 16000
                    )
                if position > written:
                    write_silence(position - written)
                    written = position
                if position < written:
                    samples = samples[written - position:]
                if len(samples):
                    pcm = np.clip(np.rint(samples * 32768), -32768, 32767).astype("<i2")
                    output.writeframes(pcm.tobytes())
                    written += len(samples)
                    emitted = True

                if progress and source_duration > 0 and converted.pts is not None:
                    current = max(0.0, float(converted.pts * converted.time_base) - origin)
                    fraction = min(1.0, current / source_duration)
                    if fraction - last_reported >= 0.02:
                        last_reported = fraction
                        progress(0.02 + fraction * 0.02, "正在流式准备音频")

            # Decode packets separately: container.decode() abandons its
            # generator on a single corrupt AAC packet, losing the entire
            # remaining lesson. Only small, timestamped losses are recoverable.
            for packet in container.demux(audio=0):
                check_stop()
                try:
                    frames = packet.decode()
                except av.error.InvalidDataError as exc:
                    if packet.pts is None or packet.time_base is None or not packet.duration:
                        raise ValueError("音频数据损坏且缺少时间戳，无法保留原视频时间轴。") from exc
                    start = float(packet.pts * packet.time_base) - origin
                    duration = float(packet.duration * packet.time_base)
                    corrupt_packets += 1
                    corrupt_seconds += duration
                    consecutive_seconds += duration
                    if (not math.isfinite(start) or not math.isfinite(duration)
                            or duration <= 0 or consecutive_seconds > .25
                            or corrupt_seconds > 1 or corrupt_packets > 50
                            or (source_duration > 0 and corrupt_seconds > source_duration * .01)):
                        raise ValueError("音频损坏范围过大，无法可靠转写，请重新导出或更换视频。") from exc
                    damaged_until = max(damaged_until or 0, start + duration)
                    # Drain preceding samples before resetting. Keeping the
                    # original PTS leaves silence at the damaged packet instead
                    # of shifting every later subtitle earlier.
                    for converted in resampler.resample(None):
                        append_frame(converted)
                    resampler = av.AudioResampler(format="fltp", layout="mono", rate=16000)
                    continue
                for frame in frames:
                    check_stop()
                    timestamp = (float(frame.pts * frame.time_base) - origin
                                 if frame.pts is not None and frame.time_base is not None else None)
                    if damaged_until is not None:
                        gap = timestamp - (last_frame_end or 0) if timestamp is not None else None
                        if gap is None or not math.isfinite(gap) or gap > .25 + 1 / 16000:
                            raise ValueError("损坏音频之后的时间轴不完整，无法可靠恢复字幕定位。")
                        damaged_until = None
                        consecutive_seconds = 0
                    if timestamp is not None:
                        last_frame_end = timestamp + frame.samples / frame.sample_rate
                    for converted in resampler.resample(frame):
                        append_frame(converted)
            for converted in resampler.resample(None):
                append_frame(converted)
            if damaged_until is not None and emitted:
                missing = max(0, round(damaged_until * 16000) - written)
                if missing > round(.25 * 16000):
                    raise ValueError("音频结尾损坏范围过大，无法可靠恢复。")
                write_silence(missing)
                written += missing
    if not emitted:
        raise ValueError("音频轨道为空。")
    if corrupt_packets:
        logging.getLogger(__name__).warning(
            "Recovered %d corrupt audio packets (%.3fs); original PTS preserved",
            corrupt_packets, corrupt_seconds,
        )
        if progress:
            progress(.04, f"已恢复 {corrupt_packets} 处局部音频损坏，保留原始时间轴")
    return round(written / 16000 * 1000)
