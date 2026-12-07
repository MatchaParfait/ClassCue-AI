"""Coordinate slide extraction and publish results to the local video library.
编排 PPT 提取流程，并将结果保存到本地视频库。
"""

from __future__ import annotations

from dataclasses import replace
from functools import partial
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from typing import Callable

from classcue.storage import directories as asr_storage
from classcue.video_processing.control import ProcessingCancelled

from . import extractor, models, rules, runtime
from .models import (
    DEFAULT_MIN_STABLE_SECONDS, ProgressCallback, SlideDraft, SlideExtractionResult, SlideRoi, SlideSelection,
    check_stop, valid_min_stable_seconds,
)


def _slide_row_payload(result: SlideExtractionResult, slide: SlideDraft, image_path: str) -> dict:
    return {
        "start_ms": slide.start_ms, "end_ms": slide.end_ms,
        "representative_ms": slide.representative_ms,
        "visible_from_ms": slide.visible_from_ms, "visible_until_ms": slide.visible_until_ms,
        "page_start_ms": slide.page_start_ms, "page_end_ms": slide.page_end_ms,
        "image_path": image_path, "image_hash": slide.image_hash,
        "duration_ms": slide.duration_ms, "retention_class": slide.retention_class,
        "confidence": slide.confidence,
        "is_llm_preferred": slide.is_llm_preferred,
        "information_score": slide.information_score,
        "roi_json": json.dumps(result.roi.as_dict(), sort_keys=True),
        "ignore_regions_json": json.dumps([r.as_dict() for r in result.ignore_regions], sort_keys=True),
        "extraction_version": result.extraction_version, "cache_identity": result.cache_identity,
    }


def _parameters(min_stable_seconds: int) -> dict:
    return {
        **rules.extraction_parameters(),
        "SAMPLE_INTERVAL_MS": extractor.SAMPLE_INTERVAL_MS,
        "MIN_STABLE_SECONDS": min_stable_seconds,
        "MAX_IMAGE_EDGE": extractor.MAX_IMAGE_EDGE,
        "SLIDE_EXTRACTION_VERSION": models.SLIDE_EXTRACTION_VERSION,
    }


def extraction_identity(
    source_content_hash: str, width: int, height: int, duration_ms: int, roi: SlideRoi,
    *, ignore_regions: tuple[SlideRoi, ...] = (), source_stat: tuple[int, int] = (0, 0),
    min_stable_seconds: int = DEFAULT_MIN_STABLE_SECONDS,
) -> str:
    payload = dict(content_hash=source_content_hash, width=width, height=height,
                   duration_ms=duration_ms, roi=roi.as_dict(),
                   ignore_regions=[r.as_dict() for r in ignore_regions],
                   source_stat=source_stat, parameters=_parameters(min_stable_seconds))
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _cached_rows(rows, slide_root: Path, identity: str) -> bool:
    return bool(rows) and all(
        row["cache_identity"] == identity and (slide_root / row["image_path"]).is_file()
        for row in rows
    )


def _extraction_input(video, roi, ignore_regions, min_stable_seconds):
    if video is None:
        raise ValueError("视频记录不存在")
    source = Path(str(video["video_path"])).expanduser().resolve()
    if not source.is_file():
        raise ValueError("原视频已被移动或删除")
    width, height, duration, region, ignored = extractor.video_metadata(source, roi, ignore_regions)
    stat = source.stat()
    identity = extraction_identity(
        str(video["content_hash"]), width, height, duration, region,
        ignore_regions=ignored, source_stat=(stat.st_size, stat.st_mtime_ns),
        min_stable_seconds=min_stable_seconds,
    )
    return source, duration, region, ignored, stat, identity


def has_cached_slides(store, video_id, slide_root, selection) -> bool:
    """Check the same publication and settings that the extractor can reuse."""
    rows = store.list_slides(video_id, include_auxiliary=True)
    if not rows or not all((slide_root / row["image_path"]).is_file() for row in rows):
        return False
    try:
        roi = json.loads(rows[0]["roi_json"] or "{}")
        ignore_regions = json.loads(rows[0]["ignore_regions_json"] or "[]")
        *_, identity = _extraction_input(
            store.get_video(video_id), SlideRoi(**roi) if roi else None,
            tuple(SlideRoi(**region) for region in ignore_regions), selection.min_stable_seconds,
        )
        return _cached_rows(rows, slide_root, identity)
    except (OSError, ValueError, TypeError):
        return False


