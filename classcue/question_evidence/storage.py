"""Read library markers and preserve canonical evidence JSON and fingerprints.

读取视频库考点，统一证据 JSON 编码与指纹。
"""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from classcue.video_store import VideoStore


def lookup_marker(store: VideoStore, marker_id: int) -> dict:
    with store.connect() as connection:
        row = connection.execute("SELECT * FROM video_markers WHERE id = ?", (marker_id,)).fetchone()
    if row is None:
        raise KeyError("考点不存在或已被重新分析替换")
    return dict(row)


def encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value: object) -> str:
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


class ClassroomContext(BaseModel):
    model_config = ConfigDict(extra="forbid")
    course: str = Field(default="", max_length=200)
    notes: str = Field(default="", max_length=4000)


def classroom_context(store: VideoStore, marker_id: int) -> dict:
    with store.connect() as connection:
        row = connection.execute(
            "SELECT payload_json FROM bili_marker_context WHERE marker_id = ?", (marker_id,),
        ).fetchone()
    saved = json.loads(row[0]) if row else {}
    return ClassroomContext.model_validate({
        key: saved[key] for key in ClassroomContext.model_fields if key in saved
    }).model_dump()


def classroom_snapshot(store: VideoStore, marker_id: int) -> dict:
    marker = lookup_marker(store, marker_id)
    segments = store.get_segments(marker["video_id"])
    transcript = [
        {"id": item.id, "start_ms": item.start_ms, "end_ms": item.end_ms, "text": item.text}
        for item in segments
    ]
    snapshot = {
        # Saved analyses include the legacy version label in their input hash.
        "version": "bilibili-study-v1",
        "marker": {key: marker[key] for key in (
            "id", "video_id", "start_ms", "end_ms", "title", "note", "source_quote", "analysis_mode",
        )},
        "context": classroom_context(store, marker_id),
        "classroom_segments": [
            item for item in transcript if item["end_ms"] > marker["start_ms"] - 20000
            and item["start_ms"] < marker["end_ms"] + 20000
        ],
        "transcript_hash": digest(transcript),
    }
    return snapshot
