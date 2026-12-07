"""Execute the explicitly selected operations in a persistent video batch.
按阶段执行批次内每条视频明确选择的操作，并记录续跑证据。
"""

from collections import Counter
import hashlib
import json
from pathlib import Path

from classcue.ai_connection.failure import api_failure
from classcue.diagnostics import get_logger, log_exception, redact_text
from classcue.recall_analysis.events import before_analysis_publication
from classcue.recall_analysis.exam_point_judge import QUESTION_EXTRACTION_MODE, assign_analysis_images
from classcue.video_processing.control import ProcessingCancelled, ResourcePaused
from classcue.video_processing.pipeline import analyze_prepared_video_once
from classcue.video_transcription.execution import ensure_video_transcript, retranscribe_video
from classcue.video_transcription.transcriber import release_session_model


OPERATIONS = ("transcribe", "extract_slides", "analyze")
PENDING = {"transcribe": "pending_asr", "extract_slides": "pending_ppt", "analyze": "pending_ai"}
DONE = {"completed", "skipped"}
CHANGED_TRANSCRIPT = "视频或字幕在批次提交后已改变，保留当前结果"
LOGGER = get_logger("video_processing.selected_batch")


def transcript_input(store, video_id, *, replacing=False):
    try:
        return store.transcript_input(video_id, replacing=replacing)
    except (OSError, ValueError):
        return None


def replacement_warning(store, entries, options):
    if not options.get("force_retranscribe"):
        return None, {}
    snapshots = {}
    for entry in entries:
        video_id = entry.get("video_id") or entry.get("matched_video_id")
        if video_id and video_id not in snapshots and "transcribe" in entry["operations"]:
            snapshots[video_id] = transcript_input(store, video_id, replacing=True)
    overwrite = {key: snap for key, snap in snapshots.items()
                 if snap and (snap["revision"] is not None or snap["has_review"])}
    if not overwrite:
        return None, snapshots
    scope = [str(store.path.resolve()), options.get("asr_model_id"), overwrite]
    token = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
    return {
        "message": f"重新转写将替换 {len(overwrite)} 个视频的现有字幕及关联复习结果。",
        "confirmation": token,
    }, snapshots


def set_operations(entry, operations):
    steps = {step["name"]: step for step in entry.get("steps", [])}
    entry["operations"] = [name for name in OPERATIONS if name in operations]
    entry["steps"] = [steps.get(name, {"name": name, "status": "pending"})
                      for name in entry["operations"]]
    refresh_entry(entry)


def refresh_entry(entry):
    if entry.get("duplicate") or entry.get("skipped_by_user"):
        entry.update(status="skipped", error="")
        return
    if not entry.get("video_id") or entry.get("blocked_error"):
        return
    steps = entry["steps"]
    failed = [step["error"] for step in steps if step["status"] == "failed"]
    pending = next((step for step in steps if step["status"] not in DONE), None)
    if failed:
        entry.update(status="failed", error="；".join(failed))
    elif pending:
        entry.update(status=PENDING[pending["name"]], error=pending.get("error", ""))
    else:
        status = "completed" if any(step["status"] == "completed" for step in steps) else "skipped"
        entry.update(status=status, error="")


def reopen_entry(entry):
    entry.pop("blocked_error", None)
    for step in entry["steps"]:
        if step["status"] not in DONE:
            step.update(status="pending")
            step.pop("error", None)
    if not entry.get("video_id"):
        entry.update(status="pending_import", error="")
    refresh_entry(entry)


def slide_rows_signature(store, video_id):
    return [[row["id"], row["cache_identity"], row["image_path"], row["image_hash"]]
            for row in store.list_slides(video_id, include_auxiliary=True)]


