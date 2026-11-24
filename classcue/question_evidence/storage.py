"""Read library markers and preserve canonical evidence JSON and fingerprints.

读取视频库考点，统一证据 JSON 编码与指纹。
"""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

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
