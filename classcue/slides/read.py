"""Read saved slide metadata and locate screenshots in the video library.
读取已保存的 PPT 元数据，并定位视频库中的截图。
"""

import base64
from io import BytesIO
import json
from pathlib import Path
from sqlite3 import Row

from classcue.video_store import VideoStore


class InvalidSlideRange(ValueError):
    """The requested start and end times do not describe an interval."""


class SlideImageNotFound(LookupError):
    """The requested video has no readable screenshot for this slide ID."""


def slide_metadata(row: Row) -> dict:
    """Normalize stored slide fields, including defaults for older records."""
    start = int(row["start_ms"])
    end = int(row["end_ms"])
    representative = int(row["representative_ms"])
    return {
        "id": int(row["id"]),
        "video_id": int(row["video_id"]),
        "start_ms": start,
        "end_ms": end,
        "representative_ms": representative,
        "visible_from_ms": int(row["visible_from_ms"]) if row["visible_from_ms"] is not None else representative,
        "visible_until_ms": int(row["visible_until_ms"]) if row["visible_until_ms"] is not None else representative + 1,
        "page_start_ms": int(row["page_start_ms"]) if row["page_start_ms"] is not None else start,
        "page_end_ms": int(row["page_end_ms"]) if row["page_end_ms"] is not None else end,
        "duration_ms": int(row["duration_ms"]),
        "image_hash": str(row["image_hash"]),
        "retention_class": str(row["retention_class"]),
        "confidence": float(row["confidence"]),
        "is_llm_preferred": bool(row["is_llm_preferred"]) if row["is_llm_preferred"] is not None else True,
        "information_score": float(row["information_score"]) if row["information_score"] is not None else 0.0,
        "roi": json.loads(row["roi_json"] or "{}"),
        "ignore_regions": json.loads(row["ignore_regions_json"] or "[]"),
        "extraction_version": str(row["extraction_version"]),
    }


def list_saved_slides(
    store: VideoStore,
    video_id: int,
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
    include_auxiliary: bool = False,
    context_ms: int = 0,
) -> list[dict]:
    if (start_ms is None) != (end_ms is None):
        raise InvalidSlideRange("start_ms 和 end_ms 必须同时提供")
    if start_ms is not None and end_ms is not None:
        if end_ms <= start_ms:
            raise InvalidSlideRange("end_ms 必须大于 start_ms")
        start_ms = max(0, start_ms - context_ms)
        end_ms += context_ms
    rows = store.list_slides(
        video_id, start_ms=start_ms, end_ms=end_ms, include_auxiliary=include_auxiliary,
    )
    return [slide_metadata(row) for row in rows]


def locate_slide_image(
    store: VideoStore, slide_root: Path, video_id: int, slide_id: int,
) -> tuple[Path, Row]:
    """Return the checked path and the same record for caller revalidation."""
    row = store.get_slide(slide_id)
    if row is None or int(row["video_id"]) != video_id:
        raise SlideImageNotFound("PPT 图片不存在")
    root = slide_root.resolve()
    image = (root / str(row["image_path"])).resolve()
    if not image.is_relative_to(root):
        raise SlideImageNotFound("PPT 图片路径无效")
    if not image.is_file():
        raise SlideImageNotFound("PPT 图片文件不存在")
    return image, row


def encode_mcp_image(source):
    """Render a saved image or verified bytes within the tool transport budget."""
    from PIL import Image, ImageOps

    try:
        with Image.open(source) as picture:
            image = ImageOps.exif_transpose(picture).convert("RGB")
            for bound in (1600, 1024):
                image.thumbnail((bound, bound))
                output = BytesIO()
                image.save(output, format="JPEG", quality=82)
                if output.tell() <= 1024 * 1024:
                    return {"mime_type": "image/jpeg", "data": base64.b64encode(output.getvalue()).decode("ascii"),
                            "width": image.width, "height": image.height}
    except OSError:
        raise ValueError("图片缺失或无法解码，请检查 PPT 提取结果或视频文件") from None
    raise ValueError("图片超过工具返回上限")
