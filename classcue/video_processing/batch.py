"""Advance persistent batches through import, slide extraction, and transcript processing.
推进持久保存的视频批次，处理导入、PPT 提取、字幕转写与分析。
"""

from __future__ import annotations

from collections import Counter
from contextlib import ExitStack
from pathlib import Path
import sqlite3
from typing import Callable

from classcue.ai_connection.failure import api_failure
from classcue.diagnostics import get_logger, log_exception, redact_text
from classcue.recall_analysis.events import before_analysis_publication
from classcue.video_processing.control import ProcessingCancelled, ResourcePaused
from classcue.video_processing import selected_batch
from classcue.video_processing.pipeline import (
    SUPPORTED_VIDEO_SUFFIXES, analyze_prepared_video_once,
    prepare_video_for_analysis,
)
from classcue.video_store import VideoStore, source_directory_key
from classcue.video_import.managed_library import hash_video_source
from classcue.video_processing.pipeline import _file_identity
from classcue.video_transcription.execution import retranscribe_video
from classcue.video_transcription.models import get_model, selected_model_id
from classcue.video_transcription.transcriber import release_session_model
from classcue.recall_analysis.early_extraction import early_analysis


DIRECTORY_NOTICE = "该文件夹或其子文件夹包含非视频文件，请移除非视频文件后再处理。"
DONE = {"completed", "skipped"}
UNCONFIRMED_DUPLICATE = "导入时才识别到库内已有复习资料的视频，已保留结果。请在视频库选择该视频并单独发起重新转写。"
LOGGER = get_logger("video_processing.batch")


class BatchCheckpointError(RuntimeError):
    """The next step cannot start without saving batch progress."""


def update_combined_entry(entry: dict, modes: list[str]) -> None:
    errors = entry.get("step_errors", {})
    entry["error"] = "；".join(filter(None, [*errors.values(), entry.get("ai_waiting")]))
    if errors:
        entry["status"] = "failed"
    elif entry.get("ai_waiting"):
        entry["status"] = "pending_ai"
    elif not all(mode in entry.get("completed_modes", []) for mode in modes):
        # The transcription pass records whether the subtitles still need work.
        entry["status"] = "pending_asr" if entry.get("status") == "pending_asr" else "pending_ai"
    elif not entry.get("ppt_result"):
        entry["status"] = "pending_ppt"
    elif entry["ppt_result"]["status"] == "skipped" and all(mode in entry.get("reused_modes", []) for mode in modes):
        entry["status"] = "skipped"
    else:
        entry["status"] = "completed"


def batch_has_pending_slides(entry: dict) -> bool:
    return (
        bool(entry.get("video_id")) and entry["status"] not in DONE
        and not entry.get("retranscription_unconfirmed_duplicate")
        and not entry.get("ppt_result") and not entry.get("step_errors", {}).get("slides")
    )


def _restore_completed_analysis(store, entry, modes, schemes):
    attempt = entry.get("analysis_in_progress")
    if not attempt or attempt["mode"] not in modes or attempt["input"] is None:
        return
    video_id = entry["video_id"]
    if batch_transcript_input(store, video_id) != attempt["input"]:
        return
    mode = attempt["mode"]
    run = store.get_analysis_run(video_id, mode)
    if (run and run["status"] == "completed" and run["experiment_id"] == attempt["experiment_id"]
            and run["scheme_revision"] == schemes.get(mode, {}).get("revision", 0)):
        completed = entry.setdefault("completed_modes", [])
        if mode not in completed:
            completed.append(mode)
        entry.pop("analysis_in_progress")
        if all(mode in completed for mode in modes):
            entry.get("step_errors", {}).pop("ai", None)
            entry.pop("ai_waiting", None)
            update_combined_entry(entry, modes)


def preview_directories(paths: list[str]) -> dict:
    results = []
    seen = set()
    roots = [Path(raw).expanduser().absolute() for raw in paths]
    # Selecting both an ancestor and its child imports the tree once.
    roots = [root for root in roots if not any(
        other != root and other in root.parents for other in roots
    )]
    for root in roots:
        row = {
            "path": str(root), "video_count": 0, "non_video_count": 0,
            "subfolder_count": 0, "examples": [], "valid": False, "error": "",
        }
        videos, directories = [], []
        try:
            key = source_directory_key(root)
            if key in seen:
                continue
            seen.add(key)
            if root.resolve() != root or root.is_symlink():
                raise ValueError("请选择真实文件夹，不能使用符号链接或目录联接")
            if not root.is_dir():
                raise ValueError("文件夹不存在")
            pending = [root]
            while pending:
                directory = pending.pop()
                directories.append(str(directory))
                children = sorted(directory.iterdir(), key=lambda child: child.name.casefold())
                for child in children:
                    # Never follow links/junctions, even if they point at videos.
                    linked = child.is_symlink() or child.resolve() != child
                    if not linked and child.is_dir():
                        row["subfolder_count"] += 1
                        pending.append(child)
                    elif not linked and child.is_file() and child.suffix.lower() in SUPPORTED_VIDEO_SUFFIXES:
                        videos.append(str(child))
                        row["video_count"] += 1
                        continue
                    else:
                        row["non_video_count"] += 1
                        if len(row["examples"]) < 5:
                            row["examples"].append(str(child.relative_to(root)))
            if row["non_video_count"]:
                row["error"] = DIRECTORY_NOTICE
            elif not videos:
                row["error"] = "该文件夹没有支持的视频文件"
            else:
                row["valid"] = True
        except (OSError, ValueError) as exc:
            row["error"] = str(exc)
        row["videos"] = sorted(videos)
        row["directories"] = directories
        results.append(row)
    return {"valid": bool(results) and all(row["valid"] for row in results), "folders": results}


