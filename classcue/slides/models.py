"""Values shared by the extractor and its CPU and CUDA execution paths.
定义 PPT 提取器及其 CPU 和 CUDA 执行路径共用的数据类型。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from classcue.video_processing.control import ProcessingCancelled


SLIDE_EXTRACTION_VERSION = "slide-v5-stable-duration"
DEFAULT_MIN_STABLE_SECONDS = 3
ProgressCallback = Callable[[float, str, str | None], None]


def valid_min_stable_seconds(value: object) -> bool:
    return type(value) is int and value in (2, 3, 4)


@dataclass(frozen=True)
class SlideSelection:
    backend: str = "auto"
    min_stable_seconds: int = DEFAULT_MIN_STABLE_SECONDS


@dataclass(frozen=True)
class SlideRoi:
    x: int = 0
    y: int = 0
    width: int | None = None
    height: int | None = None

    def normalize(self, frame_width: int, frame_height: int) -> "SlideRoi":
        x = max(0, min(int(self.x), frame_width - 1))
        y = max(0, min(int(self.y), frame_height - 1))
        width = frame_width - x if self.width is None else int(self.width)
        height = frame_height - y if self.height is None else int(self.height)
        return SlideRoi(x, y, max(1, min(width, frame_width - x)),
                        max(1, min(height, frame_height - y)))

    def as_dict(self) -> dict[str, int]:
        return dict(x=self.x, y=self.y, width=int(self.width or 0), height=int(self.height or 0))


@dataclass
class SlideDraft:
    start_ms: int
    end_ms: int
    representative_ms: int
    image_path: Path
    image_hash: str
    duration_ms: int
    retention_class: str
    confidence: float
    roi: SlideRoi
    visible_from_ms: int
    visible_until_ms: int
    page_start_ms: int
    page_end_ms: int
    is_llm_preferred: bool
    information_score: float


@dataclass
class SlideExtractionResult:
    source_content_hash: str
    duration_ms: int
    roi: SlideRoi
    slides: list[SlideDraft]
    ignore_regions: tuple[SlideRoi, ...] = ()
    cache_identity: str = ""
    extraction_version: str = SLIDE_EXTRACTION_VERSION
    backend: str = "cpu"


@dataclass
class SlideCandidate:
    start_ms: int
    visible_from_ms: int
    visible_until_ms: int
    representative_ms: int
    feature: dict
    path: Path
    image_hash: str
    information_score: float


def check_stop(should_stop: Callable[[], bool] | None) -> None:
    if should_stop and should_stop():
        raise ProcessingCancelled("用户已请求停止 PPT 提取")