def extract_and_store_slides(
    store, video_id: int, slide_root: Path, *, roi: SlideRoi | None = None,
    ignore_regions: tuple[SlideRoi, ...] = (), force: bool = False,
    progress: ProgressCallback | None = None, should_stop: Callable[[], bool] | None = None,
    backend: str | None = None, min_stable_seconds: int | None = None,
) -> dict:
    if backend is None or min_stable_seconds is None:
        selection = runtime.load_selection()
        if backend is None:
            backend = selection.backend
        if min_stable_seconds is None:
            min_stable_seconds = selection.min_stable_seconds
    if backend not in {"auto", "cpu", "cuda"}:
        raise ValueError("无效的 PPT 处理设备")
    if not valid_min_stable_seconds(min_stable_seconds):
        raise ValueError("PPT 最短稳定时长只能为 2、3 或 4 秒")
    video = store.get_video(video_id)
    source, duration, region, ignored, stat, identity = _extraction_input(
        video, roi, ignore_regions, min_stable_seconds,
    )
    source_hash = str(video["content_hash"])
    old_rows = store.list_slides(video_id, include_auxiliary=True)
    if not force and _cached_rows(old_rows, slide_root, identity):
        return dict(status="cached", slides=old_rows, count=len(old_rows))

    # Each generation owns its files, so a failed replacement cannot damage the published one.
    target = slide_root / source_hash
    target.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="generation-", dir=target))
    published = False
    try:
        result = runtime.extract_with_backend(
            source, staging, source_hash, duration_ms=duration, backend=backend,
            min_stable_seconds=min_stable_seconds,
            roi=region, ignore_regions=ignored, progress=progress, should_stop=should_stop,
        )
        check_stop(should_stop)
        if not result.slides:
            raise ValueError(f"未找到持续至少 {min_stable_seconds} 秒的稳定 PPT 画面，已有截图未替换")
        after = source.stat()
        if (after.st_size, after.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
            raise ValueError("视频文件在提取过程中发生变化，请重试")
        result.cache_identity = identity
        rows = [_slide_row_payload(result, slide, slide.image_path.relative_to(slide_root).as_posix())
                for slide in result.slides]
        if progress:
            progress(0.99, "正在发布 PPT 图片和时间范围", "saving")
        check_stop(should_stop)
        stored = store.replace_video_slides(video_id, rows)
        published = True
        new_paths = {row["image_path"] for row in rows}
        for raw in {row["image_path"] for row in old_rows} - new_paths:
            path = (slide_root / raw).resolve()
            if path.is_relative_to(slide_root.resolve()):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
        message = f"PPT 提取完成（{result.backend.upper()}），保留 {len(rows)} 张代表截图"
        if progress:
            try:
                progress(1.0, message, "completed")
            except ProcessingCancelled:
                # Publication has committed; cancellation can no longer undo it.
                pass
        return dict(status="completed", slides=stored, count=len(stored), committed=True,
                    backend=result.backend, message=message)
    finally:
        if not published:
            shutil.rmtree(staging, ignore_errors=True)

def prepare_extraction(
    store, video_id: int, project_root: Path, data_root: Path, *, roi: SlideRoi | None = None,
    ignore_regions: tuple[SlideRoi, ...] = (), force: bool = False, backend: str | None = None,
    selection: SlideSelection | None = None, invalidate_size_cache: Callable[[], None],
    assign_images: bool = True, check_cuda_on_prepare: bool = True,
):
    """Freeze the device, minimum stable duration, and library for a task."""
    selection = selection or runtime.load_selection(project_root)
    if backend is not None:
        selection = replace(selection, backend=backend)
    if selection.backend == "cuda" and check_cuda_on_prepare:
        runtime.require_cuda()
    slide_root = asr_storage.slide_directory(project_root, data_root)
    return selection, partial(
        _run_extraction, store, video_id, slide_root, roi=roi, ignore_regions=ignore_regions,
        force=force, selection=selection, invalidate_size_cache=invalidate_size_cache, assign_images=assign_images,
    )


def _run_extraction(
    store, video_id: int, slide_root: Path, progress: ProgressCallback, should_stop: Callable[[], bool], *,
    roi: SlideRoi | None, ignore_regions: tuple[SlideRoi, ...], force: bool, selection: SlideSelection,
    invalidate_size_cache: Callable[[], None], assign_images: bool,
) -> dict:
    try:
        result = extract_and_store_slides(
            store, video_id, slide_root, roi=roi, ignore_regions=ignore_regions,
            force=force, progress=progress, should_stop=should_stop, backend=selection.backend,
            min_stable_seconds=selection.min_stable_seconds,
        )
    finally:
        invalidate_size_cache()
    if assign_images:
        from classcue.question_evidence.visuals import assign_after_extraction

        assign_after_extraction(store, video_id, slide_root=slide_root, should_cancel=should_stop)
    return result