def make_batch(preview: dict, options: dict, registered: list[dict] | None = None) -> dict:
    entries = [
        {"source_path": path, "source_root": folder["path"], "video_id": None,
         "status": "pending_import", "error": ""}
        for folder in preview["folders"] for path in folder["videos"]
    ]
    entries.extend(registered or [])
    if options.get("force_retranscribe"):
        entries = [{**entry, "status": "pending_asr"} if entry["video_id"] else entry for entry in entries]
    return {
        "kind": "batch", "version": 2, "options": options, "entries": entries,
        "source_directories": [
            {"path": path, "root": folder["path"]}
            for folder in preview["folders"] for path in folder.get("directories", [folder["path"]])
        ],
        "folders": [], "items": [], "api_error": "", "current_index": None,
    }


def batch_entry_needs_retranscription(entry: dict, force_retranscribe: bool) -> bool:
    return force_retranscribe and not entry.get("retranscribed", False)


def batch_transcript_input(store: VideoStore, video_id: int, *, replacing: bool = False) -> dict | None:
    try:
        return store.transcript_input(video_id, replacing=replacing)
    except (OSError, ValueError):
        return None


def batch_transcript_conflict(store: VideoStore, entry: dict, published: dict | None) -> str:
    expected = published if published is not None else entry.get("retranscription_input")
    if expected is None:
        return ""
    if batch_transcript_input(store, entry["video_id"], replacing="review" in expected) != expected:
        return "视频或字幕在批次提交后已改变，保留当前结果"
    return ""


def initialize_batch_retranscription(store: VideoStore, state: dict, job_id: str) -> None:
    if not state.get("options", {}).get("force_retranscribe"):
        return
    state.setdefault("retranscription_origin", job_id)
    for entry in state["entries"]:
        if not entry.get("video_id") or entry["status"] in DONE or entry["status"] == "failed":
            continue
        if state["version"] == 3 and "transcribe" not in entry["operations"]:
            continue
        if "retranscription_input" not in entry:
            if snapshot := batch_transcript_input(store, entry["video_id"], replacing=not entry.get("retranscribed")):
                entry["retranscription_input"] = snapshot


def batch_entry_needs_transcription(store: VideoStore, entry: dict, force_retranscribe: bool) -> bool:
    video_id = entry.get("video_id")
    if "operations" in entry:
        step = next((step for step in entry["steps"] if step["name"] == "transcribe"), None)
        if not step or step["status"] in DONE or entry.get("duplicate") or entry.get("skipped_by_user"):
            return False
        video_id = video_id or entry.get("matched_video_id")
    return (
        batch_entry_needs_retranscription(entry, force_retranscribe)
        or not video_id
        or not store.has_transcript(video_id)
    )


def _reconcile_entry_status(entry: dict, store: VideoStore, video, modes: list[str], schemes: dict | None) -> None:
    """Refresh a stale batch entry after the video was repaired outside this batch."""
    video_id = int(entry["video_id"])
    if video["status"] == "review_ready" and (
        not modes or all(
            (run := store.get_analysis_run(video_id, mode)) is not None
            and run["status"] == "completed"
            and run["scheme_revision"] == (schemes or {}).get(mode, {}).get("revision", 0)
            for mode in modes
        )
    ):
        entry.update(status="completed", error="")


