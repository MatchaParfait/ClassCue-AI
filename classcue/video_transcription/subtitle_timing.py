"""Build and validate subtitle cues from native word timestamps.

根据模型原生字词时间戳生成并校验字幕段。
"""

import math
import re
import unicodedata

from classcue.core import TranscriptSegment


class QwenAlignmentError(ValueError):
    """Numerical alignment failure with transcript-free diagnostic context."""

    def __init__(self, reason, index, start, end, previous_start, duration):
        self.details = {
            "reason": reason, "word_index": index, "start": start, "end": end,
            "previous_start": previous_start, "duration_seconds": duration,
        }
        super().__init__(
            "Qwen 时间对齐超出音频范围或顺序错误。"
            f" reason={reason}, word_index={index}, start={start}, end={end},"
            f" previous_start={previous_start}, duration_seconds={duration}"
        )


def aligned_segments(
    text: str,
    items: list,
    offset_seconds: float,
    duration_seconds: float,
    first_id: int = 1,
) -> list[TranscriptSegment]:
    """Keep original punctuation while grouping aligned characters into readable cues."""
    if not text.strip():
        return []
    if not items:
        raise ValueError("Qwen 返回了文本但没有时间对齐结果，不能生成可靠字幕。")
    # The aligner drops internal punctuation (e.g. "1,234" -> "1234").
    # Map its normalized tokens back to the original text instead of losing punctuation.
    text_positions = [
        index for index, character in enumerate(text)
        if character == "'" or unicodedata.category(character)[0] in {"L", "N"}
    ]
    normalized = "".join(text[index] for index in text_positions)
    matched = []
    cursor = 0
    previous_start = 0.0
    for index, item in enumerate(items):
        token = item.text.strip()
        start, end = float(item.start_time), float(item.end_time)
        if not token or not math.isfinite(start) or not math.isfinite(end):
            raise ValueError("Qwen 时间对齐包含无效字词或时间。")
        if start < -0.05 or end < start or start < previous_start - 0.05:
            raise QwenAlignmentError("order", index, start, end, previous_start, duration_seconds)
        if end > duration_seconds + 0.25:
            raise QwenAlignmentError("audio_end", index, start, end, previous_start, duration_seconds)
        if not normalized.startswith(token, cursor):
            raise ValueError("Qwen 时间对齐字词与转写文本不一致。")
        position = text_positions[cursor]
        matched.append((position, token, min(duration_seconds, max(0.0, start)),
                        min(duration_seconds, max(0.0, end))))
        cursor += len(token)
        previous_start = start
    if cursor != len(normalized):
        raise ValueError("Qwen 时间对齐未覆盖完整转写文本。")

    result: list[TranscriptSegment] = []
    fragments: list[str] = []
    words: list[dict] = []
    cue_start = cue_end = 0.0

    def finish() -> None:
        nonlocal fragments, words
        if not words:
            return
        start_ms = round((offset_seconds + cue_start) * 1000)
        end_ms = max(start_ms + 1, round((offset_seconds + cue_end) * 1000))
        result.append(TranscriptSegment(
            first_id + len(result), start_ms, end_ms, "".join(fragments).strip(), words
        ))
        fragments, words = [], []

    for index, (position, token, start, end) in enumerate(matched):
        next_position = matched[index + 1][0] if index + 1 < len(matched) else len(text)
        fragment = text[0 if index == 0 else position:next_position]
        if words and (start - cue_end >= 1.2 or end - cue_start > 15 or sum(map(len, fragments)) >= 80):
            finish()
        if not words:
            cue_start = start
        cue_end = max(cue_end if words else end, end)
        fragments.append(fragment)
        words.append({"word": token, "start": round(offset_seconds + start, 3),
                      "end": round(offset_seconds + end, 3), "probability": None})
        if re.search(r"[。！？.!?；;\n]\s*$", fragment):
            finish()
    finish()
    return result


def validate_segments(segments, duration_ms, lower_ms=0):
    previous = lower_ms - 1
    for segment in segments:
        if (not isinstance(segment.text, str) or not math.isfinite(segment.start_ms)
                or not math.isfinite(segment.end_ms) or segment.start_ms < lower_ms - 1
                or segment.end_ms < segment.start_ms or segment.end_ms > duration_ms + 1
                or segment.start_ms < previous):
            raise ValueError("Invalid subtitle timestamps")
        previous = segment.start_ms
        word_previous = lower_ms / 1000 - .001
        for word in segment.words or []:
            start, end = float(word["start"]), float(word["end"])
            if (not math.isfinite(start) or not math.isfinite(end) or start < word_previous
                    or end < start or start < segment.start_ms / 1000 - .002
                    or end > segment.end_ms / 1000 + .002):
                raise ValueError("Invalid word timestamps")
            word_previous = start
