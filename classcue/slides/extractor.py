"""Decode video frames and write the selected slide images to a generation directory.
解码视频画面，并将选中的 PPT 截图写入本次提取的目录。
"""

from __future__ import annotations

from fractions import Fraction
import hashlib
import os
from pathlib import Path
import time

import numpy as np

from . import rules
from .features import FeatureStore, feature_bytes
from .models import (
    DEFAULT_MIN_STABLE_SECONDS, ProgressCallback, SlideCandidate, SlideDraft, SlideExtractionResult, SlideRoi,
    check_stop, valid_min_stable_seconds,
)


SAMPLE_INTERVAL_MS = 1000
MAX_IMAGE_EDGE = 2560
DEFAULT_CANDIDATE_FEATURE_BUDGET_BYTES = 960 * 2**20


def video_metadata(source: Path, roi: SlideRoi | None, ignore_regions: tuple[SlideRoi, ...]):
    import av

    with av.open(str(source)) as container:
        stream = next(iter(container.streams.video), None)
        if stream is None or not stream.width or not stream.height:
            raise ValueError("文件没有可读取的视频画面")
        width, height = int(stream.width), int(stream.height)
        duration = (round(container.duration / av.time_base * 1000)
                    if container.duration is not None else
                    round(stream.duration * stream.time_base * 1000)
                    if stream.duration is not None and stream.time_base is not None else 0)
    regions = tuple(sorted((r.normalize(width, height) for r in ignore_regions),
                           key=lambda r: (r.x, r.y, r.width, r.height)))
    return width, height, duration, (roi or SlideRoi()).normalize(width, height), regions


def _frame_time_ms(frame, stream, fallback_ms: int) -> int:
    if frame.time is not None:
        return max(0, round(float(frame.time) * 1000))
    if frame.pts is not None and stream.time_base is not None:
        return max(0, round(float(frame.pts * stream.time_base) * 1000))
    return fallback_ms


def _encode_jpeg(rgb: np.ndarray) -> bytes:
    import av

    height, width = rgb.shape[:2]
    scale = min(1.0, MAX_IMAGE_EDGE / max(width, height))
    image = av.VideoFrame.from_ndarray(rgb, format="rgb24")
    if scale < 1:
        image = image.reformat(width=max(1, round(width * scale)), height=max(1, round(height * scale)))
    image = image.reformat(format="yuvj444p")
    image.pts, image.time_base = 0, Fraction(1, 25)
    encoder = av.CodecContext.create("mjpeg", "w")
    encoder.width, encoder.height, encoder.pix_fmt = image.width, image.height, "yuvj444p"
    encoder.qmin = encoder.qmax = 2
    encoder.time_base = Fraction(1, 25)
    return b"".join(bytes(packet) for packet in [*encoder.encode(image), *encoder.encode(None)])


