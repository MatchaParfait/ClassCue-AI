"""Test local evidence with Bilibili blocked and check saved fingerprint compatibility.

禁止导入 B 站模块后验证本地题图，并检查既有快照指纹的兼容性。
"""

import io
import subprocess
import sys

import pytest
from PIL import Image

from classcue.question_evidence.models import QuestionImage
from classcue.question_evidence.storage import digest, encode
from tests.test_question_visuals import visual


def test_capture_and_assignment_run_without_bilibili(visual):
    result = subprocess.run([sys.executable, "-c", """
import io
import json
import sqlite3
import sys
from importlib.abc import MetaPathFinder
from pathlib import Path
from unittest.mock import Mock

def blocked(name):
    return name.startswith("classcue.bilibili") or name == "classcue.question_evidence.analysis"

class LocalEvidenceOnly(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if blocked(fullname):
            raise AssertionError(f"unexpected local evidence dependency: {fullname}")

sys.meta_path.insert(0, LocalEvidenceOnly())
from PIL import Image
from classcue.question_evidence import visuals as question_visuals
import classcue.ai_connection.provider as provider
from classcue.question_evidence.captures import QuestionCaptures
from classcue.storage.sqlite_connection import ClosingConnection

def reject_io(event, args):
    if event in {"socket.connect", "socket.getaddrinfo"}:
        raise AssertionError(f"unexpected network operation: {event}")

sys.addaudithook(reject_io)
question_visuals.OpenAICompatibleJudge = Mock(side_effect=AssertionError("unexpected model"))
provider.load_provider_settings = Mock(side_effect=AssertionError("unexpected provider settings"))

# The subprocess opens the same
# synthetic library using only the SQLite operations the two modules need.
class Library:
    path = Path(sys.argv[1])

    def connect(self):
        db = sqlite3.connect(self.path, factory=ClosingConnection)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def get_video(self, video_id):
        with self.connect() as db:
            return db.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()

    def get_slide(self, slide_id):
        with self.connect() as db:
            return db.execute("SELECT * FROM video_slides WHERE id=?", (slide_id,)).fetchone()

    def list_slides(self, video_id, *, include_auxiliary):
        assert include_auxiliary
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM video_slides WHERE video_id=? ORDER BY start_ms,id", (video_id,)
            ).fetchall()

store = Library()
marker_id, slide_id, slide_root = int(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4])
image = io.BytesIO()
Image.new("RGB", (12, 8), "red").save(image, format="PNG")
captures = QuestionCaptures(store)
capture = captures.add(marker_id, 1250, image.getvalue())
assert captures.add(marker_id, 1250, image.getvalue())["id"] == capture["id"]
assert captures.path(capture["id"]).read_bytes() == image.getvalue()

automatic = question_visuals.assign_question_image(store, marker_id, slide_root)
assert automatic["status"] == "completed"
assert automatic["binding"]["slide_id"] == slide_id
assert not automatic["binding"]["missing"]
assert question_visuals.assign_question_image(store, marker_id, slide_root)["binding"] == automatic["binding"]

repo = question_visuals.QuestionVisualStore(Library())
manual = repo.capture_binding(marker_id, capture["id"])
assert manual["binding"]["source"] == "capture"
assert manual["binding"]["capture_id"] == capture["id"]
assert question_visuals.assign_question_image(store, marker_id, slide_root)["binding"] == manual["binding"]
with store.connect() as db:
    payload = db.execute("SELECT payload_json FROM question_materials WHERE marker_id=?", (marker_id,)).fetchone()[0]
assert json.loads(payload)["capture_ids"] == [capture["id"]]
assert not any(blocked(name) for name in sys.modules)
question_visuals.OpenAICompatibleJudge.assert_not_called()
provider.load_provider_settings.assert_not_called()
""", str(visual.store.path), str(visual.marker), str(visual.slides[0]["id"]), str(visual.root)],
        capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stderr


def test_legacy_aliases_and_snapshot_fingerprint(visual):
    from classcue.question_evidence import analysis as question_analysis
    from classcue.question_evidence import models
    from classcue.question_evidence.storage import classroom_snapshot, lookup_marker

    snapshot = {
        "version": "question-analysis-v2",
        "question": {"text": "找出候选键", "images": [{"source": "slide:3"}]},
        "classroom": {
            "marker": {"title": "候选键例题", "id": 7},
            "context": {"notes": "甲\n乙", "course": "数据库"},
        },
    }
    legacy_json = (
        '{"classroom":{"context":{"course":"数据库","notes":"甲\\n乙"},'
        '"marker":{"id":7,"title":"候选键例题"}},"question":{"images":[{"source":"slide:3"}],'
        '"text":"找出候选键"},"version":"question-analysis-v2"}'
    )
    assert encode(snapshot) == legacy_json
    assert digest(snapshot) == "f2a4fba23b984047ae5dfcf62e550bc38acc92f5a9fce382b3ea46a7c9e91f74"
    for name in ("QuestionImage", "QuestionMaterial", "MAX_IMAGES", "MAX_IMAGE_BYTES", "MAX_IMAGE_PIXELS"):
        assert getattr(question_analysis, name) is getattr(models, name)
    legacy_context = {"course": "数据库", "notes": "旧备注", "ignored_field": "旧格式字段"}
    with visual.store.connect() as connection:
        connection.execute("INSERT INTO bili_marker_context VALUES (?, ?)", (visual.marker, encode(legacy_context)))
    restored = classroom_snapshot(visual.store, visual.marker)
    assert restored["version"] == "bilibili-study-v1"
    assert restored["marker"]["id"] == lookup_marker(visual.store, visual.marker)["id"]
    assert restored["context"] == {"course": "数据库", "notes": "旧备注"}
    with pytest.raises(KeyError, match="考点不存在或已被重新分析替换"):
        classroom_snapshot(visual.store, -1)


def test_image_pixel_limit_applies_to_small_compressed_upload():
    upload = io.BytesIO()
    Image.new("1", (4001, 4000)).save(upload, format="PNG")
    with pytest.raises(ValueError, match="题图超过 1600 万像素"):
        QuestionImage.from_bytes("capture", upload.getvalue())
