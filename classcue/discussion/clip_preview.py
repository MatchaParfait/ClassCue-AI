"""Preview lecture excerpts from saved subtitles and preferred slides.
预览视频选区内已有的字幕与精选 PPT。
"""

from __future__ import annotations

import hashlib

from classcue.discussion.shared import BridgeFailure, encode


def timestamp(milliseconds: int, *, srt: bool = False) -> str:
    seconds, fraction = divmod(milliseconds, 1000)
    value = f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"
    return f"{value},{fraction:03}" if srt else f"{value}.{fraction:03}"


def preview_clip(store, video_id: int, start_ms: int, end_ms: int) -> dict:
    row = store.get_video(video_id)
    if row is None:
        raise KeyError(video_id)
    video = dict(row)
    if not 0 <= start_ms < end_ms <= video["duration_ms"]:
        raise BridgeFailure("invalid_clip_range", "请选择视频时长内的起止时间，结束时间须晚于开始时间")
    segments = [segment for segment in store.get_segments(video_id)
                if segment.start_ms < end_ms and segment.end_ms > start_ms and segment.text.strip()]
    if not segments:
        raise BridgeFailure("empty_clip", "所选范围没有已保存的字幕，请调整时间或先完成转写")
    # Keep complete boundary sentences and their original video timestamps.
    subtitles = [{"id": item.id, "start_ms": item.start_ms, "end_ms": item.end_ms, "text": item.text}
                 for item in segments]
    srt = "\n\n".join(f"{index}\n{timestamp(item.start_ms, srt=True)} --> "
                      f"{timestamp(item.end_ms, srt=True)}\n{item.text}"
                      for index, item in enumerate(segments, 1)) + "\n"
    if len(srt.encode("utf-8")) > 512 * 1024:
        raise BridgeFailure("clip_too_large", "字幕内容过多，请缩小片段范围")
    images = {}
    for item in store.list_slides(video_id, start_ms=start_ms, end_ms=end_ms, include_auxiliary=True):
        slide = dict(item)
        # A preferred final animation state must actually be visible in the excerpt.
        if not slide["is_llm_preferred"] or not (
            slide["visible_from_ms"] < end_ms and slide["visible_until_ms"] > start_ms
        ):
            continue
        image = images.setdefault(slide["image_hash"], {
            "slide_id": slide["id"], "image_hash": slide["image_hash"],
            "image_url": f"/api/videos/{video_id}/slides/{slide['id']}/image", "time_instances": [],
        })
        image["time_instances"].append({key: slide[key] for key in
            ("start_ms", "end_ms", "representative_ms", "visible_from_ms", "visible_until_ms")})
    title = video["display_name"] or video["filename"]
    value = {"video_id": video_id, "video_title": title, "start_ms": start_ms, "end_ms": end_ms,
             "subtitles": subtitles, "subtitle_srt": srt, "images": list(images.values())}
    value["fingerprint"] = hashlib.sha256(encode({
        **value, "video_hash": video["content_hash"],
    }).encode("utf-8")).hexdigest()
    return value
