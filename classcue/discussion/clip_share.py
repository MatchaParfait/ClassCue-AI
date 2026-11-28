"""Save video selections and page through their approved evidence.
保存视频选区，分批读取用户允许分享的学习材料。
"""

import hashlib
from io import BytesIO
import json
from uuid import uuid4

from classcue.discussion.clip_preview import preview_clip, timestamp
from classcue.discussion.shared import BridgeFailure, encode
from classcue.slides.read import SlideImageNotFound, encode_mcp_image, locate_slide_image


CONTEXT_MS = 120_000
TEXT_PAGE_CHARS = 1_600
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGES_PER_PAGE = 2
MAX_IMAGE_PAGE_CHARS = 1_700_000  # The subprocess bridge caps JSON at 2 MiB.


def _overlap(segment, start, end):
    return segment.start_ms < end and segment.end_ms > start and bool(segment.text.strip())


def _evidence(store, video_id, start, end):
    candidates = [item for item in store.get_segments(video_id) if _overlap(item, start, end)]
    segments = [item for item in candidates if start <= item.start_ms and item.end_ms <= end]
    version = hashlib.sha256(encode([
        (item.id, item.start_ms, item.end_ms, item.text) for item in candidates
    ]).encode()).hexdigest()
    return segments, candidates, version


def context_range(start_ms, end_ms, duration_ms):
    return max(0, start_ms - CONTEXT_MS), min(duration_ms, end_ms + CONTEXT_MS)


