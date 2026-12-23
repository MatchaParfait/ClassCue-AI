"""Read-only desktop single-video preflight. Its private inventory never enters a v1 file."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import stat

from classcue.device_exchange import share

QUESTION = "question_extraction"


@dataclass(frozen=True)
class DesktopExport:
    library_id: str
    video_id: int
    subtitle_count: int
    marker_count: int
    question_count: int              # Non-excluded questions only.
    manual_question_count: int       # Subset of question_count.
    excluded_question_count: int     # Kept separate, never counted as active.
    attached_question_marker_count: int   # Distinct ordinary markers with v1-incompatible evidence.
    block_reason: str | None
    snapshot_id: str | None
    package: share.StudyPackage | None

    @property
    def omitted(self) -> int:
        return self.question_count + self.excluded_question_count + self.attached_question_marker_count

    def preview(self) -> dict:
        return {
            "library_id": self.library_id, "video_id": self.video_id,
            "subtitle_count": self.subtitle_count, "marker_count": self.marker_count,
            "question_count": self.question_count, "manual_question_count": self.manual_question_count,
            "excluded_question_count": self.excluded_question_count,
            "attached_question_marker_count": self.attached_question_marker_count,
            "requires_consent": self.omitted > 0, "can_export": self.package is not None,
            "block_reason": self.block_reason, "snapshot_id": self.snapshot_id,
        }

    def download(self, expected: str | None = None, *, allow_omitting_questions: bool = False) -> bytes:
        if self.block_reason or not self.package:
            raise share.ShareError(self.block_reason or "没有可分享的资料", 409)
        if expected is not None and expected != self.snapshot_id:
            raise share.ShareError("视频或学习资料已变化，请重新预检并确认导出范围", 409)
        if self.omitted and (not expected or not allow_omitting_questions):
            raise share.ShareError(f"v1 不含 {self.question_count + self.excluded_question_count} 个题目条目（其中 {self.excluded_question_count} 个已排除），"
                                   f"也不含 {self.attached_question_marker_count} 个普通考点的附加题目资料。"
                                   "请先预检，明确确认只导出字幕和普通考点", 409)
        return share.encode_package(self.package)


def _add_digest(digest, value):
    digest.update(b"\n")
    digest.update(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                             separators=(",", ":")).encode("utf-8"))


def _file_stamp(path: Path):
    result = path.stat()
    return [result.st_dev, result.st_ino, result.st_size, result.st_mtime_ns, result.st_ctime_ns] if stat.S_ISREG(result.st_mode) else "missing"


def _file_identity(root: Path, relative: str):
    # Deliberately never open the picture or follow paths outside the configured slide library.
    try:
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            return "outside-library"
        return _file_stamp(path)
    except (OSError, ValueError, RuntimeError):
        return "unavailable"


def _evidence(connection, source, slide_root, capture_resolver):
    """Count ordinary owners only once. Bind omissions and selected slides in the same DB snapshot."""
    video_id = source.video["id"]
    modes = {m["id"]: m["analysis_mode"] for m in source.markers}
    owners, selected = set(), set()
    selected_captures, saved_captures = set(), set()
    digest = hashlib.sha256()
    for table, order in (("question_materials", "marker_id"), ("question_visuals", "marker_id"),
                         ("question_captures", "marker_id, id"), ("question_analyses", "marker_id, id")):
        _add_digest(digest, table)
        for row in connection.execute(
            f"SELECT * FROM {table} WHERE marker_id IN "
            f"(SELECT id FROM video_markers WHERE video_id=?) ORDER BY {order}", (video_id,)
        ):
            meaningful = True
            if table == "question_materials":
                # A saved, empty editor does not turn an ordinary recall marker into a question.
                from classcue.question_evidence.models import QuestionMaterial
                try:
                    material = QuestionMaterial.model_validate_json(row["payload_json"])
                except ValueError as exc:
                    raise share.ShareError("题目材料格式无法确认，未生成分享包；请检查后重新预检", 409) from exc
                selected.update(material.slide_ids)
                selected_captures.update((row["marker_id"], key) for key in material.capture_ids)
                meaningful = bool(material.text or material.slide_ids or material.capture_ids)
                if not meaningful and material.prompt_style == "structured":
                    continue
            elif table == "question_visuals":
                # The current visual binding is a separate UI path: it can point to an original
                # PPT and its private captured copy, even when material.slide_ids is empty.
                try:
                    visual = json.loads(row["payload_json"])
                    binding = visual.get("binding")
                    if binding is not None:
                        slide, capture = binding.get("slide_id"), binding.get("capture_id")
                        if slide is not None:
                            if type(slide) is not int or not 0 < slide < 2**63:
                                raise ValueError("invalid bound slide")
                            selected.add(slide)
                        if capture is not None:
                            if not isinstance(capture, str) or not re.fullmatch(r"[0-9a-f]{32}", capture):
                                raise ValueError("invalid bound capture")
                            selected_captures.add((row["marker_id"], capture))
                except (AttributeError, TypeError, ValueError) as exc:
                    raise share.ShareError("题图绑定记录无法确认，未生成分享包；请检查后重新预检", 409) from exc
            elif table == "question_captures":
                saved_captures.add((row["marker_id"], row["id"]))
            _add_digest(digest, dict(row))
            if meaningful and modes[row["marker_id"]] != QUESTION:
                owners.add(row["marker_id"])
    # A selected slide ID can outlive its row or PNG. Neither an ID alone nor the
    # material JSON alone proves the reference still has the same local target.
    root = slide_root().resolve() if selected and slide_root is not None else None
    ids = sorted(selected)
    for i in range(0, len(ids), 400):
        batch = ids[i:i + 400]
        slots = ",".join("?" for _ in batch)
        rows = {r["id"]: r for r in connection.execute(
            f"SELECT * FROM video_slides WHERE video_id=? AND id IN ({slots})", (video_id, *batch))}
        for key in batch:
            row = rows.get(key)
            identity = dict(row) if row is not None else "missing"
            file = _file_identity(root, row["image_path"]) if row is not None and root is not None else None
            _add_digest(digest, ["slide", key, identity, file])
    # Reuse the capture store's own per-library, validated path resolver. Only inspect selected
    # assets actually owned by this marker and video. No payload bytes enter the API or v1 file.
    resolve = capture_resolver() if selected_captures and capture_resolver is not None else None
    for marker, key in sorted(selected_captures):
        if (marker, key) not in saved_captures:
            stamp = "missing-record"
        elif resolve is None:
            stamp = None
        else:
            try:
                stamp = _file_stamp(resolve(key))
            except (OSError, ValueError, RuntimeError):
                stamp = "unavailable"
        _add_digest(digest, ["capture", marker, key, stamp])
    return len(owners), digest.hexdigest()


def _fingerprint(source, library_id, canonical, questions, evidence_digest) -> str:
    digest = hashlib.sha256(canonical)
    _add_digest(digest, ["desktop-single-v1", library_id, source.video["id"], source.video["video_path"],
                         source.media.st_mtime_ns, evidence_digest])
    for row in [*source.runs, *questions]:
        _add_digest(digest, dict(row))
    return digest.hexdigest()


def desktop_snapshot(connection: sqlite3.Connection, source: share.ExportSource, library_id: str, *, slide_root=None, capture_resolver=None) -> DesktopExport:
    """Classify rows independently of run membership; manual questions need not have an AI run."""
    runs = [r for r in source.runs if r["status"] == "completed" and r["analysis_mode"] != QUESTION]
    completed = {r["analysis_mode"] for r in runs}
    questions = [m for m in source.markers if m["analysis_mode"] == QUESTION]
    active = [q for q in questions if q["review_status"] != "excluded"]
    manual = sum((q["sync_origin"] == "manual") if q["sync_origin"]
                 else q["trigger_phrase"].startswith("MANUAL-") for q in active)
    points = [m for m in source.markers if m["analysis_mode"] != QUESTION and m["review_status"] != "excluded"]
    ordinary = [m for m in points if m["analysis_mode"] in completed]
    all_modes = {r["analysis_mode"] for r in source.runs} | {m["analysis_mode"] for m in source.markers}
    attached, evidence_digest = _evidence(connection, source, slide_root, capture_resolver)
    reason = None
    package = snapshot_id = None
    if any(not isinstance(mode, str) or (mode != QUESTION and not re.fullmatch(share.V1_MODE, mode)) for mode in all_modes):
        reason = "存在 v1 不支持的未知分析模式，未生成分享包。请检查处理结果后重新预检"
    elif not source.segments:
        reason = "没有字幕，无法生成 v1 分享包；需要字幕和至少一种已完成的普通召回方案"
    elif not runs:
        reason = "没有已完成的普通召回方案，无法生成 v1 分享包；仅有题目或字幕不够"
    elif len(ordinary) != len(points):
        reason = "存在缺少已完成召回记录的普通考点，未生成分享包。请检查处理结果后重新预检"
    else:
        package = share.v1_package(source, runs, ordinary)
        # exported_at is generated afresh on download; its length, but not its value, affects the plan.
        canonical = share.encode_package(package.model_copy(update={"exported_at": ""}))
        if len(canonical) + len(package.exported_at) > share.MAX_SHARE_BYTES:
            raise share.ShareError("分享资料超过 32 MB，无法导出", 413)
        if library_id:
            snapshot_id = _fingerprint(source, library_id, canonical, questions, evidence_digest)
    return DesktopExport(library_id, source.video["id"], len(source.segments), len(ordinary), len(active),
                         manual, len(questions) - len(active), attached, reason, snapshot_id, package)
