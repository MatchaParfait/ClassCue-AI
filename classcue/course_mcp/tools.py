"""Bounded course operations shared by the authenticated MCP endpoint.

为已认证的课程 MCP 调用提供检索、资料读取及处理任务。
"""

from __future__ import annotations

from collections import Counter
import hashlib
import json
from os.path import normcase
from pathlib import Path
from stat import S_ISREG
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from classcue import course_identity
from classcue.video_transcription.models import selection_snapshot
from classcue.diagnostics import redact_text
from classcue.library_search.unified import LibrarySearch, search_library
from classcue.video_processing.control import ProcessingCancelled
from classcue.playback.links import PREFERRED_PLAYBACK_ORIGIN, playback_url
from classcue.recall_analysis.schemes import ModeId
from classcue.slides.read import encode_mcp_image, list_saved_slides, locate_slide_image


JOB_TYPE = "course_transcribe"
SEQUENCE_TYPE = "course_sequence"
ACTIVE = {"queued", "running", "resource_paused"}
MAX_INTEGER = (1 << 53) - 1
READ_PAGE_BYTES = 512 * 1024


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Page(Arguments):
    query: str = Field(default="", max_length=120)
    limit: int = Field(default=20, ge=1, le=50, strict=True)
    offset: int = Field(default=0, ge=0, le=MAX_INTEGER, strict=True)


class ScopedPage(Page):
    course_id: str | None = Field(default=None, max_length=100)
    subtitle_status: str = Field(default="all", pattern="^(all|available|missing)$")


class Search(Page):
    query: str | None = Field(default=None, min_length=1, max_length=120)
    queries: list[Annotated[str, Field(min_length=1, max_length=120)]] | None = Field(
        default=None, min_length=1, max_length=8)
    course_id: str | None = Field(default=None, max_length=100)
    video_id: int | None = Field(default=None, gt=0, le=MAX_INTEGER, strict=True)
    match_mode: Literal["any", "all"] = "any"
    merge_gap_seconds: int = Field(default=5, ge=0, le=60, strict=True)
    diverse: bool = Field(default=True, strict=True)
    context_seconds: int = Field(default=20, ge=0, le=120, strict=True)

    @model_validator(mode="after")
    def terms(self):
        if (self.query is None) == (self.queries is None):
            raise ValueError("请只提供 query 或 queries 中的一项")
        return self


class BookmarkSearch(Page):
    query: str | None = Field(default=None, min_length=1, max_length=120)
    queries: list[Annotated[str, Field(min_length=1, max_length=120)]] | None = Field(
        default=None, min_length=1, max_length=8)
    course_id: str | None = Field(default=None, max_length=100)
    video_id: int | None = Field(default=None, gt=0, le=MAX_INTEGER, strict=True)
    match_mode: Literal["any", "all"] = "any"
    context_seconds: int = Field(default=30, ge=1, le=120, strict=True)

    @model_validator(mode="after")
    def terms(self):
        if self.query is not None and self.queries is not None:
            raise ValueError("请只提供 query 或 queries 中的一项；省略两者可浏览书签")
        return self


class Video(Arguments):
    video_id: int = Field(gt=0, le=MAX_INTEGER, strict=True)


class Read(Video):
    start_seconds: float = Field(default=0, ge=0, le=1e10, allow_inf_nan=False, strict=True)
    end_seconds: float | None = Field(default=None, gt=0, le=1e10, allow_inf_nan=False, strict=True)
    limit: int = Field(default=10000, ge=1, le=10000, strict=True)
    format: Literal["compact", "detailed"] = "compact"
    max_chars: int = Field(default=32000, ge=1000, le=200000, strict=True)
    offset: int = Field(default=0, ge=0, le=MAX_INTEGER, strict=True)
    transcript_version: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def interval(self):
        if self.end_seconds is not None and self.end_seconds <= self.start_seconds:
            raise ValueError("结束时间必须晚于开始时间")
        if self.offset and not self.transcript_version:
            raise ValueError("继续读取需提供上次返回的 transcript_version")
        return self


class Open(Video):
    start_seconds: float = Field(default=0, ge=0, le=1e10, allow_inf_nan=False, strict=True)


class SlidePage(Video):
    start_seconds: float = Field(ge=0, le=1e10, allow_inf_nan=False, strict=True)
    end_seconds: float = Field(gt=0, le=1e10, allow_inf_nan=False, strict=True)
    limit: int = Field(default=20, ge=1, le=50, strict=True)
    offset: int = Field(default=0, ge=0, le=MAX_INTEGER, strict=True)

    @model_validator(mode="after")
    def interval(self):
        if self.end_seconds <= self.start_seconds:
            raise ValueError("结束时间必须晚于开始时间")
        return self


class SlideImage(Video):
    slide_id: int = Field(gt=0, le=MAX_INTEGER, strict=True)


class AnalysisPage(Arguments):
    video_id: int | None = Field(default=None, gt=0, le=MAX_INTEGER, strict=True)
    video_ids: list[Annotated[int, Field(strict=True, gt=0, le=MAX_INTEGER)]] | None = Field(
        default=None, min_length=1, max_length=500)
    course_id: str | None = Field(default=None, min_length=1, max_length=100)
    analysis_mode: ModeId | None = None
    limit: int = Field(default=1000, ge=1, le=1000, strict=True)
    offset: int = Field(default=0, ge=0, le=MAX_INTEGER, strict=True)

    @model_validator(mode="after")
    def target(self):
        if sum(value is not None for value in (self.video_id, self.video_ids, self.course_id)) != 1:
            raise ValueError("请只提供 video_id、video_ids 或 course_id 中的一项")
        return self


class JobsPage(Arguments):
    status: Literal["all", "active", "finished"] = "all"
    video_id: int | None = Field(default=None, gt=0, le=MAX_INTEGER, strict=True)
    limit: int = Field(default=20, ge=1, le=50, strict=True)
    offset: int = Field(default=0, ge=0, le=MAX_INTEGER, strict=True)


class SemanticScope(Arguments):
    course_id: str | None = Field(default=None, min_length=1, max_length=100)
    video_id: int | None = Field(default=None, gt=0, le=MAX_INTEGER, strict=True)


class SemanticTarget(SemanticScope):
    @model_validator(mode="after")
    def explicit_target(self):
        if self.course_id is None and self.video_id is None:
            raise ValueError("请明确指定需要建立索引的课程或视频")
        return self


class Job(Arguments):
    job_id: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")


class BatchOptions(Arguments):
    analysis_modes: list[ModeId] = Field(default_factory=lambda: ["medium_recall"], min_length=1, max_length=8)
    asr_model_id: str | None = Field(default=None, min_length=1, max_length=100)
    keywords: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(default_factory=list, max_length=50)
    use_keyword_prefilter: bool = Field(default=False, strict=True)
    filter_formula_noise: bool = Field(default=False, strict=True)
    filter_formula: str | None = Field(default=None, max_length=2000)
    force_retranscribe: bool = Field(default=False, strict=True)


BatchOperation = Literal["transcribe", "extract_slides", "analyze"]
BATCH_OPERATIONS: tuple[BatchOperation, ...] = ("transcribe", "extract_slides", "analyze")


class BatchGroup(Arguments):
    course_id: str | None = Field(default=None, min_length=1, max_length=100)
    video_ids: list[Annotated[int, Field(strict=True, gt=0, le=MAX_INTEGER)]] | None = Field(
        default=None, min_length=1, max_length=500)
    input_directory: str | None = Field(default=None, min_length=1, max_length=1000)
    operations: list[BatchOperation] = Field(default_factory=list, max_length=3)
    only_missing: Literal["slides"] | None = None

    @model_validator(mode="after")
    def target(self):
        if sum(value is not None for value in (self.course_id, self.video_ids, self.input_directory)) != 1:
            raise ValueError("每组请只提供 course_id、video_ids 或 input_directory 中的一项")
        if self.input_directory and not Path(self.input_directory).is_absolute():
            raise ValueError("input_directory 必须是用户指定的本机绝对目录")
        if len(set(self.operations)) != len(self.operations):
            raise ValueError("同组处理步骤不能重复")
        if self.only_missing == "slides" and "extract_slides" not in self.operations:
            raise ValueError("only_missing: slides 需要 extract_slides 操作")
        return self