class _PageCollector:
    def __init__(self, directory: Path, roi: SlideRoi, ignored: tuple[SlideRoi, ...], *,
                 compare=None, should_stop=None, on_select=None,
                 feature_budget_bytes=DEFAULT_CANDIDATE_FEATURE_BUDGET_BYTES):
        self.directory, self.roi, self.ignored = directory, roi, ignored
        self.candidates: list[SlideCandidate] = []
        self.slides: list[SlideDraft] = []
        self.page_start = 0
        self.previous: dict | None = None
        self.published_paths: set[Path] = set()
        self.compare = compare
        self.feature_store = None
        self.feature_budget_bytes = feature_budget_bytes
        self.candidate_feature_bytes = 0
        self.should_stop = should_stop
        self.on_select = on_select

    def _reset_page(self):
        self.candidates.clear()
        self.previous = None
        self.candidate_feature_bytes = 0
        if self.feature_store is not None:
            self.feature_store.close()
            self.feature_store = None

    def close(self):
        self._reset_page()

    def _retain_feature(self, feature):
        if self.feature_store is None:
            size = feature_bytes(feature)
            if self.candidate_feature_bytes + size <= self.feature_budget_bytes:
                self.candidate_feature_bytes += size
                return feature
            self.feature_store = FeatureStore(
                self.directory, memory_budget_bytes=self.feature_budget_bytes)
            # Move the existing arrays into the scratch cache without copying
            # them, checking for cancellation between file writes.
            for candidate in self.candidates:
                check_stop(self.should_stop)
                candidate.feature = self.feature_store.store(candidate.feature)
            self.candidate_feature_bytes = 0
        check_stop(self.should_stop)
        return self.feature_store.store(feature)

    def accept(self, start: int, end: int, representative: int, rgb: np.ndarray) -> None:
        check_stop(self.should_stop)
        feature = rules.frame_feature(rgb, self.roi, self.ignored, rules.REFINE_WIDTH)
        if self.previous is not None and not rules.same_page(self.previous, feature, compare=self.compare):
            self.flush(start)
        self.previous = feature
        if not self.candidates:
            self.page_start = start
        encoded = _encode_jpeg(rgb)
        image_hash = hashlib.sha256(encoded).hexdigest()
        path = self.directory / f"{image_hash}.jpg"
        if not path.exists():
            temporary = path.with_suffix(".tmp")
            temporary.write_bytes(encoded)
            temporary.replace(path)
        if self.candidates and self.candidates[-1].image_hash == image_hash:
            # A short overlay or cursor excursion can return to the exact same
            # stable image; keep one detailed state instead of duplicating it.
            self.candidates[-1].visible_until_ms = end
            return
        score = rules.information_score(feature)
        stored_feature = self._retain_feature(feature)
        self.candidates.append(SlideCandidate(
            start, start, end, representative, stored_feature, path, image_hash, score))

    def flush(self, end: int) -> None:
        if not self.candidates:
            return
        if self.on_select:
            self.on_select(end)
        primary = end - self.page_start >= rules.PRIMARY_MIN_DURATION_MS
        preferred = rules.preferred_candidates(self.candidates, should_stop=self.should_stop)
        for index, candidate in enumerate(self.candidates):
            stop = self.candidates[index + 1].start_ms if index + 1 < len(self.candidates) else end
            is_preferred = index in preferred
            self.slides.append(SlideDraft(
                start_ms=candidate.start_ms, end_ms=stop,
                representative_ms=candidate.representative_ms, image_path=candidate.path,
                image_hash=candidate.image_hash, duration_ms=stop - candidate.start_ms,
                retention_class=("primary" if primary else "auxiliary") if is_preferred else "animation",
                confidence=(0.9 if primary else 0.7) if is_preferred else 0.65, roi=self.roi,
                visible_from_ms=candidate.visible_from_ms,
                visible_until_ms=min(candidate.visible_until_ms, stop),
                page_start_ms=self.page_start, page_end_ms=end,
                is_llm_preferred=is_preferred,
                information_score=candidate.information_score,
            ))
            self.published_paths.add(candidate.path)
        self._reset_page()