def reconcile_entry(store, entry, publications, options, slide_root=None):
    if not entry.get("video_id") or entry.get("duplicate") or entry.get("skipped_by_user"):
        return
    steps = {step["name"]: step for step in entry["steps"]}
    if not steps:
        return
    video_id = entry["video_id"]
    current = transcript_input(store, video_id)
    if asr := steps.get("transcribe"):
        if options.get("force_retranscribe"):
            published = publications.get(video_id)
            expected = published if published is not None else entry.get("retranscription_input")
            actual = transcript_input(store, video_id, replacing=True) if published is None else current
            if expected != actual:
                asr.update(status="failed", error=CHANGED_TRANSCRIPT)
            elif published is not None:
                asr.update(status="completed", input=published, error="")
        elif asr["status"] in DONE and asr.get("input") != current:
            asr.update(status="pending", error="")
    if ppt := steps.get("extract_slides"):
        media = [current["hash"], current["media"]] if current is not None else None
        if ppt["status"] in DONE and (ppt["media"] != media
                                      or ppt["rows"] != slide_rows_signature(store, video_id)
                                      or (slide_root and any(
                                          not (Path(slide_root) / row[2]).is_file() for row in ppt["rows"]
                                      ))):
            ppt.update(status="pending", error="")
    if ai := steps.get("analyze"):
        if ai.get("input") != current:
            ai.pop("completed_modes", None)
            ai.pop("reused_modes", None)
            ai.pop("attempt", None)
            if ai["status"] in DONE:
                ai.update(status="pending", error="")
        completed = ai.setdefault("completed_modes", {})
        for mode, experiment_id in list(completed.items()):
            run = store.get_analysis_run(video_id, mode)
            if run is None or run["status"] != "completed" or run["experiment_id"] != experiment_id:
                completed.pop(mode)
                ai.get("reused_modes", {}).pop(mode, None)
                ai.update(status="pending", error="")
        if attempt := ai.get("attempt"):
            mode = attempt["mode"]
            run = store.get_analysis_run(video_id, mode)
            revision = options.get("analysis_schemes", {}).get(mode, {}).get("revision", 0)
            if (mode != QUESTION_EXTRACTION_MODE and run and run["status"] == "completed"
                    and run["experiment_id"] == attempt["experiment_id"]
                    and run["scheme_revision"] == revision):
                completed[mode] = run["experiment_id"]
                ai.pop("attempt")
        modes = options.get("analysis_modes") or [options.get("analysis_mode")]
        if all(mode in completed for mode in modes):
            status = "skipped" if all(ai.get("reused_modes", {}).get(mode) for mode in modes) else "completed"
            ai.update(status=status, error="")
    refresh_entry(entry)


def selected_summary(state, pending):
    counts = Counter(entry["status"] for entry in state["entries"])
    remaining = [(entry, step) for entry, blocked in pending if not blocked
                 for step in entry["steps"] if step["status"] in {"pending", "running"}]
    return {
        "total": len(state["entries"]),
        "completed": counts["completed"], "skipped": counts["skipped"], "failed": counts["failed"],
        "pending_asr": len({id(entry) for entry, step in remaining if step["name"] == "transcribe"}),
        "awaiting_ai": len({id(entry) for entry, step in remaining if step["name"] == "analyze"
                            and entry["status"] == "pending_ai"}),
        **({"pending_ppt": sum(step["name"] == "extract_slides" for _, step in remaining)}
           if state.get("extract_slides") else {}),
        "retryable": sum(not reason for _, reason in pending),
    }