class BatchTarget(Arguments):
    groups: list[BatchGroup] = Field(min_length=1, max_length=20)
    options: BatchOptions = Field(default_factory=BatchOptions)
    import_only: bool = Field(default=False, strict=True)
    expected_recall_revision: int | None = Field(default=None, ge=0, strict=True)

    @model_validator(mode="after")
    def validate_operations(self):
        if self.import_only:
            if any(group.input_directory is None or group.operations for group in self.groups):
                raise ValueError("仅导入需要指定 input_directory，并省略处理步骤")
        elif any(not group.operations for group in self.groups):
            raise ValueError("每组至少需要指定一个处理步骤")
        if self.options.force_retranscribe and not any("transcribe" in group.operations for group in self.groups):
            raise ValueError("重新转写需要明确指定 transcribe 操作")
        return self


RequestId = Annotated[str, Field(min_length=8, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")]


class SetupTarget(Arguments):
    model_id: Literal["fireredasr2-aed", "dolphin-small-cn"]
    device: Literal["cpu", "gpu"]

    @model_validator(mode="after")
    def validate_device(self):
        if self.model_id == "fireredasr2-aed" and self.device == "cpu":
            raise ValueError("FireRed 只支持 GPU")
        return self


class SetupPlan(Arguments):
    goal: Literal["initialize", "improve_accuracy", "improve_speed"]
    preference: Literal["auto", "best", "fast"] = "auto"
    target: SetupTarget | None = None
    activation: Literal["set_default", "prepare_only"] | None = None


class SetupStart(Arguments):
    plan_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    request_id: RequestId


class SemanticPrepare(Arguments):
    request_id: RequestId
    device: Literal["cpu", "cuda"] | None = None


class SemanticSetup(SemanticTarget):
    request_id: RequestId
    device: Literal["cpu", "cuda"] | None = None


class BatchStart(BatchTarget):
    request_id: RequestId
    asr_preparation_confirmation: str | None = Field(default=None, min_length=1, max_length=120)


    retranscription_confirmation: str | None = Field(default=None, min_length=64, max_length=64)


class BatchCommand(Job):
    request_id: RequestId
    asr_preparation_confirmation: str | None = Field(default=None, min_length=1, max_length=120)
    retranscription_confirmation: str | None = Field(default=None, min_length=64, max_length=64)


class JobQuery(Job):
    limit: int = Field(default=50, ge=1, le=50, strict=True)
    offset: int = Field(default=0, ge=0, le=MAX_INTEGER, strict=True)


class CourseLibrarySearch(LibrarySearch):
    limit: int = Field(default=20, ge=1, le=60, strict=True)


SCHEMAS = {"list_courses": Page, "list_videos": ScopedPage, "search_library": CourseLibrarySearch,
           "search_subtitles": Search,
           "search_bookmarks": BookmarkSearch,
           "read_transcript": Read, "open_video": Open,
           "get_job": JobQuery, "cancel_job": Job, "preview_batch": BatchTarget,
           "start_batch_processing": BatchStart, "retry_batch": BatchCommand,
           "resume_batch": BatchCommand,
           "list_slides": SlidePage, "read_slide": SlideImage, "read_video_frame": Open,
           "read_analysis": AnalysisPage, "list_jobs": JobsPage, "get_processing_status": Arguments,
           "get_semantic_status": SemanticScope, "start_semantic_index": SemanticTarget,
           "start_semantic_prepare": SemanticPrepare, "start_semantic_setup": SemanticSetup,
           "plan_setup": SetupPlan, "start_setup": SetupStart}


PLAYBACK_TOOLS = frozenset({
    "list_videos", "search_library", "search_bookmarks", "search_subtitles",
    "read_analysis", "read_video_frame", "open_video",
})


class CourseTools:
    def __init__(self, provider, jobs, *, ensure_changes, origin, batch=None, setup=None):
        self.provider, self.jobs = provider, jobs
        self.ensure_changes, self.origin = ensure_changes, origin.rstrip("/")
        self.batch = batch
        self.setup = setup
        self.play_url_scope = "preferred" if self.origin == PREFERRED_PLAYBACK_ORIGIN else "temporary"

    @property
    def store(self):
        return self.provider.get()

    def call(self, name, arguments, *, expected_library_id=None):
        if name not in SCHEMAS:
            raise ValueError("未知课程工具")
        args = SCHEMAS[name].model_validate(arguments)
        if name in {"read_slide", "read_video_frame"}:
            result = self._read_image(args, frame=name == "read_video_frame",
                                      expected_library_id=expected_library_id)
        elif name == "search_library":
            result = self.search_library(args, expected_library_id=expected_library_id)
        elif name == "plan_setup":
            library_id = expected_library_id or self.provider.library_id()
            result = {"library_id": library_id, **self.plan_setup(args, library_id)}
        elif name in {"preview_batch", "start_batch_processing"}:
            library_id = expected_library_id or self.provider.library_id()
            result = {"library_id": library_id, **getattr(self, name)(args, library_id=library_id)}
        else:
            result = {"library_id": self.provider.library_id(), **getattr(self, name)(args)}
        if name in PLAYBACK_TOOLS:
            result["play_url_scope"] = self.play_url_scope
        return result

    def _folder(self, course_id, *, store=None):
        store = store if store is not None else self.store
        if course_id is None:
            return None
        if course_id == "root":
            return "root"
        if course_id.startswith("folder:"):
            value = course_id[7:]
            if not value.isdecimal() or len(value) > 16:
                raise ValueError("无效课程 ID")
            folder_id = int(value)
        else:
            with store.connect() as db:
                folder_id = course_identity.folder_for_course(db, course_id)
            if folder_id is None:
                raise KeyError("课程不存在或尚未绑定视频文件夹")
        if not store.get_folder(folder_id):
            raise KeyError("课程文件夹不存在")
        return folder_id

    def _videos(self, course_id=None, *, store=None):
        store = store if store is not None else self.store
        folder = self._folder(course_id, store=store)
        if folder is None:
            return store.list_videos()
        return store.list_folder_videos(None if folder == "root" else folder, recursive=folder != "root")

    def _video(self, video_id, *, store=None):
        store = store if store is not None else self.store
        row = store.get_video(video_id)
        if row is None or row["is_secondary"]:
            raise KeyError("视频不存在或不是独立课程视频")
        return row

    def _url(self, video_id, seconds=0):
        return playback_url(self.origin, video_id, round(seconds * 1000), self.provider.library_id())

    def _coverage(self, rows, *, store=None):
        store = store if store is not None else self.store
        available = sum(bool(row["has_transcript"]) if "has_transcript" in row.keys()
                        else bool(store.has_transcript(row["id"])) for row in rows)
        return {"video_count": len(rows), "with_subtitles": available, "missing_subtitles": len(rows) - available}

    @staticmethod
    def _page(items, args):
        page = items[args.offset:args.offset + args.limit]
        return {"total": len(items), "items": page, "has_more": args.offset + len(page) < len(items),
                "next_offset": args.offset + len(page) if args.offset + len(page) < len(items) else None}

    @staticmethod
    def _read_page(items, args, *, metadata=None):
        # Bound serialized records, including timestamps and JSON escaping, rather than subtitle text alone.
        page, size = [], 2
        max_chars = getattr(args, "max_chars", None)
        envelope = {**(metadata or {}), "total": len(items), "items": [], "has_more": False,
                    "next_offset": max(len(items), 1000), "returned_count": args.limit}
        chars = len(json.dumps(envelope, ensure_ascii=False).encode("utf-16-le")) // 2
        for item in items[args.offset:args.offset + args.limit]:
            serialized = json.dumps(item, ensure_ascii=False)
            item_size = len(serialized.encode("utf-8")) + 2
            item_chars = len(serialized.encode("utf-16-le")) // 2 + 2
            if size + item_size > READ_PAGE_BYTES or (max_chars is not None and chars + item_chars > max_chars):
                if not page:
                    raise ValueError("单条资料或元数据超过返回上限，请缩小范围或提高 max_chars")
                break
            page.append(item)
            size += item_size
            chars += item_chars
        following = args.offset + len(page)
        if max_chars is not None and chars > max_chars:
            raise ValueError("元数据超过 max_chars，请提高字符预算")
        return {"total": len(items), "returned_count": len(page), "items": page, "has_more": following < len(items),
                "next_offset": following if following < len(items) else None}

    def list_courses(self, args):
        with self.store.connect() as db:
            folders = course_identity.folders(db)
        by_id = {row["id"]: row for row in folders}
        items = []
        for row in folders:
            parts, current, seen = [], row, set()
            while current and current["id"] not in seen:
                seen.add(current["id"])
                parts.append(current["name"])
                current = by_id.get(current["parent_id"])
            path = " / ".join(reversed(parts))
            if args.query.casefold() not in path.casefold():
                continue
            identity = row["course_id"] or f"folder:{row['id']}"
            items.append({"course_id": identity, "name": row["name"], "path": path,
                          **self._coverage(self._videos(identity))})
        root = self._videos("root")
        if root and (not args.query or args.query in "未归类视频"):
            items.append({"course_id": "root", "name": "未归类视频", "path": "", **self._coverage(root)})
        return self._page(items, args)

    def list_videos(self, args):
        rows = self._videos(args.course_id)
        coverage = self._coverage(rows)
        active = {}
        for job in [*self.store.list_active_jobs(), *self.store.list_paused_jobs()]:
            if job["job_type"] not in {JOB_TYPE, SEQUENCE_TYPE, "batch_video_process"}:
                continue
            state = json.loads(job["request_json"] or "{}")
            for entry in state.get("entries", []):
                video_id = entry.get("video_id")
                if not video_id:
                    continue
                old_transcription = job["job_type"] == JOB_TYPE and entry["status"] in {"pending", "running"}
                pending_step = any(step["name"] == "transcribe" and step["status"] in {"pending", "running"}
                                   for step in entry.get("steps", []))
                if old_transcription or pending_step:
                    active[video_id] = job["id"]
        items = []
        for row in rows:
            has = self.store.has_transcript(row["id"])
            name = row["display_name"] or row["filename"]
            if args.query.casefold() not in name.casefold():
                continue
            if (args.subtitle_status == "available" and not has) or (args.subtitle_status == "missing" and has):
                continue
            items.append({"video_id": row["id"], "name": name, "duration_seconds": row["duration_ms"] / 1000,
                          "has_subtitles": has, "transcription_job_id": active.get(row["id"]),
                          "slide_count": row["slide_count"] if "slide_count" in row.keys()
                          else len(self.store.list_slides(row["id"], include_auxiliary=True)),
                          "play_url": self._url(row["id"])})
        return {**self._page(items, args), "coverage": coverage}

    def search_library(self, args, *, expected_library_id=None):
        with self.jobs._lock:
            library_id, store = self.provider.library_id(), self.store
            if expected_library_id is not None and library_id != expected_library_id:
                raise ValueError("视频库身份已变化，请重新搜索")
            folder = self._folder(args.course_id)
        def encode_semantic_query(query, version):
            from classcue.library_search.embedding_runtime import encoder
            from classcue.library_search.semantic_index import model_version
            with encoder.lock:
                if self.jobs.is_running():
                    raise RuntimeError("后台任务正在使用处理资源，请完成或停止任务后再做语义检索；原文搜索仍可使用")
                if model_version() != version:
                    raise RuntimeError("检索模型已变化，请重新搜索")
                vector = encoder.encode([query], query=True)[0]
                if model_version() != version:
                    raise RuntimeError("检索模型已变化，请重新搜索")
                return vector
        with store.connect() as db:
            db.execute("BEGIN")
            result = search_library(db, args, folder_id=None if folder == "root" else folder,
                                    root_only=folder == "root", url=self._url,
                                    encode_semantic_query=encode_semantic_query)
        with self.jobs._lock:
            if library_id != self.provider.library_id() or store.path != self.store.path:
                raise ValueError("视频库身份已变化，请重新搜索")
        return {"library_id": library_id, **result}

    def _semantic_videos(self, args):
        videos = self._videos(args.course_id)
        if args.video_id is not None:
            self._video(args.video_id)
            videos = [row for row in videos if row["id"] == args.video_id]
        return [row["id"] for row in videos]

    def get_semantic_status(self, args):
        from classcue.library_search.embedding_runtime import model_status
        from classcue.library_search.semantic_index import coverage
        ids = self._semantic_videos(args)
        with self.store.connect() as db:
            indexed = coverage(db, ids)
        active = next((str(row["id"]) for row in self.store.list_active_jobs()
                       if row["job_type"] in {
                           "semantic_prepare", "semantic_index", "semantic_setup", "semantic_cleanup"}), None)
        return {**model_status(), "coverage": indexed,
                "busy": self.jobs.is_running() or bool(self.store.list_paused_jobs()),
                "active_job_id": active}

    def _start_semantic(self, args, *, index):
        from classcue.library_search.embedding_runtime import model_status, prepare_model
        from classcue.library_search.semantic_index import build_index
        kind = "semantic_setup" if index else "semantic_prepare"

        def operation(marker):
            self.ensure_changes()
            device = args.device or model_status()["device"]
            ids, store = (self._semantic_videos(args) if index else []), self.store
            if index and not ids:
                raise ValueError("指定范围内没有视频")
            state = {"kind": kind, "model_id": "Qwen3-Embedding-0.6B", "device": device,
                     "mcp_request": marker, "entries": [{"video_id": value} for value in ids]}
            if index:
                state["course_id"] = args.course_id
            job_id = uuid4().hex

            def run(update, stop):
                if stop():
                    raise ProcessingCancelled("已停止课程检索准备")
                prepare_model(device, lambda value, message, stage: update(
                    value * .5 if index else value, message, stage), stop)
                if stop():
                    raise ProcessingCancelled("已停止课程检索准备，已有索引保留")
                if index:
                    summary = build_index(store, ids, lambda value, message, stage: update(
                        .5 + value * .5, message, stage), stop)
                    state["summary"] = summary
                    store.update_job(job_id, request_json=json.dumps(state, ensure_ascii=False))
                    return {"message": f"课程检索已就绪 · {summary['chunks']} 个字幕片段"}
                return {"message": f"{'CPU' if device == 'cpu' else 'GPU'} 检索模型已就绪"}

            self.jobs.submit(kind, None, run, request=state, job_id=job_id)
            return {"job_id": job_id}

        return self._batch_request(f"start_{kind}", args, operation)

    def start_semantic_prepare(self, args):
        return self._start_semantic(args, index=False)

    def start_semantic_setup(self, args):
        return self._start_semantic(args, index=True)

    def start_semantic_index(self, args):
        from classcue.library_search.embedding_runtime import model_status
        from classcue.library_search.semantic_index import build_index
        self.ensure_changes()
        if not model_status()["ready"]:
            raise RuntimeError("请先用 start_semantic_setup 准备该范围，或在设置 → 课程检索中准备模型")
        ids, store = self._semantic_videos(args), self.store
        if not ids:
            raise ValueError("指定范围内没有视频")
        job_id = self.jobs.submit(
            "semantic_index", None, lambda update, stop: build_index(store, ids, update, stop),
            request={"kind": "semantic_index", "course_id": args.course_id,
                     "entries": [{"video_id": value} for value in ids]})
        return {"job_id": job_id, "job_type": "semantic_index", "status": "queued",
                "video_count": len(ids)}

    def search_subtitles(self, args):
        from classcue.library_search.literal import validate_query
        terms = list(dict.fromkeys(validate_query(term) for term in (args.queries or [args.query])))
        query = terms[0]
        rows = self._videos(args.course_id)
        if args.video_id is not None:
            self._video(args.video_id)
            rows = [row for row in rows if row["id"] == args.video_id]
        folder = self._folder(args.course_id)
        result = self.store.search_subtitles(query, folder_id=None if folder == "root" else folder,
                                             root_only=folder == "root", limit=args.limit, offset=args.offset,
                                             video_id=args.video_id, queries=terms, match_mode=args.match_mode,
                                             merge_gap_ms=args.merge_gap_seconds * 1000, diverse=args.diverse)
        page = {"total": result["total"], "has_more": result["has_more"],
                "next_offset": args.offset + len(result["items"]) if result["has_more"] else None,
                "items": result["items"]}
        items = []
        for row in page["items"]:
            start = max(0, row["start_ms"] - args.context_seconds * 1000)
            end = min(row["duration_ms"], row["end_ms"] + args.context_seconds * 1000)
            with self.store.connect() as db:
                context = db.execute(
                    "SELECT segment_id,start_ms,end_ms,text FROM video_transcript_segments "
                    "WHERE video_id=? AND end_ms>? AND start_ms<? "
                    "ORDER BY ABS(start_ms-?),start_ms,segment_id LIMIT 6",
                    (row["video_id"], start, end, row["start_ms"])).fetchall()
            context = sorted(context, key=lambda s: (s["start_ms"], s["segment_id"]))
            items.append({"video_id": row["video_id"], "video_name": row["video_name"] or row["filename"],
                          "segment_id": row["segment_id"], "start_seconds": row["start_ms"] / 1000,
                          "end_seconds": row["end_ms"] / 1000, "text": row.get("snippet", row["text"])[:1200],
                          "match_count": row["match_count"],
                          "context_range": {"start_seconds": start / 1000, "end_seconds": end / 1000},
                          "context": [{"segment_id": s["segment_id"], "start_seconds": s["start_ms"] / 1000,
                                       "end_seconds": s["end_ms"] / 1000, "text": s["text"][:300]}
                                      for s in context[:5]],
                          "context_truncated": len(context) > 5 or any(len(s["text"]) > 300 for s in context),
                          "play_url": self._url(row["video_id"], row["start_ms"] / 1000)})
        coverage = self._coverage(rows)
        return {**page, "items": items, "coverage": coverage, "total_videos": result["total_videos"],
                "total_matches": result["total_matches"], "match_type": "literal", "query": query,
                "queries": terms, "match_mode": args.match_mode, "merge_gap_seconds": args.merge_gap_seconds,
                "diverse": args.diverse,
                "empty_reason": ("no_videos" if not rows else "no_subtitles" if not coverage["with_subtitles"]
                                 else "no_literal_match") if not result["total"] else None}

    def search_bookmarks(self, args):
        from classcue.playback.bookmarks import StudyBookmarkStore
        from classcue.library_search.literal import validate_query

        candidates = args.queries or ([args.query] if args.query is not None else [])
        terms = list(dict.fromkeys(validate_query(term) for term in candidates))
        folder = self._folder(args.course_id)
        if args.video_id is not None:
            self._video(args.video_id)
        rows = StudyBookmarkStore(self.store).bookmarks(
            folder_id=None if folder == "root" else folder, video_id=args.video_id)
        if folder == "root":
            rows = [row for row in rows if row["folder_id"] is None]
        items = []
        for row in rows:
            note = row["note"].casefold()
            matches = [term.casefold() in note for term in terms]
            if terms and not (all(matches) if args.match_mode == "all" else any(matches)):
                continue
            position = row["position_ms"]
            context = None
            if position is not None and row["duration_ms"] > 0:
                start = max(0, position - args.context_seconds * 1000)
                end = min(position + args.context_seconds * 1000, row["duration_ms"])
                if start < end:
                    context = {"start_seconds": start / 1000, "end_seconds": end / 1000}
            items.append({
                "bookmark_id": row["id"], "video_id": row["video_id"],
                "video_name": row["display_name"] or row["filename"],
                "note": row["note"], "position_seconds": position / 1000 if position is not None else None,
                "folder_id": row["folder_id"],
                "folder_path": " / ".join(folder["name"] for folder in row["path"]),
                "has_subtitles": bool(row["has_transcript"]), "context_range": context,
                "play_url": self._url(row["video_id"], position / 1000 if position is not None else 0),
                "created_at": row["created_at"], "updated_at": row["updated_at"],
            })
        return {**self._page(items, args), "total_videos": len({item["video_id"] for item in items}),
                "searched_bookmarks": len(rows), "queries": terms, "match_type": "literal",
                "match_mode": args.match_mode, "evidence_type": "user_bookmark",
                "empty_reason": ("no_bookmarks" if not rows else "no_literal_match") if not items else None}

    def _capability(self, name):
        if self.batch is None or name not in self.batch:
            raise RuntimeError("此能力需要更新 ClassCue 后端")
        return self.batch[name]

    def list_slides(self, args):
        video = self._video(args.video_id)
        if args.start_seconds * 1000 >= video["duration_ms"]:
            raise ValueError("开始时间超出视频时长")
        store = self.store
        slides = list_saved_slides(
            store, args.video_id, start_ms=round(args.start_seconds * 1000),
            end_ms=round(args.end_seconds * 1000), include_auxiliary=True,
        )
        items = []
        for slide in slides:
            items.append({"slide_id": slide["id"], "start_seconds": slide["start_ms"] / 1000,
                          "end_seconds": slide["end_ms"] / 1000,
                          "visible_from_seconds": slide["visible_from_ms"] / 1000,
                          "visible_until_seconds": slide["visible_until_ms"] / 1000,
                          "representative_seconds": slide["representative_ms"] / 1000,
                          "is_preferred": slide["is_llm_preferred"], "image_hash": slide["image_hash"]})
        return {"video_id": args.video_id, **self._page(items, args),
                "extracted_slide_count": len(store.list_slides(args.video_id, include_auxiliary=True))}

    def read_slide(self, args):
        return self._read_image(args, frame=False)

    def read_video_frame(self, args):
        return self._read_image(args, frame=True)

    @staticmethod
    def _file_identity(path):
        try:
            path = Path(path).resolve(strict=True)
            stat = path.stat()
            if not path.is_file():
                raise OSError()
            return (str(path), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        except OSError:
            raise ValueError("图像来源文件不可用或已变化，请重新读取") from None

    def _read_image(self, args, *, frame, expected_library_id=None):
        with self.jobs._lock:
            library_id, store = self.provider.library_id(), self.store
            if expected_library_id is not None and library_id != expected_library_id:
                raise ValueError("视频库身份已变化，请重新读取图像")
            video = self._video(args.video_id)
            video_identity = tuple(video[key] for key in ("video_path", "duration_ms", "is_secondary"))
            slide = None
            if frame:
                if args.start_seconds * 1000 >= video["duration_ms"]:
                    raise ValueError("截图时间超出视频时长")
                source = Path(video["video_path"]).expanduser()
                reader = self._capability("frame_reader")(args.video_id, round(args.start_seconds * 1000))
                result = {"video_id": args.video_id, "time_seconds": args.start_seconds,
                          "evidence_type": "video_frame", "play_url": self._url(args.video_id, args.start_seconds)}
            else:
                source, row = locate_slide_image(
                    store, self._capability("slide_root")(), args.video_id, args.slide_id,
                )
                slide = dict(row)
                reader = lambda: source
                result = {"video_id": args.video_id, "slide_id": args.slide_id,
                          "evidence_type": "extracted_slide"}
            identity = self._file_identity(source)
        # Decoding and JPEG encoding may wait on disk or decoder slots; keep task controls available.
        try:
            image = encode_mcp_image(reader())
        except OSError:
            raise ValueError("图像来源无法读取，请检查视频或 PPT 文件后重试") from None
        with self.jobs._lock:
            if library_id != self.provider.library_id() or store.path != self.store.path:
                raise ValueError("视频库身份已变化，请重新读取图像")
            current = store.get_video(args.video_id)
            if current is None or tuple(current[key] for key in ("video_path", "duration_ms", "is_secondary")) != video_identity:
                raise ValueError("视频来源已变化，请重新读取图像")
            if self._file_identity(source) != identity:
                raise ValueError("图像来源文件已变化，请重新读取")
            if slide is not None:
                current_slide = store.get_slide(args.slide_id)
                if current_slide is None or dict(current_slide) != slide:
                    raise ValueError("PPT 提取结果已变化，请重新读取列表")
            return {"library_id": library_id, **result, "image": image}

    def read_analysis(self, args):
        videos = self._videos(args.course_id) if args.course_id is not None else [
            self._video(identity) for identity in sorted(set(args.video_ids or [args.video_id]))]
        if len(videos) > 500:
            raise ValueError("一次最多读取 500 个视频的分析，请用 video_ids 限定范围")
        items, runs, summaries = [], [], []
        for video in videos:
            identity = video["id"]
            name = video["display_name"] or video["filename"]
            rows = self.store.list_markers(identity, args.analysis_mode)
            summaries.append({"video_id": identity, "video_name": name, "total": len(rows)})
            items.extend([{"video_id": identity, "video_name": name,
                  "marker_id": row["id"], "analysis_mode": row["analysis_mode"],
                  "start_seconds": row["start_ms"] / 1000, "end_seconds": row["end_ms"] / 1000,
                  "title": row["title"][:500], "note": row["note"][:1500],
                  "source_quote": row["source_quote"][:1500],
                  "text_truncated": len(row["title"]) > 500 or len(row["note"]) > 1500 or len(row["source_quote"]) > 1500,
                  "review_status": row["review_status"], "source": "manual" if row["trigger_phrase"].startswith("MANUAL-") else "analysis",
                  "jump_seconds": (row["user_start_ms"] if row["user_start_ms"] is not None else row["start_ms"]) / 1000,
                  "importance": row["importance"],
                  "play_url": self._url(identity, (row["user_start_ms"] if row["user_start_ms"] is not None
                                                        else row["start_ms"]) / 1000)}
                 for row in rows])
            with self.store.connect() as db:
                video_runs = db.execute("SELECT analysis_mode,status,candidate_count,updated_at FROM video_analysis_runs "
                                       "WHERE video_id=? ORDER BY analysis_mode", (identity,)).fetchall()
            runs.extend({"video_id": identity, **dict(row)} for row in video_runs
                        if not args.analysis_mode or row["analysis_mode"] == args.analysis_mode)
        return {"video_id": args.video_id, **self._read_page(items, args),
                "videos": summaries, "analysis_runs": runs,
                "evidence_type": "saved_analysis"}

    def list_jobs(self, args):
        if args.video_id is not None:
            self._video(args.video_id)
        with self.store.connect() as db:
            rows = db.execute(
                "SELECT * FROM processing_jobs WHERE job_type IN "
                "('course_transcribe','course_sequence','batch_video_process','semantic_index','semantic_prepare',"
                "'semantic_setup','semantic_cleanup') OR (job_type='asr_prepare' AND "
                "json_extract(CASE WHEN json_valid(request_json) THEN request_json ELSE '{}' END, "
                "'$.kind')='asr_setup') "
                "ORDER BY CASE WHEN status IN ('queued','running','resource_paused','awaiting_api') THEN 0 ELSE 1 END,"
                "COALESCE(finished_at,started_at,created_at) DESC,rowid DESC").fetchall()
        items = []
        for row in rows:
            active = row["status"] in ACTIVE | {"awaiting_api"}
            if args.status != "all" and active != (args.status == "active"):
                continue
            state = json.loads(row["request_json"] or "{}")
            if args.video_id is not None and args.video_id != row["video_id"] and args.video_id not in {
                entry.get("video_id") for entry in state.get("entries", [])
            }:
                continue
            items.append({"job_id": row["id"], "job_type": row["job_type"], "status": row["status"],
                          "progress": row["progress"], "message": redact_text(row["message"] or "")[:500],
                          "created_at": row["created_at"]})
        return {**self._page(items, args), "scope": "course_and_batch_jobs"}

    def get_processing_status(self, args):
        return {"asr_selection": selection_snapshot(), "recall_selection": self.store.get_recall_selection(),
                **self._capability("processing_status")()}

    def plan_setup(self, args, library_id):
        if self.setup is None:
            raise RuntimeError("本地转写初始化不可用")
        return self.setup.plan(args, library_id)

    def start_setup(self, args):
        if self.setup is None:
            raise RuntimeError("本地转写初始化不可用")

        def submit(marker):
            self.ensure_changes()
            return self.setup.submit(args.plan_id, self.provider.library_id(), self.store, marker)

        return self._batch_request("start_setup", args, submit)

    def read_transcript(self, args):
        video = self._video(args.video_id)
        if args.start_seconds * 1000 >= video["duration_ms"]:
            raise ValueError("开始时间超出视频时长")
        segments = self.store.get_segments(args.video_id)
        digest = hashlib.sha256(json.dumps([(s.id, s.start_ms, s.end_ms, s.text) for s in segments],
                                           ensure_ascii=False).encode()).hexdigest()
        if args.transcript_version and args.transcript_version != digest:
            raise ValueError("字幕已变化，请从 offset=0 重新读取")
        matching = [s for s in segments if s.end_ms > args.start_seconds * 1000
                    and (args.end_seconds is None or s.start_ms < args.end_seconds * 1000)]
        metadata = {"video_id": args.video_id, "video_name": video["display_name"] or video["filename"],
                    "has_subtitles": bool(segments), "transcript_version": digest, "format": args.format,
                    "play_url": self._url(args.video_id, args.start_seconds), "play_url_scope": self.play_url_scope}
        if args.format == "compact":
            metadata["columns"] = ["start_seconds", "end_seconds", "text"]
            last_seek_second = max(0, (video["duration_ms"] - 1) // 1000)
            items = [[min((s.start_ms + 500) // 1000, last_seek_second),
                      (s.end_ms + 500) // 1000, s.text] for s in matching]
        else:
            items = [{"segment_id": s.id, "start_seconds": s.start_ms / 1000,
                      "end_seconds": s.end_ms / 1000, "text": s.text} for s in matching]
        return {**metadata, **self._read_page(
            items, args, metadata={"library_id": self.provider.library_id(), **metadata})}

    def open_video(self, args):
        video = self._video(args.video_id)
        if args.start_seconds * 1000 >= video["duration_ms"] or not Path(video["video_path"]).is_file():
            raise ValueError("视频文件不可用或定位时间超出时长")
        return {"video_id": args.video_id, "start_seconds": args.start_seconds,
                "play_url": self._url(args.video_id, args.start_seconds), "navigation": "requested"}

    def _job(self, row, *, offset=0, limit=50):
        if row is not None and row["job_type"] == "asr_prepare":
            state = json.loads(row["request_json"] or "{}")
            if state.get("kind") == "asr_setup":
                return {"job_id": row["id"], "job_type": row["job_type"], "status": row["status"],
                        "stage": row["stage"], "progress": row["progress"], "message": row["message"],
                        "error_message": row["error_message"], "model_id": state["model_id"],
                        "device": state["device"], "activation": state["activation"],
                        "setup_result": state.get("setup_result"), "setup_error": state.get("setup_error"), "summary": {},
                        "preparation": json.loads(row["preparation_json"]) if row["preparation_json"] else None}
        if row is None or row["job_type"] not in {
            JOB_TYPE, SEQUENCE_TYPE, "batch_video_process", "semantic_index", "semantic_prepare",
            "semantic_setup", "semantic_cleanup"
        }:
            raise KeyError("课程转写或批处理任务不存在")
        if row["job_type"] in {"semantic_index", "semantic_prepare", "semantic_setup", "semantic_cleanup"}:
            state = json.loads(row["request_json"] or "{}")
            return {"job_id": row["id"], "job_type": row["job_type"], "status": row["status"],
                    "stage": row["stage"], "progress": row["progress"], "message": row["message"],
                    "error_message": row["error_message"], "summary": state.get("summary", {}),
                    "next_action": ("在 APP 设置 → 课程检索中重新清理"
                                    if row["job_type"] == "semantic_cleanup" else
                                    "使用新的 request_id 重新提交原范围，复用已准备模型和已完成索引")
                    if row["status"] in {"failed", "interrupted"} else None}
        if row["job_type"] == "batch_video_process":
            return self._batch_job(row, offset=offset, limit=limit)
        state = json.loads(row["request_json"] or "{}")
        entries = state.get("entries", [])
        counts = {key: sum(e["status"] == key for e in entries) for key in
                  ("completed", "failed", "skipped")}
        counts["pending"] = len(entries) - sum(counts.values())
        return {"job_id": row["id"], "status": row["status"], "stage": row["stage"],
                "job_type": row["job_type"],
                "progress": row["progress"], "message": state.get("interruption_reason") or row["message"],
                "error_message": row["error_message"],
                "resource": json.loads(row["resource_json"]) if row["resource_json"] else None,
                "model_id": (state.get("selection") or {}).get("model_id"),
                "selection": state.get("selection"), "summary": counts,
                **({"entries": entries[offset:offset + limit], "total_entries": len(entries),
                    "has_more": offset + limit < len(entries),
                    "next_offset": offset + limit if offset + limit < len(entries) else None}
                   if row["job_type"] == SEQUENCE_TYPE else {}),
                "current_video_id": (next((e["video_id"] for e in entries if e["status"] == "running"), None)
                                     if row["status"] == "running" else None),
                "failures": [e for e in entries if e["status"] == "failed"][:20],
                "next_action": ("使用新的 request_id 重新提交原步骤，复用已保存字幕和 PPT"
                                if row["job_type"] == SEQUENCE_TYPE else "重新提交原范围，跳过已有字幕")
                               if row["status"] in {"failed", "interrupted"} else None}

    def get_job(self, args):
        return self._job(self.store.get_job(args.job_id),
                         offset=getattr(args, "offset", 0), limit=getattr(args, "limit", 50))

    def cancel_job(self, args):
        with self.jobs._lock:
            self._job(self.store.get_job(args.job_id))
            self.jobs.cancel(args.job_id)
            return self.get_job(args)

    @staticmethod
    def _batch_entry(entry):
        def public_fields(record, keys):
            return {key: value[:1000] if isinstance(value, str) else value
                    for key in keys if (value := record.get(key)) is not None}

        public = {"video_id": entry.get("video_id"), **public_fields(
            entry, ("label", "status", "error", "warning", "completed_modes", "operations"),
        )}
        if "steps" in entry:
            public["steps"] = [public_fields(step, ("name", "status", "count", "error")) for step in entry["steps"]]
        return public

    def _batch_job(self, row, *, offset=0, limit=50):
        from classcue.video_processing.batch import batch_summary, normalize_batch
        from classcue.video_processing.recovery import batch_recovery_warnings, batch_retry_block_reason
        state = normalize_batch(json.loads(row["request_json"] or "{}"), self.store)
        summary = batch_summary(state, self.store, source_job_id=row["id"])
        can_retry = not batch_retry_block_reason(row["status"], state, has_work=summary["retryable"] > 0)
        entries = state.get("entries", [])
        index = state.get("current_index")
        current = entries[index].get("video_id") if (
            row["status"] == "running" and isinstance(index, int) and 0 <= index < len(entries)) else None
        return {
            "job_id": row["id"], "job_type": row["job_type"], "status": row["status"],
            "stage": row["stage"], "progress": row["progress"], "message": (row["message"] or "")[:2000],
            "error_message": (row["error_message"] or "")[:2000],
            "resource": json.loads(row["resource_json"]) if row["resource_json"] else None,
            "model_id": state.get("options", {}).get("asr_model_id"),
            "analysis_modes": state.get("options", {}).get("analysis_modes", []),
            "import_only": bool(state.get("import_only")), "summary": summary, "can_retry": can_retry,
            **batch_recovery_warnings(self.store, state, status=row["status"], job_id=row["id"], can_retry=can_retry),
            "current_video_id": current, "total_entries": len(entries),
            "entries": [self._batch_entry(entry) for entry in entries[offset:offset + limit]],
            "has_more": offset + limit < len(entries),
            "next_offset": offset + limit if offset + limit < len(entries) else None,
            "api_error": state.get("api_error", "")[:2000],
            "next_action": ("resume_batch" if row["status"] == "resource_paused" else
                            "retry_batch" if can_retry else None),
        }

    @staticmethod
    def _batch_file_stamp(path):
        from classcue.video_processing.pipeline import _file_identity

        try:
            info = Path(path).stat()
            return _file_identity(info) if S_ISREG(info.st_mode) else None
        except OSError:
            return None

    @staticmethod
    def _batch_has_analysis(store, video_id, options):
        return all((run := store.get_analysis_run(video_id, mode)) is not None
                   and run["status"] == "completed"
                   and run["scheme_revision"] == options.get("analysis_schemes", {}).get(mode, {}).get("revision", 0)
                   for mode in options.get("analysis_modes", []))

    def _batch_plan(self, args, store):
        from classcue.video_import.managed_library import hash_video_source
        from classcue.video_processing.batch import preview_directories
        from classcue.video_processing.pipeline import _file_identity

        if self.batch is None:
            raise RuntimeError("批处理连接不可用，请更新 ClassCue")
        rows, registered_ops, sources, source_directories, selected, known_slides = {}, {}, {}, {}, {}, {}
        inspected, groups, errors, folders, matched = {}, [], [], [], set()
        course_members, video_refs, file_stamps, filter_publications = {}, {}, {}, {}
        requested_slides = any("extract_slides" in group.operations for group in args.groups)
        slide_selection = self.batch["slide_selection"]() if requested_slides else None
        slide_filters = any(group.only_missing for group in args.groups)
        slide_root = self.batch["slide_root"]() if slide_filters else None

        def publication(video_id):
            return tuple((row["id"], row["cache_identity"], row["image_path"])
                         for row in store.list_slides(video_id, include_auxiliary=True))

        def remember_video(row):
            video_refs[row["id"]] = tuple(row[key] for key in ("video_path", "content_hash", "is_secondary"))
            path = row["video_path"]
            if path not in file_stamps:
                file_stamps[path] = self._batch_file_stamp(path)

        def slides_cached(row, *, filtering=False):
            video_id = row["id"]
            if filtering and video_id not in filter_publications:
                remember_video(row)
                rows_before_check = publication(video_id)
                filter_publications[video_id] = rows_before_check
                for _, _, image_path in rows_before_check:
                    path = str(slide_root / image_path)
                    if path not in file_stamps:
                        file_stamps[path] = self._batch_file_stamp(path)
            if video_id not in known_slides:
                try:
                    known_slides[video_id] = self.batch["slides_cached"](video_id, slide_selection)
                except (OSError, ValueError):
                    known_slides[video_id] = False
            return known_slides[video_id]

        for index, group in enumerate(args.groups):
            matching = {}
            selected_count = 0
            if group.input_directory is None:
                target = (self._videos(group.course_id, store=store) if group.course_id is not None else
                          [self._video(video_id, store=store) for video_id in dict.fromkeys(group.video_ids)])
                if group.course_id is not None:
                    course_members[group.course_id] = frozenset(row["id"] for row in target)
                for row in target:
                    video_id = row["id"]
                    matching[video_id] = row
            else:
                folder = preview_directories([group.input_directory])["folders"][0]
                folders.append({key: folder[key] for key in
                                ("path", "video_count", "non_video_count", "subfolder_count", "valid", "error")})
                if not folder["valid"]:
                    errors.append(f"{folder['path']}：{folder['error']}")
                else:
                    root = folder["path"]
                    for directory in folder["directories"]:
                        key = normcase(directory)
                        if key not in source_directories or len(root) < len(source_directories[key]["root"]):
                            source_directories[key] = {"path": directory, "root": root}
                    for source in folder["videos"]:
                        key = normcase(source)
                        if key not in inspected:
                            try:
                                digest, info = hash_video_source(store, Path(source))
                                file_stamps[source] = _file_identity(info)
                                row = store.get_video_by_hash(digest)
                                if row is not None and (row["is_secondary"] or not Path(row["video_path"]).is_file()):
                                    row = None
                                inspected[key] = (digest, row)
                            except (OSError, ValueError) as exc:
                                errors.append(f"{source}：{exc}")
                                inspected[key] = None
                        if inspected[key] is None:
                            continue
                        digest, row = inspected[key]
                        identity = row["id"] if row is not None else digest
                        matching[identity] = row
                        operations = set(group.operations)
                        if group.only_missing == "slides" and row is not None and slides_cached(row, filtering=True):
                            operations.remove("extract_slides")
                        if not operations and not args.import_only:
                            continue
                        entry = sources.setdefault(key, {"video_id": None, "source_path": source,
                                                          "source_root": root, "content_hash": digest,
                                                          "operations": set()})
                        if row is not None:
                            entry["matched_video_id"] = row["id"]
                        if len(root) < len(entry["source_root"]):
                            entry["source_root"] = root
                        entry["operations"].update(operations)
            matched.update(matching)
            group_operations = Counter()
            for identity, row in matching.items():
                operations = set(group.operations)
                if group.only_missing == "slides" and row is not None and slides_cached(row, filtering=True):
                    operations.remove("extract_slides")
                if not operations and not args.import_only:
                    continue
                selected_count += 1
                if group.input_directory is None:
                    rows[identity] = row
                    registered_ops.setdefault(identity, set()).update(operations)
                group_operations.update(operations)
                item = selected.setdefault(identity, {"video_id": row["id"] if row is not None else None,
                                                       "name": (row["display_name"] or row["filename"]
                                                                if row is not None else ""),
                                                       "row": row, "operations": set()})
                item["operations"].update(operations)
            groups.append({"index": index, **group.model_dump(exclude_none=True), "match_count": len(matching),
                           "selected_count": selected_count, "operation_counts": dict(group_operations)})

        analyzed = any("analyze" in item["operations"] for item in selected.values())
        saved = store.get_recall_selection() if analyzed else None
        explicit = "analysis_modes" in args.options.model_fields_set
        if (saved and not explicit and args.expected_recall_revision is not None
                and saved["revision"] != args.expected_recall_revision):
            raise ValueError("APP 处理方案在预览后已变化，请重新预览")
        payload = {**args.options.model_dump(exclude_unset=True),
                   "analyze": analyzed, "import_only": args.import_only,
                   "transcribe": any("transcribe" in item["operations"] for item in selected.values())}
        options = self.batch["options"](payload)
        # The preview uses a logical union. At execution the importer contributes its
        # operations only after verifying that the selected local file still matches.
        entries = [{"video_id": video_id, "operations": operations} for video_id, operations in registered_ops.items()]
        entries.extend(sources.values())
        for entry in entries:
            entry["operations"] = [name for name in BATCH_OPERATIONS if name in entry["operations"]]
        warning = self.batch["retranscription_warning"](entries, options) if args.options.force_retranscribe else None

        missing_videos, missing_subtitles, videos = [], [], []
        existing_counts, work_counts = Counter(), Counter()
        first_source = {}
        for entry in sources.values():
            first_source.setdefault(entry.get("matched_video_id", entry["content_hash"]), entry["source_path"])
        for identity, item in selected.items():
            row, video_id, operations = item["row"], item["video_id"], item["operations"]
            if row is not None:
                remember_video(row)
            has_subtitle = bool(video_id and store.has_transcript(video_id))
            replaces = "transcribe" in operations and args.options.force_retranscribe
            needs_asr = "transcribe" in operations and (replaces or not has_subtitle)
            has_slides = row is not None and ("extract_slides" in operations or video_id in known_slides) and slides_cached(row)
            has_analysis = (row is not None and has_subtitle and "analyze" in operations and not replaces
                            and self._batch_has_analysis(store, video_id, options))
            analysis_reusable = (row is not None and has_subtitle and "analyze" in operations and not replaces
                                 and "analysis_cached" in self.batch
                                 and self.batch["analysis_cached"](video_id, options))
            source_path = first_source.get(identity)
            display = {"video_id": video_id, "name": item["name"] or Path(source_path or "").name}
            if video_id is None and source_path:
                display["source_path"] = source_path
            if row is not None and file_stamps[row["video_path"]] is None:
                missing_videos.append(video_id)
            blocked_analysis = "analyze" in operations and not (has_subtitle or "transcribe" in operations)
            if blocked_analysis:
                missing_subtitles.append(display)
            existing = (("transcribe", has_subtitle), ("extract_slides", has_slides),
                        ("analyze", has_analysis or analysis_reusable))
            work = (("transcribe", needs_asr), ("extract_slides", "extract_slides" in operations and not has_slides),
                    ("analyze", "analyze" in operations and not (blocked_analysis or analysis_reusable)))
            existing_counts.update(name for name, exists in existing if exists)
            work_counts.update(name for name, pending in work if pending)
            videos.append({**display, "operations": [name for name in BATCH_OPERATIONS if name in operations],
                           "existing": [name for name, exists in existing if exists],
                           "pending_operations": [name for name, pending in work if pending]})

        moves = bool(sources) and self.batch["moves_sources"]()
        existing_counts["extract_slides"] = sum(known_slides.values())
        preview = {
            "valid": bool(matched) and not (errors or missing_videos or missing_subtitles),
            "total": len(selected), "registered_count": len(rows), "import_count": len(sources),
            "groups": groups, "coverage": self._coverage(rows.values(), store=store),
            "existing_counts": {name: existing_counts[name] for name in BATCH_OPERATIONS},
            "work_counts": {name: work_counts[name] for name in BATCH_OPERATIONS},
            "errors": errors[:50], "missing_video_ids": missing_videos[:50],
            "missing_subtitles": missing_subtitles[:50], "missing_subtitles_count": len(missing_subtitles),
            "videos": videos[:50], "videos_truncated": len(videos) > 50, "folders": folders,
            "options": {**{key: options.get(key) for key in BatchOptions.model_fields}, "import_only": args.import_only},
            "analysis_modes_source": ("not_used" if not saved else "explicit" if explicit else
                                      "app_saved" if saved["initialized"] else "first_use_default"),
            "recall_selection_revision": saved["revision"] if saved else None,
            "available_analysis_modes": self.batch["modes"]() if analyzed else [],
            "effects": {
                "calls_ai_service": bool(work_counts["analyze"]),
                "ai_notice": ("若无法复用与当前配置及字幕匹配的结果，将发送字幕到当前 AI 服务并可能产生费用"
                              if work_counts["analyze"] else ""),
                "imports_sources": bool(sources), "moves_imported_sources": moves,
                "import_notice": ("沿用应用导入：归档校验成功后删除来源文件，重复视频保留来源" if moves else
                                  "沿用应用导入：复制到视频库，保留来源文件" if sources else ""),
                "replaces_existing_transcripts": bool(warning), "may_prepare_asr": bool(work_counts["transcribe"]),
                "asr_notice": "缺字幕时检查模型和设备环境，缺少权重或依赖时需先取得用户确认",
            },
        }
        if warning:
            preview["retranscription_warning"] = warning
        needed_directories = {}
        for entry in sources.values():
            parent, root = Path(entry["source_path"]).parent, Path(entry["source_root"])
            while parent.is_relative_to(root):
                key = normcase(str(parent))
                if key not in needed_directories or len(str(root)) < len(needed_directories[key]["root"]):
                    needed_directories[key] = {"path": str(parent), "root": str(root)}
                if parent == root:
                    break
                parent = parent.parent
        directories = source_directories if args.import_only else needed_directories

        def verify():
            if saved and not explicit and store.get_recall_selection()["revision"] != saved["revision"]:
                raise ValueError("APP 处理方案在规划后已变化，请重新预览")
            for course_id, members in course_members.items():
                if frozenset(row["id"] for row in self._videos(course_id, store=store)) != members:
                    raise ValueError("所选课程范围已变化，请重新预览")
            with store.connect() as db:
                for video_id, expected in video_refs.items():
                    current = db.execute(
                        "SELECT video_path, content_hash, is_secondary FROM videos WHERE id = ?", (video_id,),
                    ).fetchone()
                    if current is None or tuple(current) != expected:
                        raise ValueError("视频记录已变化，请重新预览")
            if any(self._batch_file_stamp(path) != stamp for path, stamp in file_stamps.items()):
                raise ValueError("视频来源或 PPT 文件已变化，请重新预览")
            if any(publication(video_id) != expected for video_id, expected in filter_publications.items()):
                raise ValueError("若干视频的 PPT 结果已变化，请重新预览")
            if slide_selection is not None and self.batch["slide_selection"]() != slide_selection:
                raise ValueError("PPT 设置已变化，请重新预览")

        return preview, entries, options, list(directories.values()), slide_selection, verify

    def _confirm_batch_library(self, expected_id, expected_store=None):
        store = self.store
        if self.provider.library_id() != expected_id or (expected_store is not None and store is not expected_store):
            raise ValueError("视频库身份已变化，请重新连接")
        return store

    def preview_batch(self, args, *, library_id):
        with self.jobs._lock:
            store = self._confirm_batch_library(library_id)
        preview, *_ = self._batch_plan(args, store)
        with self.jobs._lock:
            self._confirm_batch_library(library_id, store)
        return preview

    def _batch_request(self, action, args, operation, *, prepare=None, library_id=None):
        body = args.model_dump(exclude={"request_id"})
        if body.get("asr_preparation_confirmation") is None:
            body.pop("asr_preparation_confirmation", None)
        if body.get("retranscription_confirmation") is None:
            body.pop("retranscription_confirmation", None)
        legacy_body = {key: value for key, value in body.items()
                       if key != "expected_recall_revision" or value is not None}
        legacy_digest = hashlib.sha256(json.dumps(legacy_body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if hasattr(args, "options"):
            body["analysis_modes_explicit"] = "analysis_modes" in args.options.model_fields_set
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        version = 2
        if action == "start_batch_processing":
            version = 3
            for field in ("expected_recall_revision", "asr_preparation_confirmation", "retranscription_confirmation"):
                body.pop(field, None)
            for group in body["groups"]:
                group["operations"] = sorted(group["operations"])
                if group["video_ids"] is not None:
                    group["video_ids"] = sorted(set(group["video_ids"]))
                if group["input_directory"]:
                    group["input_directory"] = normcase(str(Path(group["input_directory"])))
            body["groups"].sort(key=lambda group: json.dumps(group, sort_keys=True))
            digest = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        def find_existing(store):
            with store.connect() as db:
                candidates = db.execute(
                    "SELECT * FROM processing_jobs WHERE (job_type IN "
                    "('batch_video_process','course_sequence','semantic_prepare','semantic_setup') "
                    "OR (job_type='asr_prepare' AND json_extract(CASE WHEN json_valid(request_json) "
                    "THEN request_json ELSE '{}' END, '$.kind')='asr_setup')) "
                    "AND json_extract(CASE WHEN json_valid(request_json) THEN request_json ELSE '{}' END, "
                    "'$.mcp_request.request_id') = ?",
                    (args.request_id,),
                ).fetchall()
            if candidates:
                row = candidates[0]
                saved = json.loads(row["request_json"])["mcp_request"]
                expected = digest if saved.get("version") in {2, 3} else legacy_digest
                if saved["action"] != action or saved["digest"] != expected:
                    raise ValueError("request_id 已用于其他参数或动作；新操作请使用新的 request_id")
                return {**self._job(row), "reused": True}

        marker = {"version": version, "request_id": args.request_id, "action": action, "digest": digest}

        def submit(*prepared):
            result = operation(marker, *prepared)
            job_id = result.get("job_id") or result["id"]
            return {**self.get_job(Job(job_id=job_id)), "reused": False}

        with self.jobs._lock:
            store = self._confirm_batch_library(library_id) if library_id is not None else self.store
            if replay := find_existing(store):
                return replay
            if prepare is None:
                return submit()
        # Directory hashes, video probes and AI cache signatures can take time.
        try:
            prepared = prepare(store)
        except (KeyError, OSError, ValueError, RuntimeError):
            with self.jobs._lock:
                self._confirm_batch_library(library_id, store)
                if replay := find_existing(store):
                    return replay
            raise
        with self.jobs._lock:
            self._confirm_batch_library(library_id, store)
            if replay := find_existing(store):
                return replay
            return submit(prepared)

    def start_batch_processing(self, args, *, library_id):
        def operation(marker, prepared):
            preview, entries, options, source_directories, slide_selection, verify = prepared
            if not preview["valid"]:
                if preview["missing_subtitles"]:
                    videos = "、".join(str(item["video_id"] or item["name"]) for item in preview["missing_subtitles"])
                    raise ValueError(f"以下视频缺字幕，无法分析：{videos}。请明确增加转写操作或调整范围")
                if preview["missing_video_ids"]:
                    raise ValueError(f"视频文件已被移动或删除：{preview['missing_video_ids']}")
                raise ValueError("；".join(preview["errors"]) or "所选范围没有可处理的视频")
            verify()
            return self.batch["start"](
                entries, options, mcp_request=marker, asr_confirmation=args.asr_preparation_confirmation,
                source_directories=source_directories, retranscription_confirmation=args.retranscription_confirmation,
                slide_selection=slide_selection,
            )
        return self._batch_request("start_batch_processing", args, operation, library_id=library_id,
                                   prepare=lambda store: self._batch_plan(args, store))

    def _batch_command(self, name, args):
        def operation(marker):
            row = self.store.get_job(args.job_id)
            if row is None or row["job_type"] != "batch_video_process":
                raise KeyError("批处理任务不存在")
            if self.batch is None:
                raise RuntimeError("批处理连接不可用，请更新 ClassCue")
            if name == "resume":
                from classcue.video_processing.batch import normalize_batch
                state = normalize_batch(json.loads(row["request_json"] or "{}"), self.store)
                if not any(entry["status"] not in {"completed", "skipped", "failed"}
                           for entry in state["entries"]):
                    raise ValueError("没有需要恢复的视频，请查询任务结果")
            confirmation = ({"retranscription_confirmation": args.retranscription_confirmation}
                            if args.retranscription_confirmation is not None else {})
            return self.batch[name](args.job_id, marker, args.asr_preparation_confirmation, **confirmation)
        return self._batch_request(name, args, operation)

    def retry_batch(self, args):
        return self._batch_command("retry", args)

    def resume_batch(self, args):
        return self._batch_command("resume", args)