def _sample_frames(source, region, ignored, clock, should_stop, prefetch):
    import av
    from av.video.reformatter import VideoReformatter
    from queue import Empty, Full, Queue
    from threading import Event, Thread

    stopped = Event()

    def cancelled():
        return stopped.is_set() or bool(should_stop and should_stop())

    def prepare():
        next_ms = 0
        with av.open(str(source)) as container:
            stream = container.streams.video[0]
            stream.thread_type = "AUTO"
            stream.codec_context.thread_count = min(8, os.cpu_count() or 1)
            reformatter = VideoReformatter()
            frame = None
            previous_ms = 0
            for frame in container.decode(stream):
                check_stop(cancelled)
                timestamp = _frame_time_ms(frame, stream, clock["last_ms"] + 1)
                previous_ms, clock["last_ms"] = clock["last_ms"], timestamp
                if timestamp < next_ms:
                    continue
                # A late frame fills the current slot without shifting later slots.
                next_ms = (timestamp // SAMPLE_INTERVAL_MS + 1) * SAMPLE_INTERVAL_MS
                rgb = reformatter.reformat(frame, format="rgb24").to_ndarray()
                rgb = np.ascontiguousarray(rgb[region.y:region.y + int(region.height),
                                               region.x:region.x + int(region.width)])
                yield timestamp, rgb, rules.frame_feature(rgb, region, ignored, rules.FEATURE_WIDTH, include_edges=False)
            if frame is not None:
                # The container duration can include an audio-only tail.
                # Finish at the last video frame's display end instead.
                frame_duration = (round(frame.duration * frame.time_base * 1000)
                                  if frame.duration and frame.time_base else clock["last_ms"] - previous_ms)
                clock["end_ms"] = clock["last_ms"] + max(1, frame_duration)

    if not prefetch:
        yield from prepare()
        return
    queue = Queue(maxsize=2)

    def put(value):
        while not cancelled():
            try:
                queue.put(value, timeout=0.1)
                return
            except Full:
                pass

    def produce():
        try:
            for value in prepare():
                put(("frame", value))
        except BaseException as error:
            put(("error", error))
        finally:
            put(("done", None))

    thread = Thread(target=produce, name="slide-decode", daemon=True)
    thread.start()
    try:
        while True:
            check_stop(should_stop)
            try:
                kind, value = queue.get(timeout=0.1)
            except Empty:
                continue
            if kind == "done":
                break
            if kind == "error":
                raise value
            yield value
    finally:
        stopped.set()
        thread.join(timeout=2)


def extract_slides(
    source: Path, staging_directory: Path, source_content_hash: str, *,
    roi: SlideRoi | None = None, ignore_regions: tuple[SlideRoi, ...] = (),
    progress: ProgressCallback | None = None, should_stop: Callable[[], bool] | None = None,
    min_stable_seconds: int = DEFAULT_MIN_STABLE_SECONDS,
    compare=None, prefetch: bool = False,
) -> SlideExtractionResult:
    if not valid_min_stable_seconds(min_stable_seconds):
        raise ValueError("PPT 最短稳定时长只能为 2、3 或 4 秒")
    min_stable_ms = min_stable_seconds * 1000
    source = source.expanduser().resolve()
    staging_directory.mkdir(parents=True, exist_ok=True)
    _, _, duration, region, ignored = video_metadata(source, roi, ignore_regions)
    compare = compare or rules.CpuDifference()
    collector = _PageCollector(
        staging_directory, region, ignored, compare=compare, should_stop=should_stop,
        on_select=(lambda end: progress(min(.98, end / duration), "正在精选 PPT 页面", "selecting"))
        if progress and duration else None,
    )
    anchor = None
    anchor_rgb = None
    refined_anchor = None
    run_start = 0
    clock = {"last_ms": 0, "end_ms": 0}
    last_progress = -float("inf")
    tail_rgb = latest_rgb = None
    tail_ms = latest_ms = 0

    def finish_run(end: int) -> None:
        if latest_rgb is not None and end - run_start >= min_stable_ms:
            collector.accept(run_start, end, tail_ms, tail_rgb)

    samples = _sample_frames(source, region, ignored, clock, should_stop, prefetch)
    try:
        for timestamp, rgb, feature in samples:
            check_stop(should_stop)
            change = rules.detect_difference(anchor, feature, compare) if anchor is not None else None
            if change and rules.needs_refined_comparison(change):
                if refined_anchor is None:
                    refined_anchor = rules.frame_feature(anchor_rgb, region, ignored, rules.REFINE_WIDTH, include_edges=False)
                change = rules.detect_difference(
                    refined_anchor, rules.frame_feature(rgb, region, ignored, rules.REFINE_WIDTH, include_edges=False),
                    compare,
                )
            if anchor is None or change["changed"]:
                finish_run(timestamp)
                anchor, run_start = feature, timestamp
                anchor_rgb, refined_anchor = rgb, None
                tail_rgb, tail_ms = rgb, timestamp
            elif latest_rgb is not None and timestamp - latest_ms >= rules.REPRESENTATIVE_TAIL_MS:
                tail_rgb, tail_ms = latest_rgb, latest_ms
            latest_rgb, latest_ms = rgb, timestamp
            now = time.monotonic()
            if progress and duration and now - last_progress >= 0.5:
                last_progress = now
                progress(min(0.98, timestamp / duration),
                         f"正在筛选完整 PPT 画面（已读取 {timestamp // 1000} 秒）", "detecting")
        check_stop(should_stop)
        end = clock["end_ms"]
        finish_run(end)
        collector.flush(end)
        used = {slide.image_path for slide in collector.slides}
        for path in staging_directory.glob("*.jpg"):
            if path not in used:
                path.unlink()
        return SlideExtractionResult(source_content_hash, end, region, collector.slides, ignored)
    finally:
        try:
            samples.close()
        finally:
            try:
                collector.close()
            except OSError:
                # A successful flush has already cleaned its scratch files.
                # Preserve the failure or cancellation so the caller discards the generation.
                pass