def batch_pending_entries(
    state: dict, store: VideoStore | None, *, source_job_id: str | None = None,
) -> list[tuple[dict, str]]:
    """Reconcile and list unfinished entries with any reason they cannot run."""
    options = state.get("options", {})
    process_transcript = state.get("process_transcript", True)
    combined = process_transcript and state.get("extract_slides")
    modes = options.get("analysis_modes") or ([options["analysis_mode"]] if options.get("analysis_mode") else [])
    force_retranscribe = options.get("force_retranscribe", False)
    origin = state.get("retranscription_origin") or source_job_id
    publications = store.batch_transcript_publications(origin) if store is not None and force_retranscribe and origin else {}
    pending = []
    entries = state.get("entries", [])
    for entry in entries:
        if state.get("version") == 3:
            if store is not None:
                selected_batch.reconcile_entry(store, entry, publications, options, state.get("slide_root"))
            if entry["status"] not in DONE:
                blocked = ""
                if entry.get("retranscription_unconfirmed_duplicate"):
                    blocked = UNCONFIRMED_DUPLICATE
                elif any(step.get("error") == selected_batch.CHANGED_TRANSCRIPT for step in entry["steps"]):
                    # Independent steps can still run on a successor.
                    if all(step["status"] in DONE or step.get("error") == selected_batch.CHANGED_TRANSCRIPT
                           for step in entry["steps"]):
                        blocked = selected_batch.CHANGED_TRANSCRIPT
                if not blocked and store is not None:
                    video = store.get_video(entry["video_id"]) if entry.get("video_id") else None
                    blocked = _entry_retry_error(store, entry, video)
                pending.append((entry, blocked))
            continue
        if entry["status"] in DONE:
            continue
        if entry.get("retranscription_unconfirmed_duplicate"):
            pending.append((entry, UNCONFIRMED_DUPLICATE))
            continue
        video_id = entry.get("video_id")
        video = store.get_video(int(video_id)) if store is not None and video_id else None
        if force_retranscribe and video is not None:
            published = publications.get(video_id)
            if error := batch_transcript_conflict(store, entry, published):
                entry.update(status="failed", error=error)
                pending.append((entry, error))
                continue
            if published is not None and not entry.get("retranscribed"):
                entry["retranscribed"] = True
                if combined:
                    entry.setdefault("completed_modes", []).clear()
                    entry.pop("reused_modes", None)
                if entry["status"] != "pending_ppt":
                    entry.update(status="pending_ai", error="")
        if batch_entry_needs_retranscription(entry, force_retranscribe):
            if entry["status"] == "pending_ai":
                entry["status"] = "pending_asr"
        elif process_transcript and video is not None:
            if combined:
                _restore_completed_analysis(store, entry, modes, options.get("analysis_schemes", {}))
            if not state.get("extract_slides") or (
                entry.get("ppt_result") and not entry.get("ppt_deferred_images")
                and not entry.get("analysis_in_progress")
            ):
                _reconcile_entry_status(entry, store, video, modes, options.get("analysis_schemes"))
                if combined and entry["status"] == "completed":
                    entry.pop("step_errors", None)
                    entry.pop("ai_waiting", None)
        if entry["status"] not in DONE:
            pending.append((entry, _entry_retry_error(store, entry, video) if store is not None else ""))
    return pending


def _entry_retry_error(store: VideoStore, entry: dict, video) -> str:
    def is_file(path: str) -> bool:
        try:
            return bool(path) and Path(path).is_file()
        except (OSError, ValueError):
            return False

    if entry.get("video_id"):
        if video is None:
            return "视频记录已删除"
        return "" if is_file(video["video_path"]) else "视频文件已被移动或删除"

    # An interrupted import can have registered a verified copy before its
    # entry got a video ID. The importer checks the hash again when it resumes.
    if entry.get("source_root") and entry.get("source_path"):
        if is_file(entry["source_path"]):
            return ""
        if (digest := entry.get("content_hash")) and "operations" not in entry:
            existing = store.get_video_by_hash(digest)
            if existing is not None and is_file(existing["video_path"]):
                return ""
    return "待导入视频已被移动或删除"


def batch_summary(state: dict, store: VideoStore | None = None, *, source_job_id: str | None = None) -> dict:
    pending = batch_pending_entries(state, store, source_job_id=source_job_id)
    if state.get("version") == 3:
        return selected_batch.selected_summary(state, pending)
    counts = Counter(entry["status"] for entry in state.get("entries", []))
    combined = state.get("process_transcript", True) and state.get("extract_slides")
    awaiting_ai = counts["pending_ai"]
    pending_ppt = counts["pending_ppt"]
    if combined:
        awaiting_ai += sum(bool(entry.get("ai_waiting")) for entry, _ in pending if entry["status"] == "failed")
        pending_ppt = sum(
            batch_has_pending_slides(entry) and not error for entry, error in pending
        )
    return {
        "total": len(state.get("entries", [])),
        "completed": counts["completed"], "skipped": counts["skipped"],
        "failed": counts["failed"], "awaiting_ai": awaiting_ai,
        **({"pending_ppt": pending_ppt} if state.get("extract_slides") else {}),
        "pending_asr": counts["pending_asr"] + counts["pending_import"],
        "retryable": sum(not error for _, error in pending),
    }