def run_selected_steps(store, state, options, *, save, update, stop, should_cancel, judge_factory,
                       slide_step, slide_cached, analysis_cache, checkpoint_error):
    entries = state["entries"]
    origin = state.get("retranscription_origin")
    publications = store.batch_transcript_publications(origin) if origin else {}
    for entry in entries:
        reconcile_entry(store, entry, publications, state["options"], state.get("slide_root"))
        for step in entry["steps"]:
            if step["status"] == "running":
                step.update(status="pending")
            if (slide_cached and step["name"] == "extract_slides" and step["status"] in DONE
                    and step.get("rows") and not slide_cached(entry["video_id"])):
                step.update(status="pending")
        refresh_entry(entry)

    judges = {}
    modes = options.analysis_modes or [options.analysis_mode]
    trigger_groups = {"custom": {"用户关键词": options.keywords}} if options.keywords else None
    state["api_error"] = ""
    phase_labels = {
        "transcribe": ("transcript", "正在转写字幕", "transcribing"),
        "extract_slides": ("slides", "正在提取 PPT", "slide_extract"),
        "analyze": ("analysis", "正在分析已保存的字幕", "batch_analysis"),
    }

    def analyze(entry, step, report):
        video_id = entry["video_id"]
        current = transcript_input(store, video_id)
        if not current or current["revision"] is None:
            raise ValueError("该视频还没有可复用的字幕，无法开始 AI 分析")
        step["input"] = current
        completed = step.setdefault("completed_modes", {})
        reused = step.setdefault("reused_modes", {})
        for mode in modes:
            stop()
            if mode in completed:
                continue
            cached = analysis_cache(video_id, mode) if analysis_cache else None
            if cached:
                revision = options.analysis_schemes.get(mode, {}).get("revision", 0)
                if cached["scheme_revision"] != revision:
                    store.confirm_analysis_revision(video_id, mode, cached["analysis_signature"], revision)
                assign_analysis_images(mode, store, video_id, should_cancel)
                stop()
                step.pop("attempt", None)
                completed[mode] = cached["experiment_id"]
                reused[mode] = True
                step["count"] = cached["candidate_count"]
                save()
                continue
            if state["api_error"]:
                continue
            if mode not in judges:
                judges[mode] = judge_factory(mode)

            def record_publication(published_video, published_mode, experiment_id):
                if (published_video, published_mode) == (video_id, mode):
                    step["attempt"] = {"mode": mode, "experiment_id": experiment_id}
                    save()

            with before_analysis_publication(record_publication):
                outcome, count = analyze_prepared_video_once(
                    store, video_id, judges[mode], progress=report, analysis_mode=mode,
                    use_keyword_prefilter=options.use_keyword_prefilter, trigger_groups=trigger_groups,
                    filter_formula_noise=options.filter_formula_noise, filter_formula=options.filter_formula,
                    should_stop=should_cancel,
                )
            if mode == QUESTION_EXTRACTION_MODE:
                stop()
            run = store.get_analysis_run(video_id, mode)
            completed[mode] = run["experiment_id"] if run else None
            reused[mode] = outcome == "skipped"
            step.pop("attempt", None)
            step["count"] = count
            save()
        if all(mode in completed for mode in modes):
            store.set_status(video_id, "review_ready")
            step.update(status="skipped" if all(reused.values()) else "completed", error="")
        else:
            step.update(status="pending", error=state["api_error"])

    tasks = [(entry_index, entry, step) for name in OPERATIONS
             for entry_index, entry in enumerate(entries)
             if entry.get("video_id") and not any(entry.get(key) for key in (
                 "duplicate", "skipped_by_user", "blocked_error"))
             for step in entry["steps"] if step["name"] == name and step["status"] == "pending"]
    try:
        for task_index, (entry_index, entry, step) in enumerate(tasks):
            stop()
            name = step["name"]
            phase, caption, stage = phase_labels[name]
            if state.get("batch_phase") != phase:
                if name != "transcribe":
                    release_session_model()
                state["batch_phase"] = phase
            state["current_index"] = entry_index
            video_id = entry["video_id"]
            video = store.get_video(video_id)
            label = entry.get("label") or str(video_id)

            def report(value, message, worker_stage=None):
                update((task_index + min(1, max(0, value))) / len(tasks),
                       f"{label}：{message}", worker_stage or stage)

            step.update(status="running", error="")
            save()
            try:
                report(0, caption, f"batch_{phase}")
                current = transcript_input(store, video_id)
                if video is None or video["is_secondary"] or current is None:
                    raise ValueError("视频文件不可用")
                if name == "transcribe":
                    kwargs = dict(progress=report, should_stop=should_cancel, qwen_options=options.qwen_options.model_dump())
                    if options.force_retranscribe:
                        transcript = retranscribe_video(
                            store, video_id, options.asr_model_id, batch_origin=origin,
                            expected_input=entry["retranscription_input"], **kwargs,
                        )
                    else:
                        transcript = ensure_video_transcript(
                            store, video, asr_model_id=options.asr_model_id, keep_completed_on_stop=True, **kwargs,
                        )
                    step.update(status="completed" if transcript.newly_saved else "skipped",
                                count=transcript.segment_count, input=transcript_input(store, video_id))
                elif name == "extract_slides":
                    result = slide_step(video_id, report, should_cancel)
                    step.update(status="skipped" if result["status"] == "cached" else "completed",
                                count=result.get("count", 0), media=[current["hash"], current["media"]],
                                rows=slide_rows_signature(store, video_id))
                else:
                    asr = next((item for item in entry["steps"] if item["name"] == "transcribe"), None)
                    if asr and asr["status"] not in DONE:
                        step.update(status="pending", error="等待字幕转写")
                    elif asr is None and entry.get("analysis_input") != current:
                        raise ValueError(CHANGED_TRANSCRIPT)
                    elif asr and asr.get("input") != current:
                        raise ValueError(CHANGED_TRANSCRIPT)
                    else:
                        analyze(entry, step, report)
            except ResourcePaused as exc:
                step["status"] = "pending"
                if name == "transcribe" and video is not None:
                    entry["video_status_before_pause"] = video["status"]
                    store.set_status(video_id, "resource_paused")
                exc.resume_request = state
                save()
                raise
            except (ProcessingCancelled, checkpoint_error):
                step["status"] = "pending"
                store.set_status_if_processing(video_id, "transcribed" if store.has_transcript(video_id) else "failed")
                save()
                raise
            except Exception as exc:
                error = redact_text(getattr(exc, "detail", exc))
                if name == "analyze" and api_failure(exc, exclude_input_errors=True) is not None:
                    state["api_error"] = error
                    step.update(status="pending", error=error)
                else:
                    step.update(status="failed", error=error)
                if name == "transcribe":
                    store.set_status_if_processing(video_id, "transcribed" if store.has_transcript(video_id) else "failed")
            refresh_entry(entry)
            save()
        state["current_index"] = None
        state.pop("batch_phase", None)
        save()
    finally:
        for judge in judges.values():
            try:
                judge.close()
            except Exception as exc:
                log_exception(LOGGER, "Could not close the batch analysis client", exc=exc)
