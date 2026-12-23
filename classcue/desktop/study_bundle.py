"""Export a registered subtree; preview and apply each received study independently."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from classcue.desktop import bundle_format as fmt
from classcue.desktop.bundle_inventory import TREE, group_labels
from classcue.device_exchange import share

MODE = re.compile(r"(high_recall|medium_recall|low_recall|strict_exam_intent|custom_[a-zA-Z0-9_-]{1,80})")


class Omit(ValueError):
    def __init__(self, code):
        self.code = code


def _scoped(connection, folder_id, content_hash):
    return connection.execute(TREE + """SELECT v.* FROM videos v WHERE content_hash = ?
        AND is_secondary = 0 AND library_folder_id IN (SELECT id FROM tree)""",
                              (folder_id, content_hash)).fetchone()


def _sources(store, folder_id):
    with store.connect() as conn:
        conn.execute("BEGIN")
        folders = {r["id"]: r for r in conn.execute(TREE + """
            SELECT f.id, f.parent_id, f.name FROM video_folders f JOIN tree ON f.id = tree.id""", (folder_id,))}
        if folder_id not in folders:
            raise share.ShareError("所选文件夹不存在，请重新选择", 404)
        videos = conn.execute(TREE + """SELECT id, content_hash, display_name, filename, library_folder_id FROM videos
            WHERE is_secondary = 0 AND library_folder_id IN (SELECT id FROM tree) ORDER BY id LIMIT ?""",
                              (folder_id, fmt.MAX_ITEMS + 1)).fetchall()
    if len(videos) > fmt.MAX_ITEMS:
        raise share.ShareError("文件夹超过 256 条视频，请选择较小的子文件夹", 413)
    for video in videos:
        yield video, group_labels(folders, video["library_folder_id"], folder_id)


def _has_attached_question(conn, video_id):
    """Any actual question evidence makes this whole course ineligible for the v1 bundle."""
    owners = "SELECT id FROM video_markers WHERE video_id=?"
    for table in ("question_visuals", "question_captures", "question_analyses"):
        if conn.execute(f"SELECT 1 FROM {table} WHERE marker_id IN ({owners}) LIMIT 1", (video_id,)).fetchone():
            return True
    for row in conn.execute(f"SELECT payload_json FROM question_materials WHERE marker_id IN ({owners})", (video_id,)):
        from classcue.question_evidence.models import QuestionMaterial
        try:
            material = QuestionMaterial.model_validate_json(row["payload_json"])
        except ValueError:
            raise Omit("invalid") from None
        # Saving and clearing an empty question editor does not disqualify the course.
        if material.text or material.slide_ids or material.capture_ids:
            return True
    return False


def _check_source(conn, video, folder_id):
    vid = video["id"]
    if not _scoped(conn, folder_id, video["content_hash"]):
        raise Omit("changed")
    runs = {r["analysis_mode"]: r["status"] for r in conn.execute(
        "SELECT analysis_mode, status FROM video_analysis_runs WHERE video_id = ?", (vid,))}
    markers = {r[0] for r in conn.execute(
        "SELECT DISTINCT analysis_mode FROM video_markers WHERE video_id = ? AND review_status != 'excluded'", (vid,))}
    # A manual question can exist without a question extraction run at all.
    if "question_extraction" in runs or conn.execute(
        "SELECT 1 FROM video_markers WHERE video_id = ? AND analysis_mode = 'question_extraction' LIMIT 1",
        (vid,)).fetchone() or _has_attached_question(conn, vid):
        raise Omit("question")
    if not (0 < video["duration_ms"] <= share.MAX_TIME_MS and 0 < Path(video["video_path"]).stat().st_size <= 1024**3):
        raise Omit("video_limits")
    if video["status"] != "review_ready" or not runs:
        raise Omit("not_ready")
    if any(not MODE.fullmatch(mode) or status != "completed" for mode, status in runs.items()) or not markers <= runs.keys():
        raise Omit("mode")


def export_plan(store, folder_id, blocked, *, include_data=False, check=fmt.unchecked):
    check()
    rows, fingerprints, total = [], [], 0
    sources = list(_sources(store, folder_id))
    for index, (video, group) in enumerate(sources, 1):
        check()
        meta = (f"v{index}", group, fmt.label(video["display_name"] or video["filename"]))
        try:
            if blocked(video["id"]):
                raise Omit("busy")
            raw = share.export_package(store, video["id"], validate_source=lambda c, v: _check_source(c, v, folder_id))
            pkg = share.decode_package(raw)
            if fmt.label(pkg.video.name) != meta[2] or video["content_hash"] != pkg.video.sha256:
                raise Omit("changed")
            if pkg.video.name != meta[2]:
                pkg = pkg.model_copy(update={"video": pkg.video.model_copy(update={"name": meta[2]})})
                raw = share.encode_package(pkg)
            if total + len(raw) > fmt.MAX_DECODED:
                raise Omit("total")
            total += len(raw)
            # export_package stamps a new time per call. Only this local prescan identity ignores it.
            stable = share.package_digest(pkg.model_copy(update={"exported_at": ""}))
            fingerprints.append([video["id"], meta, stable])
            rows.append(fmt.Item(*meta, "available", video_hash=pkg.video.sha256,
                                 package_hash=fmt.digest(raw), raw=raw if include_data else b""))
            continue
        except Omit as exc:
            code = exc.code
        except share.ShareError as exc:
            code = "size" if exc.status == 413 else "changed" if (
                "本地视频" in str(exc) or "校验期间" in str(exc) or exc.status == 404) else "invalid"
        except OSError:
            code = "changed"
        except ValueError:
            code = "invalid"
        rows.append(fmt.Item(*meta, "omitted", fmt.OMITTED[code], code))
        fingerprints.append([video["id"], meta, code])
    # No directory-long database or job lock. Reject a changed selection rather than silently
    # delivering added/removed/moved items under a stale label after long per-video reads.
    check()
    if [(tuple(v), g) for v, g in sources] != [(tuple(v), g) for v, g in _sources(store, folder_id)]:
        raise share.ShareError("文件夹在校验期间改变，请重新预检", 409)
    return fmt.digest(fmt.encoded([folder_id, fingerprints])), rows


@dataclass(frozen=True)
class Identity:
    registration: tuple
    stamp: tuple
    size: int


def _identity(row):
    try:
        stat = Path(row["video_path"]).stat()
    except OSError:
        raise share.ShareError("本地原片无法读取，请检查文件是否可访问", 409) from None
    return Identity((row["id"], row["content_hash"], row["library_folder_id"], row["duration_ms"], row["source_size"],
                     fmt.digest(str(row["video_path"]).encode("utf-8"))),
                    (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns), stat.st_size)


@dataclass(frozen=True)
class Claim:
    item: fmt.Item
    video_id: int
    identity: Identity


def _metadata_reason(video, size, expected):
    differences = []
    if video["duration_ms"] != expected.duration_ms:
        differences.append(f"登记时长 {video['duration_ms']} ms，包内 {expected.duration_ms} ms")
    if size != expected.size:
        differences.append(f"原片实际大小 {size} 字节，包内 {expected.size} 字节")
    if video["source_size"] not in (0, size):
        differences.append(f"本库登记大小 {video['source_size']} 字节，实际 {size} 字节")
    return "原片整文件 SHA-256 已确认相同，但" + "；".join(differences) + "。未导入；请核对包和视频资料，不必重复导入同一原片。"


def inspect(store, folder_id, items, blocked, *, check=fmt.unchecked):
    with store.connect() as conn:
        if not conn.execute("SELECT 1 FROM video_folders WHERE id = ?", (folder_id,)).fetchone():
            raise share.ShareError("所选接收文件夹不存在", 404)
    claims, report = {}, []
    for item in items:
        check()
        row = item.display()
        report.append(row)
        if item.status != "available":
            continue
        with store.connect() as conn:
            video = _scoped(conn, folder_id, item.video_hash)
        if video is None:
            row.update(status="unmatched", reason="所选文件夹及子文件夹没有符合此内包指纹的已登记原片")
            continue
        try:
            snapshot = _identity(video)
            pkg = share.decode_package(item.raw)
            busy = blocked(video["id"])
            try:
                plan = share.preview_package(store, pkg, busy, target=video)
            except share.ShareMetadataMismatch:
                # Raised only *after* full-file verification against both registered and package hash.
                plan = None
            with store.connect() as conn:
                fresh = _scoped(conn, folder_id, item.video_hash)
            if fresh is None or _identity(fresh) != snapshot:
                raise share.ShareError("文件夹或原片在校验时变化，请重新扫描")
            row.update(video_id=video["id"], video_name=fmt.label(video["display_name"] or video["filename"]))
            if plan is None or video["source_size"] not in (0, snapshot.size):
                row.update(status="metadata_conflict", reason=_metadata_reason(video, snapshot.size, pkg.video))
            elif not plan["can_import"]:
                row.update(status="blocked" if busy else "conflict", reason=plan["block_reason"])
            else:
                row.update(status="already" if plan["already_imported"] else "ready", package_hash=plan["package_hash"])
                claims[item.entry_id] = Claim(item, plan["video_id"], snapshot)
        except (share.ShareError, OSError):
            with store.connect() as conn:
                still = _scoped(conn, folder_id, item.video_hash)
            if still is not None and still["id"] == video["id"]:
                row.update(video_id=still["id"], video_name=fmt.label(still["display_name"] or still["filename"]))
            row.update(status="unverified", reason="已找到登记指纹相同的视频，但本次未能验证原片：文件不可读取、内容已变化或已移出文件夹。请检查原片和所在文件夹后重扫。")
    check()
    return claims, report

def apply_one(store, folder_id, claim, blocked):
    vid, item = claim.video_id, claim.item
    if why := blocked(vid):
        raise share.ShareError(why, 409)
    pkg = share.decode_package(item.raw)
    already = False

    def validate(conn, video):
        nonlocal already
        if (video is None or video["id"] != vid or not _scoped(conn, folder_id, item.video_hash)
                or _identity(video) != claim.identity):
            raise share.ShareError("预览后原片、视频或所属文件夹已变化，请重新扫描", 409)
        already = conn.execute("SELECT 1 FROM video_share_imports WHERE video_id=? AND package_hash=?",
                               (vid, item.package_hash)).fetchone() is not None

    with store.connect() as conn:
        validate(conn, _scoped(conn, folder_id, item.video_hash))
    # The existing importer re-hashes the entire candidate. Check subtree, path identity and
    # receipt again *inside* its BEGIN IMMEDIATE, before writing any subtitle, marker or receipt.
    share.import_package(store, pkg, expected_hash=item.package_hash, expected_video_id=vid, validate_target=validate)
    return {"entry_id": item.entry_id, "video_id": vid, "status": "already" if already else "imported"}