def normalize_batch(request: dict, store: VideoStore, *, restore_completed: bool = True) -> dict:
    if request.get("version") in {2, 3}:
        return request
    entries = []
    for video_id, _path in request.get("items", []):
        video = store.get_video(int(video_id))
        options = request.get("options", {})
        modes = options.get("analysis_modes") or [options.get("analysis_mode", "medium_recall")]
        previous = [store.get_analysis_run(int(video_id), mode) for mode in modes]
        force_retranscribe = options.get("force_retranscribe", False)
        completed = (
            restore_completed and not force_retranscribe and video is not None and video["status"] == "review_ready"
            and all(run is not None and run["status"] == "completed" for run in previous)
        )
        entries.append({
            "video_id": int(video_id), "source_path": "", "source_root": "",
            "status": "completed" if completed else
            "pending_ai" if not force_retranscribe and store.has_transcript(int(video_id)) else "pending_asr",
            "error": "", "label": video["filename"] if video else str(video_id),
            "video_path": video["video_path"] if video else "",
        })
    return {**request, "version": 2, "entries": entries, "folders": [], "api_error": "", "current_index": None}


def run_web_batch(
    store: VideoStore, state: dict, options, *,
    save: Callable[[], None], update, should_cancel, import_video, judge_factory, slide_step=None,
    assign_slide_images=None, slide_cached=None, analysis_cache=None,
) -> dict:
    entries = state["entries"]
    process_transcript = state.get("process_transcript", True)
    combined = process_transcript and slide_step is not None
    selected = state.get("version") == 3
    report_job = update
    persistence_failure = None

    def update(value, message, stage):
        nonlocal persistence_failure
        if persistence_failure is not None:
            raise persistence_failure
        try:
            report_job(value, message, stage)
        except sqlite3.Error as exc:
            persistence_failure = BatchCheckpointError("无法保存批处理进度，已停止本次运行")
            raise persistence_failure from exc

    def checkpoint():
        if persistence_failure is not None:
            raise persistence_failure
        state["items"] = [
            [entry["video_id"], entry.get("video_path", "")]
            for entry in entries if entry.get("video_id")
        ]
        try:
            save()
        except (ProcessingCancelled, ResourcePaused):
            raise
        except Exception as exc:
            raise BatchCheckpointError("无法保存批处理进度，已停止本次运行") from exc

    def stop():
        if persistence_failure is not None:
            raise persistence_failure
        if should_cancel():
            raise ProcessingCancelled("用户已请求停止批处理")

    def release_transcript_claim(video_id, video):
        if video_id:
            try:
                status = "review_ready" if video and video["status"] == "review_ready" else "transcribed"
                store.set_status_if_processing(video_id, status if store.has_transcript(video_id) else "failed")
            except Exception as exc:
                log_exception(LOGGER, "Could not release the batch video claim", exc=exc, video_id=video_id)

    # Validate every still-unimported source before any move, including a resumed import.
    roots = list(dict.fromkeys(
        entry["source_root"] for entry in entries
        if entry["status"] == "pending_import" and Path(entry["source_path"]).is_file()
    ))
    if roots:
        inspection = preview_directories(roots)
        if not inspection["valid"]:
            raise ValueError("；".join(row["error"] for row in inspection["folders"] if not row["valid"]))

    folder_ids = {}
    known_folder_ids = {folder["folder_id"] for folder in state["folders"]}

    def ensure_folder(source: Path, root: Path) -> int:
        key = str(source)
        if key in folder_ids:
            return folder_ids[key]
        if source != root and root not in source.parents:
            raise ValueError("视频路径不在所选文件夹内")
        parent_id = ensure_folder(source.parent, root) if source != root else None
        folder_id = store.import_folder(source, parent_id)
        folder_ids[key] = folder_id
        if folder_id not in known_folder_ids:
            state["folders"].append({
                "folder_id": folder_id, "name": store.get_folder(folder_id)["name"],
                "path": str(source),
            })
            known_folder_ids.add(folder_id)
        return folder_id

    if any(entry["status"] == "pending_import" for entry in entries):
        # Persist empty directories as well as the directories containing videos.
        for directory in state.get("source_directories", []):
            stop()
            ensure_folder(Path(directory["path"]), Path(directory["root"]))
        checkpoint()

    for index, entry in enumerate(entries):
        if entry["status"] != "pending_import":
            continue
        stop()
        state["current_index"] = index
        source = Path(entry["source_path"])
        try:
            update(0, f"{source.name}：正在保存到视频库", "importing")
            folder_id = ensure_folder(source.parent, Path(entry["source_root"]))
            entry["folder_id"] = folder_id
            verified_source = None
            legacy_confirmation = entry.get("legacy_import_confirmation")
            if source.is_file():
                verified_source = hash_video_source(store, source)
                if legacy_confirmation and legacy_confirmation["media"] != [
                    verified_source[1].st_size, verified_source[1].st_mtime_ns,
                ]:
                    raise ValueError("待导入视频在确认后已变化，保留当前结果")
                expected_hash = entry.get("content_hash") if options.force_retranscribe or selected else None
                if expected_hash and verified_source[0] != expected_hash:
                    raise ValueError("待导入视频在确认后已变化，保留当前结果")
                entry["content_hash"] = verified_source[0]
                checkpoint()
                if _file_identity(source.stat()) != _file_identity(verified_source[1]):
                    raise ValueError("视频在校验后发生变化，请重新导入")
            existing = store.get_video_by_hash(entry.get("content_hash", ""))
            registration_source = source
            if not source.is_file():
                # In a selected batch a planned hash cannot authorize processing
                # an existing library video. The registration callback persists
                # the verified ID and operations before the importer can move it.
                if selected or existing is None:
                    raise ValueError("待导入视频已被移动或删除")
                registration_source = Path(existing["video_path"])
                verified_source = hash_video_source(store, registration_source)
                if verified_source[0] != entry["content_hash"]:
                    raise ValueError("已有视频库文件校验失败，未恢复导入")

            def registered(video_id):
                if existing is None:
                    store.set_video_folder(video_id, folder_id)
                entry.update(video_id=video_id, status="pending_asr" if process_transcript else "pending_ppt")
                entry["video_path"] = store.get_video(video_id)["video_path"]
                if selected:
                    previous = next((item for item in entries if item is not entry and item.get("video_id") == video_id
                                     and not item.get("duplicate")), None)
                    target = previous if previous is not None else entry
                    if options.force_retranscribe and "transcribe" in entry["operations"] and not (
                        "retranscription_input" in target
                    ):
                        snapshot = store.transcript_input(video_id, replacing=True)
                        if existing is not None and (snapshot["revision"] is not None or snapshot["has_review"]):
                            if "retranscription_input" in entry:
                                target["retranscription_input"] = entry["retranscription_input"]
                            else:
                                target.update(status="failed", error=UNCONFIRMED_DUPLICATE,
                                              retranscription_unconfirmed_duplicate=True)
                        else:
                            target["retranscription_input"] = snapshot
                    if "analyze" in entry["operations"] and "analysis_input" in entry:
                        target.setdefault("analysis_input", entry["analysis_input"])
                    selected_batch.set_operations(target, {*target["operations"], *entry["operations"]})
                    if target.get("retranscription_unconfirmed_duplicate"):
                        step = next(step for step in target["steps"] if step["name"] == "transcribe")
                        step.update(status="failed", error=UNCONFIRMED_DUPLICATE)
                        selected_batch.refresh_entry(target)
                    if previous is not None:
                        entry["duplicate"] = True
                        selected_batch.refresh_entry(entry)
                elif options.force_retranscribe and state.get("retranscription_origin"):
                    snapshot = store.transcript_input(video_id, replacing=True)
                    if legacy_confirmation:
                        acknowledged = legacy_confirmation["input"] if legacy_confirmation["video_id"] == video_id else None
                        if acknowledged is not None:
                            snapshot = acknowledged
                        elif snapshot["revision"] is not None or snapshot["has_review"]:
                            entry.update(status="failed", error=UNCONFIRMED_DUPLICATE,
                                         retranscription_unconfirmed_duplicate=True)
                    entry.setdefault("retranscription_input", snapshot)
                checkpoint()

            _id, _path, _exists, warning = import_video(
                registration_source, on_registered=registered, _verified_source=verified_source,
            )
            entry["warning"] = warning or ""
            if not selected and entry["status"] != "failed" and any(
                previous.get("video_id") == entry["video_id"] for previous in entries[:index]
            ):
                entry["status"] = "skipped"
            checkpoint()
        except (ProcessingCancelled, ResourcePaused, BatchCheckpointError):
            raise
        except Exception as exc:
            entry.update(status="failed", error=redact_text(exc))
            checkpoint()

    if state.get("import_only"):
        state["current_index"] = None
        checkpoint()
        imported = sum(1 for entry in entries if entry.get("video_id"))
        failed = sum(1 for entry in entries if entry.get("status") == "failed")
        message = f"已导入 {imported} 个视频，尚未开始处理"
        if failed:
            message += f"，{failed} 个视频导入失败"
        return {"job_status": "completed", "message": message, "committed": True}

    if selected:
        selected_batch.run_selected_steps(
            store, state, options, save=checkpoint, update=update, stop=stop, should_cancel=should_cancel,
            judge_factory=judge_factory, slide_step=slide_step, slide_cached=slide_cached, analysis_cache=analysis_cache,
            checkpoint_error=BatchCheckpointError,
        )
        summary = batch_summary(state)
        waiting = summary["awaiting_ai"] > 0
        status = "awaiting_api" if waiting else "completed"
        message = (f"批处理结束：{summary['completed']} 个完成，{summary['skipped']} 个跳过，"
                   f"{summary['failed']} 个失败，{summary['awaiting_ai']} 个待 AI")
        committed = summary["retryable"] == 0
        try:
            update(1, message, status)
        except ProcessingCancelled:
            if not committed:
                raise
        return {"job_status": status, "message": message, "summary": summary, "committed": committed}

    judges = {}
    modes = options.analysis_modes or [options.analysis_mode]
    state["api_error"] = ""
    origin = state.get("retranscription_origin")
    publications = store.batch_transcript_publications(origin) if origin else {}
    transcript_share = 2 / 3 if combined else 1
    resume_slides = combined and state.get("batch_phase") == "slides"
    if combined and not resume_slides:
        state["batch_phase"] = "transcript"
        state["current_index"] = None
        checkpoint()
        update(0, "正在处理字幕和 AI 分析", "batch_transcript")

    def process_slides():
        slide_publications = store.batch_transcript_publications(origin) if origin else {}
        state["current_index"] = None
        state["batch_phase"] = "slides"
        checkpoint()
        stop()
        release_session_model()
        update(transcript_share, "正在处理 PPT", "batch_slides")
        for index, entry in enumerate(entries):
            if not batch_has_pending_slides(entry):
                continue
            stop()
            state["current_index"] = index
            video_id = entry["video_id"]
            step_errors = entry.setdefault("step_errors", {})
            if entry["status"] == "failed" and not step_errors and entry.get("error"):
                step_errors["transcribe"] = entry["error"]
            expected = entry.get("subtitle_input")
            changed = expected is not None and batch_transcript_input(store, video_id) != expected
            error = batch_transcript_conflict(store, entry, slide_publications.get(video_id)) if origin else ""
            if changed or error:
                error = error or "视频或字幕在批次提交后已改变，保留当前结果"
                step_errors["transcribe"] = error
                entry.pop("ai_waiting", None)
                update_combined_entry(entry, modes)
                checkpoint()
                continue
            label = entry.get("label") or str(video_id)
            checkpoint()

            def report_ppt(value, message, stage=None):
                fraction = (index + min(1, max(0, value))) / len(entries)
                update(transcript_share + fraction * (1 - transcript_share),
                       f"{label}：{message}", stage or "slide_extract")

            try:
                report_ppt(0, "正在提取 PPT")
                # Updating old question images would invalidate the confirmed replacement.
                defer_images = batch_entry_needs_retranscription(entry, options.force_retranscribe)
                result = slide_step(video_id, report_ppt, should_cancel, assign_images=not defer_images)
                # Extraction can commit screenshots before cancellation stops
                # local image assignment. On retry, the slide cache serves them.
                stop()
            except ResourcePaused as exc:
                exc.resume_request = state
                checkpoint()
                raise
            except (ProcessingCancelled, BatchCheckpointError):
                raise
            except Exception as exc:
                if persistence_failure is not None:
                    raise persistence_failure from exc
                step_errors["slides"] = f"PPT 提取失败：{redact_text(getattr(exc, 'detail', exc))}"
            else:
                entry["ppt_result"] = {
                    "name": "slides", "status": "skipped" if result.get("status") == "cached" else "completed",
                    "count": result.get("count", 0),
                }
                step_errors.pop("slides", None)
                if defer_images:
                    entry["ppt_deferred_images"] = True
            update_combined_entry(entry, modes)
            checkpoint()

    try:
        for index, entry in enumerate(() if resume_slides else entries):
            if entry.get("video_id") and any(
                previous.get("video_id") == entry["video_id"] for previous in entries[:index]
            ):
                entry["status"] = "skipped"
                checkpoint()
            if entry["status"] in DONE or entry["status"] == "failed":
                continue
            stop()
            state["current_index"] = index
            checkpoint()
            video_id = entry.get("video_id")
            video = store.get_video(video_id) if video_id else None
            label = video["filename"] if video else Path(entry.get("source_path", "")).name or str(video_id)
            entry["label"] = label
            if video:
                entry["video_path"] = video["video_path"]

            def report(value, message):
                if combined:
                    value *= .55
                update(transcript_share * (index + min(1, max(0, value))) / len(entries),
                       f"{label}：{message}", None)

            def extract_ppt():
                if not slide_step or entry.get("ppt_result"):
                    return ""
                entry.update(status="pending_ppt", error="")
                checkpoint()

                def report_ppt(value, message, stage=None):
                    fraction = min(1, max(0, value))
                    update((index + fraction) / len(entries), f"{label}：{message}", stage or "slide_extract")

                try:
                    report_ppt(0, "正在提取 PPT")
                    result = slide_step(video_id, report_ppt, should_cancel)
                except (ProcessingCancelled, ResourcePaused, BatchCheckpointError):
                    raise
                except Exception as exc:
                    return f"PPT 提取失败：{redact_text(getattr(exc, 'detail', exc))}"
                entry["ppt_result"] = {
                    "name": "slides", "status": "skipped" if result.get("status") == "cached" else "completed",
                    "count": result.get("count", 0),
                }
                checkpoint()
                return ""

            ai_stage = False
            early_scope = ExitStack()
            if combined:
                entry.pop("ai_waiting", None)
                step_errors = entry.setdefault("step_errors", {})
                step_errors.pop("transcribe", None)
                step_errors.pop("ai", None)
            try:
                if video is None:
                    raise ValueError("视频记录已删除")
                if entry.get("retranscription_unconfirmed_duplicate"):
                    raise ValueError(UNCONFIRMED_DUPLICATE)
                if not Path(video["video_path"]).is_file():
                    raise ValueError("视频文件已被移动或删除")
                if origin:
                    published = publications.get(video_id)
                    if error := batch_transcript_conflict(store, entry, published):
                        raise ValueError(error)
                    if published is not None and not entry.get("retranscribed"):
                        entry["retranscribed"] = True
                        if combined:
                            entry.setdefault("completed_modes", []).clear()
                            entry.pop("reused_modes", None)
                needs_retranscription = batch_entry_needs_retranscription(entry, options.force_retranscribe)
                if needs_retranscription and origin and "retranscription_input" not in entry:
                    entry["retranscription_input"] = store.transcript_input(video_id, replacing=True)
                    checkpoint()
                if combined and not needs_retranscription:
                    _restore_completed_analysis(store, entry, modes, options.analysis_schemes)
                completed_modes = entry.setdefault("completed_modes", [])
                if not process_transcript:
                    ppt_error = extract_ppt()
                    entry.update(status="failed" if ppt_error else entry["ppt_result"]["status"], error=ppt_error)
                    checkpoint()
                    continue
                if combined:
                    needs_asr = needs_retranscription or not store.has_transcript(video_id)
                    if not needs_asr and entry.get("subtitle_input") is not None:
                        if batch_transcript_input(store, video_id) != entry["subtitle_input"]:
                            completed_modes.clear()
                            entry.pop("reused_modes", None)
                    if not needs_asr and all(mode in completed_modes for mode in modes):
                        if entry.get("ppt_deferred_images"):
                            assign_slide_images(video_id, should_cancel)
                            stop()
                            entry.pop("ppt_deferred_images")
                        if video["status"] in {"processing", "failed", "transcribed"}:
                            store.set_status(video_id, "review_ready")
                        update_combined_entry(entry, modes)
                        checkpoint()
                        continue
                    entry.update(status="pending_asr" if needs_asr else "pending_ai", error="")
                    checkpoint()
                groups = {"custom": {"用户关键词": options.keywords}} if options.keywords else None
                early_error = None
                if (
                    not state["api_error"]
                    and get_model(options.asr_model_id or selected_model_id()).engine == "firered"
                ):
                    try:
                        if modes[0] not in judges:
                            judges[modes[0]] = judge_factory(modes[0])
                        early_scope.enter_context(early_analysis(
                            judges[modes[0]], store, video_id,
                            asr_model_id=options.asr_model_id,
                            force_retranscribe=needs_retranscription,
                            should_stop=should_cancel,
                            use_keyword_prefilter=options.use_keyword_prefilter,
                            trigger_groups=groups, filter_formula_noise=options.filter_formula_noise,
                            filter_formula=options.filter_formula,
                        ))
                    except (ProcessingCancelled, ResourcePaused, BatchCheckpointError):
                        raise
                    except Exception as exc:
                        # Invalid/unavailable API settings must not prevent ASR.
                        early_error = exc
                if needs_retranscription:
                    retranscribe_video(
                        store, video_id, options.asr_model_id, progress=report,
                        should_stop=should_cancel, qwen_options=options.qwen_options.model_dump(),
                        **({"batch_origin": origin, "expected_input": entry["retranscription_input"]} if origin else {}),
                    )
                    entry["retranscribed"] = True
                    entry.setdefault("completed_modes", []).clear()
                    entry.pop("reused_modes", None)
                    checkpoint()
                prepare_video_for_analysis(
                    store, video_id, progress=report, analysis_mode=options.analysis_mode,
                    asr_model_id=options.asr_model_id, should_stop=should_cancel,
                    qwen_options=options.qwen_options.model_dump(), skip_completed=False,
                )
                entry.update(status="pending_ai", error="")
                if combined:
                    entry["subtitle_input"] = batch_transcript_input(store, video_id)
                ai_stage = True
                checkpoint()
                if combined and entry.get("ppt_deferred_images"):
                    assign_slide_images(video_id, should_cancel)
                    stop()
                    entry.pop("ppt_deferred_images")
                    checkpoint()
                if early_error is not None and (not combined or api_failure(early_error, exclude_input_errors=True) is not None):
                    raise early_error
                if state["api_error"]:
                    store.set_status(video_id, "review_ready" if video["status"] == "review_ready" else "transcribed")
                    if combined:
                        entry["ai_waiting"] = state["api_error"]
                        update_combined_entry(entry, modes)
                        checkpoint()
                    update(transcript_share * (index + 1) / len(entries),
                           f"{label}：字幕已保存，API 暂不可用，继续剩余 ASR", None)
                    continue
                outcomes = []
                for mode_index, mode in enumerate(modes):
                    stop()
                    if mode in completed_modes:
                        continue
                    if mode not in judges:
                        judges[mode] = judge_factory(mode)
                    def record_publication(published_video, published_mode, experiment_id):
                        if published_video != video_id or published_mode != mode:
                            return
                        entry["analysis_in_progress"] = {
                            "mode": mode, "input": batch_transcript_input(store, video_id),
                            "experiment_id": experiment_id,
                        }
                        checkpoint()
                    with before_analysis_publication(record_publication if combined else None):
                        outcome, _count = analyze_prepared_video_once(
                            store, video_id, judges[mode],
                            progress=lambda value, message: update(
                                transcript_share * (index + (.55 + .45 * (mode_index + value) / len(modes)
                                                             if combined else (mode_index + value) / len(modes))) / len(entries),
                                f"{label}：{message}", None,
                            ),
                            use_keyword_prefilter=options.use_keyword_prefilter, trigger_groups=groups,
                            analysis_mode=mode, filter_formula_noise=options.filter_formula_noise,
                            filter_formula=options.filter_formula, should_stop=should_cancel,
                        )
                    outcomes.append(outcome)
                    completed_modes.append(mode)
                    if combined and outcome == "skipped":
                        entry.setdefault("reused_modes", []).append(mode)
                    entry.pop("analysis_in_progress", None)
                    checkpoint()
                if combined:
                    update_combined_entry(entry, modes)
                else:
                    entry["status"] = "skipped" if outcomes and all(value == "skipped" for value in outcomes) else "completed"
                checkpoint()
            except ResourcePaused as exc:
                if video and video["status"] != "resource_paused":
                    entry["video_status_before_pause"] = video["status"]
                exc.resume_request = state
                checkpoint()
                raise
            except ProcessingCancelled:
                store.mark_interrupted_video_failed(video_id) if video_id else None
                checkpoint()
                raise
            except BatchCheckpointError:
                release_transcript_claim(video_id, video)
                raise
            except Exception as exc:
                if persistence_failure is not None:
                    release_transcript_claim(video_id, video)
                    raise persistence_failure from exc
                failure = api_failure(exc, exclude_input_errors=combined) if ai_stage else None
                if failure is not None:
                    state["api_error"] = redact_text(exc)
                    entry.update(status="pending_ai", error=state["api_error"])
                    if combined:
                        entry["ai_waiting"] = state["api_error"]
                        update_combined_entry(entry, modes)
                    store.set_status(video_id, "review_ready" if video["status"] == "review_ready" else "transcribed")
                    report(1, "API 暂不可用，字幕已保存；继续剩余 ASR")
                else:
                    ppt_failed = entry["status"] == "pending_ppt"
                    error = redact_text(getattr(exc, "detail", exc))
                    if combined:
                        step_errors["ai" if ai_stage else "transcribe"] = error
                        update_combined_entry(entry, modes)
                    else:
                        entry.update(status="failed", error=f"PPT 提取失败：{error}" if ppt_failed else error)
                    if video_id and not ppt_failed:
                        store.mark_interrupted_video_failed(video_id)
                    report(1, f"处理失败，继续下一个（{entry['error']}）")
                checkpoint()
            finally:
                try:
                    early_scope.close()
                except Exception as exc:
                    log_exception(LOGGER, "Could not close early analysis", exc=exc, video_id=video_id)
        if combined:
            process_slides()
        state["current_index"] = None
        state.pop("batch_phase", None)
        checkpoint()
        summary = batch_summary(state)
        waiting = summary["awaiting_ai"] > 0
        message = (
            f"字幕已保存，等待 AI 恢复：{summary['awaiting_ai']} 个待 AI，{summary['failed']} 个失败"
            if waiting else
            f"批处理结束：{summary['completed']} 个完成，{summary['skipped']} 个跳过，{summary['failed']} 个失败"
        )
        # With nothing retryable left, every result this batch owed is already
        # durably published; a cancellation arriving only now cannot prevent anything.
        committed = summary["retryable"] == 0
        try:
            update(1, message, "awaiting_api" if waiting else "completed")
        except ProcessingCancelled:
            if not committed:
                raise
        return {
            "job_status": "awaiting_api" if waiting else "completed",
            "message": message, "summary": summary, "committed": committed,
        }
    finally:
        for judge in judges.values():
            try:
                judge.close()
            except Exception as exc:
                log_exception(LOGGER, "Could not close the batch analysis client", exc=exc)
