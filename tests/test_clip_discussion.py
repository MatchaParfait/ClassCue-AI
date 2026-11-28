"""Exercise the real application routes with synthetic video library evidence."""

from threading import RLock

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from api.clip_discussion import router
from classcue.core import TranscriptSegment
from tests.test_codex_video_clip import clip


@pytest.fixture
def app_clip(clip):
    store, video_id, slide_root = clip

    class Provider:
        def get(self):
            return store

        def library_id(self):
            return "synthetic"

    app = FastAPI()
    app.include_router(router(Provider(), RLock(), lambda: slide_root, desktop=lambda: True, token="synthetic"))
    return TestClient(app), store, video_id, slide_root


def share(app_clip, start=15_000, end=30_000, *, allow_context=None, with_images=True):
    app, _, video_id, _ = app_clip
    body = {"video_id": video_id, "start_ms": start, "end_ms": end}
    preview = app.post("/api/clip-discussion/preview", json=body)
    assert preview.status_code == 200, preview.text
    value = preview.json()
    assert "subtitle_srt" not in value
    saved = app.post("/api/clip-discussion/share", json={
        **body, "fingerprint": value["fingerprint"],
        **({"allow_context": allow_context} if allow_context is not None else {}),
        "slide_ids": [item["slide_id"] for item in value["images"]] if with_images else [],
    })
    assert saved.status_code == 201, saved.text
    clip_id = saved.json()["clip_id"]
    assert clip_id in saved.json()["instruction"]
    assert "教师原话：" not in saved.json()["instruction"]
    return clip_id


def read(app_clip, clip_id, *, authorized=True, library="synthetic", **kwargs):
    return app_clip[0].post("/api/clip-discussion/read", json={
        "library_id": library, "arguments": {"clip_id": clip_id, **kwargs},
    }, headers={"Authorization": "Bearer synthetic"} if authorized else {})


def test_shared_clips_are_independent_and_authorize_only_their_evidence(app_clip):
    first = share(app_clip)
    other = share(app_clip, 49_000, 61_000, allow_context=False, with_images=False)
    assert read(app_clip, first, authorized=False).status_code == 403
    assert read(app_clip, first, library="other").status_code == 409
    assert read(app_clip, other, start_ms=0, end_ms=49_000).status_code == 409
    value = read(app_clip, first).json()
    assert value["header"]["selection_ms"] == [15_000, 30_000]
    assert value["header"]["allowed_subtitle_ms"] == [0, 120_000]
    assert read(app_clip, first, start_ms=119_000, end_ms=121_000).status_code == 409
    caption, image, transcript = value["content"]
    assert "00:00:15.000–00:00:25.000；00:00:25.000–00:00:40.000" in caption["text"]
    assert image["type"] == "image" and image["mimeType"] == "image/jpeg"
    assert "速度等于" in transcript["text"] and "范围之前" not in transcript["text"]
    context = read(app_clip, first, start_ms=0, end_ms=12_000).json()
    assert "范围之前" in context["content"][0]["text"]
    assert context["header"]["selection_ms"] == [15_000, 30_000]
    assert [part["type"] for part in context["content"]] == ["text"]
    assert "范围之后" in read(app_clip, other).json()["content"][0]["text"]


def test_unchecked_images_and_unauthorized_boundary_text_are_omitted(app_clip):
    clip_id = share(app_clip, 15_000, 42_000, allow_context=False, with_images=False)
    result = read(app_clip, clip_id).json()
    assert [part["type"] for part in result["content"]] == ["text"]
    assert "图中的公式" in result["content"][0]["text"]
    assert "速度等于" not in result["content"][0]["text"]
    assert result["header"]["boundary_subtitles_omitted"] == 1


def test_subtitle_pagination_stays_bound_to_clip_range_and_version(app_clip):
    _, store, video_id, _ = app_clip
    synthetic = [TranscriptSegment(i, i * 100, (i + 1) * 100, f"合成字幕{i:02} " * 15) for i in range(60)]
    store.replace_transcript_for_reanalysis(video_id, synthetic, "synthetic")
    clip_id = share(app_clip, 0, 6_500, with_images=False)
    another_id = share(app_clip, 0, 6_500, with_images=False)
    first = read(app_clip, clip_id).json()
    cursor = first["header"]["next_cursor"]
    assert cursor and read(app_clip, another_id, cursor=cursor).status_code == 409
    assert read(app_clip, clip_id, start_ms=0, end_ms=6_500, cursor=cursor).status_code == 409
    seen = [first["content"][0]["text"]]
    while cursor:
        page = read(app_clip, clip_id, cursor=cursor).json()
        seen.append(page["content"][0]["text"])
        cursor = page["header"]["next_cursor"]
    assert len(seen) > 1
    assert "合成字幕59" in seen[-1]
    assert not any("合成字幕59" in text for text in seen[:-1])
    store.replace_transcript_for_reanalysis(video_id, synthetic[:-1], "synthetic")
    assert read(app_clip, clip_id).headers["X-ClassCue-Clip-Error"] == "clip_changed"


def test_selected_image_changes_are_detected_before_returning_it(app_clip):
    clip_id = share(app_clip)
    (app_clip[3] / "0.png").write_bytes(b"modified")
    assert read(app_clip, clip_id).headers["X-ClassCue-Clip-Error"] == "clip_image_changed"
