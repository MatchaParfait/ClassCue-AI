"""Exact inclusive filtering of platform metrics; missing values remain unknown."""

from __future__ import annotations

import re
from dataclasses import dataclass


def integer_metric(value) -> int | None:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value.strip()):
        return int(value)
    return None


def duration_seconds(value) -> int | None:
    seconds = integer_metric(value)
    if seconds is not None:
        return seconds
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,6}:\d{2}(?::\d{2})?", value.strip()):
        return None
    parts = [int(part) for part in value.split(":")]
    if parts[-1] >= 60 or len(parts) == 3 and parts[-2] >= 60:
        return None
    result = 0
    for part in parts:
        result = result * 60 + part
    return result


@dataclass(frozen=True)
class VideoFilters:
    min_duration_seconds: int | None = None
    max_duration_seconds: int | None = None
    min_views: int | None = None
    max_views: int | None = None

    def __post_init__(self):
        for lower, upper, name in (
            (self.min_duration_seconds, self.max_duration_seconds, "视频时长"),
            (self.min_views, self.max_views, "播放量"),
        ):
            if any(value is not None and (type(value) is not int or value < 0) for value in (lower, upper)):
                raise ValueError(f"{name}上下限必须是非负整数")
            if lower is not None and upper is not None and lower > upper:
                raise ValueError(f"{name}下限不能大于上限")

    def match(self, video: dict) -> str:
        for key, lower, upper in (
            ("duration_seconds", self.min_duration_seconds, self.max_duration_seconds),
            ("views", self.min_views, self.max_views),
        ):
            if lower is None and upper is None:
                continue
            value = integer_metric(video.get(key))
            if value is None:
                return "missing_metrics"
            if lower is not None and value < lower or upper is not None and value > upper:
                return "outside_range"
        return "matched"

    def as_dict(self) -> dict:
        return {**self.__dict__, "bounds": "inclusive", "scope": "scanned_candidates"}
