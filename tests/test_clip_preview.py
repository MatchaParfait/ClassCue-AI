import hashlib
from io import BytesIO

import pytest
from PIL import Image

from classcue.core import TranscriptSegment
from classcue.discussion.clip_preview import preview_clip
from classcue.discussion.shared import BridgeFailure
from classcue.video_store import VideoStore


@pytest.fixture
def clip(tmp_path):
    store = VideoStore(tmp_path / "project.db")
    video_id = store.create_video("synthetic", "lecture.mp4", str(tmp_path / "lecture.mp4"), "", 120_000)
    store.replace_transcript_for_reanalysis(video_id, [
        TranscriptSegment(1, 0, 10_000, "范围之前"),
        TranscriptSegment(2, 10_000, 22_000, "教师原话：速度等于路程除以时间。"),
        TranscriptSegment(3, 22_000, 40_000, "请结合图中的公式理解。"),
        TranscriptSegment(4, 50_000, 60_000, "范围之后"),
    ], "synthetic")
    root = tmp_path / "slides"
    root.mkdir()
    for index, color in enumerate(["white", "black"]):
        output = BytesIO()
        Image.new("RGB", (160, 96), color).save(output, format="PNG")
        (root / f"{index}.png").write_bytes(output.getvalue())
    rows = []
    # The final preferred image at 80s must not leak into a 15-30s clip.
    for index, (start, end, visible, file_index, preferred) in enumerate([
        (0, 15_000, 0, 0, False),
        (15_000, 25_000, 15_000, 0, True),
        (25_000, 40_000, 25_000, 0, True),
        (40_000, 100_000, 80_000, 1, True),
    ]):
        rows.append({
            "start_ms": start, "end_ms": end, "representative_ms": visible,
            "visible_from_ms": visible, "visible_until_ms": end,
            "page_start_ms": 0, "page_end_ms": 100_000,
            "image_path": f"{file_index}.png", "image_hash": hashlib.sha256((root / f"{file_index}.png").read_bytes()).hexdigest(),
            "duration_ms": end - start, "retention_class": "primary",
            "confidence": 1, "roi_json": "{}", "extraction_version": "synthetic",
            "is_llm_preferred": preferred,
        })
    store.replace_video_slides(video_id, rows)
    return store, video_id, root


def test_preview_preserves_boundary_sentences_and_deduplicates_only_visible_preferred_images(clip):
    store, video_id, _ = clip
    value = preview_clip(store, video_id, 15_000, 30_000)
    assert [item["id"] for item in value["subtitles"]] == [2, 3]
    assert "00:00:10,000 --> 00:00:22,000" in value["subtitle_srt"]
    assert len(value["images"]) == 1
    assert len(value["images"][0]["time_instances"]) == 2
    earlier = preview_clip(store, video_id, 45_000, 55_000)
    assert earlier["images"] == []
    assert [item["id"] for item in earlier["subtitles"]] == [4]


@pytest.mark.parametrize("start,end", [(-1, 1000), (1000, 1000), (2000, 1000), (0, 120_001)])
def test_range_rejects_invalid_or_out_of_duration_values(clip, start, end):
    with pytest.raises(BridgeFailure, match="起止时间"):
        preview_clip(clip[0], clip[1], start, end)


def test_empty_subtitles_cannot_start_a_discussion(clip):
    with pytest.raises(BridgeFailure, match="没有已保存的字幕"):
        preview_clip(clip[0], clip[1], 105_000, 110_000)