def save_clip(store, library_id, video_id, start_ms, end_ms, *, fingerprint, slide_ids, allow_context):
    preview = preview_clip(store, video_id, start_ms, end_ms)
    if preview["fingerprint"] != fingerprint:
        raise BridgeFailure("clip_changed", "字幕或 PPT 已更新，请重新预览再复制讲解指令。")
    available = {image["slide_id"] for image in preview["images"]}
    if len(slide_ids) != len(set(slide_ids)) or not set(slide_ids) <= available:
        raise BridgeFailure("invalid_clip_slides", "所选 PPT 不属于此预览，请重新选择。")
    duration = store.get_video(video_id)["duration_ms"]
    allowed_start, allowed_end = context_range(start_ms, end_ms, duration) if allow_context else (start_ms, end_ms)
    segments, _, transcript_version = _evidence(store, video_id, allowed_start, allowed_end)
    if not any(_overlap(item, start_ms, end_ms) for item in segments) and not slide_ids:
        raise BridgeFailure("clip_empty_share", "授权范围内没有可分享的完整字幕或已选 PPT，请扩大范围。")
    clip_id = f"clip_{uuid4().hex}"
    record = {
        "library_id": library_id, "video_id": video_id, "start_ms": start_ms, "end_ms": end_ms,
        "allowed_start_ms": allowed_start, "allowed_end_ms": allowed_end,
        "fingerprint": fingerprint, "transcript_version": transcript_version, "slide_ids": slide_ids,
    }
    with store.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS clip_shares (
            clip_id TEXT PRIMARY KEY, record TEXT NOT NULL
        )""")
        db.execute("INSERT INTO clip_shares VALUES (?, ?)", (clip_id, encode(record)))
    text = (f"请用 ClassCue 片段讲解 Skill。调用 ClassCue MCP 的 read_clip，"
            f"clip_id 为 {clip_id}。请结合 PPT 和教师字幕解释这段内容，并引用原视频时间。")
    return {"clip_id": clip_id, "instruction": text}


def _image_content(store, slide_root, video_id, image):
    try:
        path, row = locate_slide_image(store, slide_root, video_id, image["slide_id"])
        with path.open("rb") as stream:
            data = stream.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES or row["image_hash"] != image["image_hash"] or (
            hashlib.sha256(data).hexdigest() != image["image_hash"]
        ):
            raise ValueError()
        encoded = encode_mcp_image(BytesIO(data))
    except (ValueError, OSError, SlideImageNotFound):
        raise BridgeFailure("clip_image_changed", "已勾选的 PPT 不可读取或已变化，请重新预览。") from None
    times = "；".join(
        f"{timestamp(item['visible_from_ms'])}–{timestamp(item['visible_until_ms'])}"
        for item in image["time_instances"]
    )
    return [
        {"type": "text", "text": f"PPT · 原视频可见时间 {times}"},
        {"type": "image", "mimeType": encoded["mime_type"], "data": encoded["data"]},
    ]


def _subtitle_page(lines, offset):
    title = "教师字幕（原视频时间）"
    text = title
    index = offset
    while index < len(lines):
        line = lines[index]
        if index > offset and len(text) + len(line) + 1 > TEXT_PAGE_CHARS:
            break
        text += "\n" + line
        index += 1
    if not lines:
        text += "\n这段时间没有可分享的字幕。"
    return {"type": "text", "text": text}, index


def read_clip(store, library_id, slide_root, clip_id, *, start_ms=None, end_ms=None, cursor=None):
    with store.connect() as db:
        table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clip_shares'").fetchone()
        row = db.execute("SELECT record FROM clip_shares WHERE clip_id=?", (clip_id,)).fetchone() if table else None
    if row is None or (record := json.loads(row["record"]))["library_id"] != library_id:
        raise BridgeFailure("clip_not_found", "当前视频库没有这个片段，请从 ClassCue 重新复制讲解指令。")
    focus_start, focus_end = record["start_ms"], record["end_ms"]
    allowed_start, allowed_end = record["allowed_start_ms"], record["allowed_end_ms"]
    initial = start_ms is None and end_ms is None
    start, end = (focus_start, focus_end) if initial else (start_ms, end_ms)
    if start is None or end is None or not allowed_start <= start < end <= allowed_end:
        raise BridgeFailure("clip_range_not_allowed", "补读范围超出本次分享的字幕授权，或起止时间无效。")
    video_id = record["video_id"]
    try:
        preview = preview_clip(store, video_id, focus_start, focus_end)
    except (KeyError, BridgeFailure):
        raise BridgeFailure("clip_changed", "原视频或片段资料已变化，请重新预览再分享。") from None
    segments, candidates, version = _evidence(store, video_id, allowed_start, allowed_end)
    if preview["fingerprint"] != record["fingerprint"] or version != record["transcript_version"]:
        raise BridgeFailure("clip_changed", "片段字幕或 PPT 已变化，请重新预览再分享。")
    images = [item for item in preview["images"] if item["slide_id"] in record["slide_ids"]] if initial else []
    omitted = sum(_overlap(item, start, end) for item in candidates) - sum(
        _overlap(item, start, end) for item in segments
    )
    lines = []
    for item in segments:
        if _overlap(item, start, end):
            prefix = f"{timestamp(item.start_ms)}–{timestamp(item.end_ms)}  "
            # Bound even a single unusually long ASR segment without dropping its text.
            size = TEXT_PAGE_CHARS - 80
            lines.extend(prefix + item.text[i:i + size] for i in range(0, len(item.text), size))
    scope = "focus" if initial else "context"
    prefix = f"{clip_id}:{scope}:{start}:{end}:"
    offset = 0
    if cursor:
        value = cursor.removeprefix(prefix)
        if value == cursor or not value.isascii() or not value.isdecimal():
            raise BridgeFailure("invalid_clip_cursor", "续读标记与当前片段或范围不匹配。")
        offset = int(value)
        if not 0 < offset < len(images) + len(lines):
            raise BridgeFailure("invalid_clip_cursor", "续读标记无效。")
    header = {
        "clip_id": clip_id, "video_title": preview["video_title"], "duration_ms": store.get_video(video_id)["duration_ms"],
        "selection_ms": [focus_start, focus_end], "allowed_subtitle_ms": [allowed_start, allowed_end],
        "reading_ms": [start, end], "scope": scope, "selected_ppt_count": len(record["slide_ids"]),
        "boundary_subtitles_omitted": omitted,
    }
    content = []
    index = offset
    image_chars = 0
    while index < len(images) and index - offset < MAX_IMAGES_PER_PAGE:
        image_parts = _image_content(store, slide_root, video_id, images[index])
        image_chars += len(image_parts[1]["data"])
        if index > offset and image_chars > MAX_IMAGE_PAGE_CHARS:
            break
        content.extend(image_parts)
        index += 1
    if index >= len(images):
        part, next_line = _subtitle_page(lines, index - len(images))
        content.append(part)
        index = len(images) + next_line
    header["next_cursor"] = f"{prefix}{index}" if index < len(images) + len(lines) else None
    return {"header": header, "content": content}
