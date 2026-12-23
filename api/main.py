"""Local HTTP API for the classroom video review page.

The module exposes an application factory for tests and an ``app`` instance
for ASGI servers. Importing this module never starts a server.
"""

from __future__ import annotations

import asyncio
import mimetypes
import hashlib
import json
import os
import sqlite3
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from collections.abc import Iterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, RLock
from tempfile import SpooledTemporaryFile, TemporaryDirectory, mkdtemp
from typing import Annotated, Any, Callable, Literal
from urllib.parse import quote, urlsplit

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

import classcue.storage.directories as asr_storage
import classcue.storage.storage_migration as storage_migration
import classcue.storage.application_data_migration as application_data_migration
import classcue.device_exchange.share as study_share
from classcue.video_transcription.status_cache import AsrStatusCache
from classcue.video_transcription.gpu_status import inspect_cuda_device
from classcue.diagnostics import LOG_DIR as ACTIVE_LOG_DIR
from classcue.video_processing.control import ProcessingCancelled, ResourcePaused
from classcue.video_transcription.model_downloads import PreparationPaused, cleanup_incomplete, download_snapshot
from classcue.video_transcription.qwen.resilience import qwen_queue
from classcue.video_transcription.firered.resilience import firered_queue, resource_events, resource_profile
from classcue.ai_connection.provider import (
    DEFAULT_OUTPUT_TOKENS, DEFAULT_TIMEOUT_SECONDS, DEFAULT_MAX_RETRIES, DEFAULT_REASONING_EFFORT,
    DEFAULT_REQUEST_CONCURRENCY, MAX_REQUEST_CONCURRENCY,
    ProviderProfile, ProviderSettings, create_judge, interface_key_path,
    interface_provider, load_provider_settings, resolve_interface_key,
    save_provider_settings,
    SavedConnection, provider_settings_lock,
)
from classcue.video_transcription.models import (
    MODELS, MODEL_ROOT, OPERATION_LOCK, ModelBusyError, cache_size, format_size, get_model, model_is_downloaded,
    FIRERED_CPU_NOTICE, NANO_RETIRED_NOTICE, RETIRED_MODELS, require_selectable_model,
    select_model, selected_model_id, selected_firered_device,
    selected_paraformer_device, selected_nano_device, selected_dolphin_device, frozen_selection, selection_snapshot,
)
from classcue.ai_connection.credentials import delete_api_key, save_api_key
from classcue.desktop.path_picker import discard_path_picker, read_path_picker_result, start_path_picker
from classcue.desktop.picker_manager import PickerManager
from classcue.diagnostics import configure_logging, get_logger, log_exception, redact_text
from classcue.storage.database_lease import DatabaseLease
from classcue.video_transcription.qwen.runtime import clear_runtime, runtime_is_ready, runtime_size, runtime_python as qwen_runtime_python
from classcue.video_transcription.firered.runtime import (
    runtime_is_ready as firered_runtime_is_ready, runtime_size as firered_runtime_size,
    runtime_python as firered_runtime_python,
)
from classcue.video_transcription.paraformer.runtime import (
    runtime_is_ready as paraformer_runtime_is_ready, runtime_size as paraformer_runtime_size,
    cuda_status as paraformer_cuda_status,
)
from classcue.video_transcription.nano.runtime import (
    runtime_is_ready as nano_runtime_is_ready, runtime_size as nano_runtime_size,
    cuda_status as nano_cuda_status,
)
from classcue.video_transcription.dolphin.runtime import (
    runtime_is_ready as dolphin_runtime_is_ready, runtime_size as dolphin_runtime_size,
    cuda_status as dolphin_cuda_status,
)
from classcue.video_transcription.transcriber import (
    ASRPreparationRequired, asr_session, check_asr_preparation_consent, clear_asr_model,
    clear_asr_runtime, prepare_asr_model, require_prepared_asr_model,
)
from classcue.storage.cleanup_progress import cleanup_events, CleanupProgress
from classcue.video_processing.pipeline import (
    MAX_VIDEO_BYTES, MAX_VIDEO_DURATION_MS, SUPPORTED_VIDEO_SUFFIXES,
    process_video_once, process_saved_analysis_once,
)
from classcue.video_processing.recovery import (
    batch_recovery_warnings,
    batch_retry_block_reason, prepare_batch_resume, prepare_batch_retry, release_paused_video,
)
from classcue.video_processing.transcription import run_transcription_task
from classcue.storage.app_storage import load_data_root
from classcue.video_store import VideoStore
from classcue.slides.extraction import prepare_extraction
from classcue.storage.business_temp import temp_root
from classcue.slides.export import write_slide_pdf
from classcue.slides.models import SlideRoi, SlideSelection, valid_min_stable_seconds
from classcue.slides.read import (
    InvalidSlideRange, SlideImageNotFound, list_saved_slides, locate_slide_image, slide_metadata,
)
from classcue.slides.runtime import SlideCudaError
from classcue.recall_analysis.schemes import ModeId, RecallPromptInput, RecallSchemeInput, freeze_schemes, preview_recall_prompt
from classcue.library_search.literal import MAX_PAGE_SIZE, MAX_QUERY_LENGTH, validate_query
from classcue.storage.sqlite_connection import MAX_SQLITE_INTEGER
from api.denoise import router as denoise_router
from api.questions import router as question_router
from api.materials import router as materials_router
from api.course_identity import router as course_identity_router
from api.study_bookmarks import router as study_bookmarks_router
from api.upload_io import run_upload_io
from api.secondary_alignment import router as secondary_alignment_router
from classcue.secondary_alignment.tasks import latest_alignment
from classcue.video_import.managed_library import recover_managed_rename, register_managed_video, rename_managed_video, video_filename
from classcue.video_import.execution import ImportStartConflict, VideoImportExecutor
from classcue.video_import.operation import ImportOperation, VideoImports
from classcue.video_import.upload import UploadTooLarge, stage_upload, upload_io_context
from classcue.playback.thumbnail import ThumbnailUnavailable, video_thumbnail, video_preview_frame
from classcue.ai_connection.failure import ApiUnavailable
from classcue.video_processing import selected_batch
from classcue.video_processing.batch import (
    batch_entry_needs_transcription, batch_summary, initialize_batch_retranscription, make_batch,
    normalize_batch, preview_directories, run_web_batch,
)
from classcue.recall_analysis.llm_experiments import (
    LabConfig, execute_run, prepare_snapshot, register_run, require_approval,
)


MarkerStatus = Literal["active", "mastered", "excluded"]
MarkerStatusFilter = Literal["active", "mastered", "excluded", "all"]
LOGGER = get_logger(__name__)
DIRECTORY_PROJECT_ROOT = Path(__file__).resolve().parents[1]
ACTIVE_ASR_STORAGE_ROOT = MODEL_ROOT.parent.parent
LOCAL_TRUSTED_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _parse_authority(value: str) -> tuple[str, int | None] | None:
    """Strictly parse a Host value into a lowercase host and optional port."""
    if not value or value != value.strip() or set(value) & set(" \t/@?\\#"):
        return None
    port_text: str | None
    if value.startswith("["):
        closing = value.find("]")
        if closing < 0:
            return None
        host = value[1:closing]
        remainder = value[closing + 1:]
        if remainder:
            if not remainder.startswith(":"):
                return None
            port_text = remainder[1:]
        else:
            port_text = None
    else:
        host, separator, port_text = value.rpartition(":")
        if not separator:
            host, port_text = value, None
        if ":" in host:
            # Unbracketed IPv6 literals are ambiguous inside a Host header.
            return None
    host = host.lower()
    if not host:
        return None
    if port_text is None:
        return host, None
    # Valid ports fit in five digits; longer text is rejected before int()
    # so Python's decimal string limit cannot turn it into a server error.
    if not port_text.isdecimal() or len(port_text) > 5 or port_text != str(int(port_text)):
        return None
    port = int(port_text)
    return (host, port) if 0 < port <= 65535 else None


def _origin_matches_authority(origin: str, scheme: str, host: str, port: int) -> bool:
    """Whether a serialized Origin is exactly this service's own origin."""
    try:
        parsed = urlsplit(origin)
        origin_port = parsed.port
    except ValueError:
        return False
    if parsed.scheme != scheme:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return False
    if (parsed.hostname or "").lower() != host:
        return False
    if origin_port is None:
        origin_port = 443 if scheme == "https" else 80
    return origin_port == port


def _untrusted_request_reason(request: Request) -> str | None:
    """Web requests are trusted only from this service's own loopback origin.

    A browser page must carry a same-origin Origin header, or Fetch metadata
    that proves the request is not an embedded cross-site/same-site load.
    Native desktop clients and CLI tools send neither and stay allowed, as do
    plain top-level navigations such as following a link to the local UI.
    """
    hosts = request.headers.getlist("host")
    if len(hosts) != 1:
        return "本机服务要求恰好一个 Host 头"
    authority = _parse_authority(hosts[0])
    if authority is None:
        return "Host 头不是有效的本机地址"
    host, host_port = authority
    if host not in LOCAL_TRUSTED_HOSTS:
        return "Host 不在本机可信名称内"
    scheme = request.url.scheme
    port = host_port if host_port is not None else (443 if scheme == "https" else 80)
    origins = request.headers.getlist("origin")
    if len(origins) > 1:
        return "本机服务不接受重复的 Origin 头"
    if origins:
        if not _origin_matches_authority(origins[0], scheme, host, port):
            return "本机服务不接受跨源网页请求"
        if request.headers.get("sec-fetch-site") == "cross-site":
            return "本机服务不接受跨站网页请求"
        return None
    fetch_sites = request.headers.getlist("sec-fetch-site")
    if len(fetch_sites) > 1:
        return "本机服务不接受重复的 Sec-Fetch-Site 头"
    if fetch_sites and fetch_sites[0] in {"cross-site", "same-site"}:
        modes = request.headers.getlist("sec-fetch-mode")
        destinations = request.headers.getlist("sec-fetch-dest")
        top_level_navigation = (
            len(modes) == 1 and modes[0] == "navigate"
            and len(destinations) == 1 and destinations[0] == "document"
        )
        if not top_level_navigation:
            return "本机服务不接受其他网页的嵌入请求"
    return None


async def _check_video_upload_channel(request: Request) -> None:
    # Desktop WebViews import by path. Normal browser uploads include both
    # metadata fields; Node fetch sends Sec-Fetch-Mode alone. Not authentication.
    if "sec-fetch-site" in request.headers and "sec-fetch-dest" in request.headers:
        raise HTTPException(status_code=403, detail="请在 ClassCue-AI 桌面应用中导入视频")


class _PdfResponse(StreamingResponse):
    """Release the spool even if the client disconnects before normal background tasks."""
    def __init__(self, output, **kwargs):
        self.output = output
        super().__init__(iter(lambda: output.read(64 * 1024), b""), **kwargs)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.output.close()


class SingleShareDownload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    library_id: str = Field(min_length=1, max_length=100)
    snapshot_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    allow_omitting_questions: bool = False


class MarkerPatch(BaseModel):
    """Accept either frontend marker field spelling, and no other fields."""

    model_config = ConfigDict(extra="forbid")

    review_status: MarkerStatus | None = None
    status: MarkerStatus | None = None

    @model_validator(mode="after")
    def require_one_status_field(self) -> "MarkerPatch":
        if (self.review_status is None) == (self.status is None):
            raise ValueError("只能提供 review_status 或 status 其中一个字段")
        return self

    @property
    def resolved_status(self) -> MarkerStatus:
        return self.review_status or self.status  # type: ignore[return-value]


class StorageDirectoriesPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asr_storage_root: str = Field(min_length=1)
    audio_cache_dir: str | None = None
    log_dir: str = Field(min_length=1)
    library_id: str | None = None
    video_library_dir: str | None = None
    media_storage_root: str | None = Field(default=None, min_length=1)
    delete_source_after_import: bool | None = Field(default=None, strict=True)


class StorageMigrationPayload(StorageDirectoriesPayload):
    plan_id: str


class ApplicationDataPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    destination: str = Field(min_length=1)
    library_id: str
    plan_id: str | None = None


class MarkerJumpTimePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_start_ms: int | None = Field(..., ge=0, strict=True)


class MarkerImportancePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    importance: Literal["standard", "important", "critical"]


class QuestionEmphasisPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    emphasized: bool | None = Field(..., strict=True)


class ManualQuestionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    time_ms: int = Field(ge=0, strict=True)


class ManualQuestionTitlePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200, strict=True)

    @field_validator("title")
    @classmethod
    def normalized_title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("题目名称不能为空")
        return value.strip()


class ASRSelectionPayload(BaseModel):
    model_id: str
    firered_device: Literal["gpu", "cpu"] | None = None
    paraformer_device: Literal["gpu", "cpu"] | None = None
    nano_device: Literal["gpu", "cpu"] | None = None
    dolphin_device: Literal["gpu", "cpu"] | None = None


class VideoRegisterPayload(BaseModel):
    path: str | None = None
    video_path: str | None = None
    display_name: str | None = None
    filename: str | None = Field(default=None, max_length=200)
    operation_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")

    @model_validator(mode="after")
    def resolve_path(self) -> "VideoRegisterPayload":
        value = (self.path or self.video_path or "").strip()
        if not value:
            raise ValueError("请提供本机视频路径")
        if self.display_name is not None and not self.display_name.strip():
            raise ValueError("视频显示名称不能为空")
        self.path = value
        return self


class FolderCreatePayload(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    parent_id: int | None = None


class VideoFilenamePayload(BaseModel):
    filename: str = Field(min_length=1, max_length=200)


class SecondaryViewOffsetPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    offset_ms: int = Field(ge=-MAX_SQLITE_INTEGER, le=MAX_SQLITE_INTEGER, strict=True)


class SecondaryViewPayload(SecondaryViewOffsetPayload):
    secondary_video_id: int = Field(gt=0, le=MAX_SQLITE_INTEGER, strict=True)


class SecondaryViewSettingsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    offset_ms: int | None = Field(default=None, ge=-MAX_SQLITE_INTEGER, le=MAX_SQLITE_INTEGER, strict=True)
    use_primary_audio: bool | None = Field(default=None, strict=True)
    expected_video_id: int | None = Field(default=None, gt=0, le=MAX_SQLITE_INTEGER, strict=True)
    expected_offset_ms: int | None = Field(default=None, ge=-MAX_SQLITE_INTEGER, le=MAX_SQLITE_INTEGER, strict=True)
    expected_use_primary_audio: bool | None = Field(default=None, strict=True)


class FolderRenamePayload(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class LibraryReplayPayload(BaseModel):
    operation_id: str = Field(min_length=1, max_length=128)


class LibraryOrderItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["folder", "video"]
    id: int = Field(gt=0, strict=True)


class LibraryEditPayload(BaseModel):
    previous_order: list[LibraryOrderItem] | None = None

    def previous_items(self) -> list[tuple[str, int]] | None:
        return [(item.type, item.id) for item in self.previous_order] if self.previous_order is not None else None


class FolderParentPayload(LibraryEditPayload):
    parent_id: int | None = None


class VideoFolderPayload(LibraryEditPayload):
    folder_id: int | None = None


class LibraryReorderPayload(LibraryEditPayload):
    parent_id: int | None = None
    # Items are intentionally tagged so folders and videos can be interleaved.
    ordered_items: list[dict[str, object]] = Field(default_factory=list)


class QwenSettingsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["auto", "low-resource", "manual"] = "auto"
    batch_size: int = Field(default=2, ge=1, le=8)
    chunk_seconds: int = Field(default=90, ge=30, le=1200)
    align_batch_size: int = Field(default=2, ge=1, le=8)
    load_profile: Literal["standard", "low-memory"] = "standard"
    auto_recovery: bool = True
    bs2_free_mib: int = Field(default=6656, ge=0)
    audio_profile: Literal["general", "mostly-silent"] = "general"


class RetryBatchPayload(BaseModel):
    retranscription_confirmation: str | None = Field(default=None, min_length=64, max_length=64)


class ResumePayload(RetryBatchPayload):
    skip_current: bool = False


class VideoProcessPayload(BaseModel):
    analysis_mode: ModeId = "medium_recall"
    analysis_modes: list[ModeId] | None = Field(default=None, min_length=1, max_length=8)
    analysis_schemes: dict[str, dict] = Field(default_factory=dict)
    use_keyword_prefilter: bool = False
    filter_formula_noise: bool = False
    asr_model_id: str | None = None
    exam_focus: bool | None = None
    extension_focus: bool | None = None
    keywords: list[str] = Field(default_factory=list)
    filter_formula: str | None = Field(default=None, max_length=2000)
    filter_low_information: bool | None = None
    force_retranscribe: bool = False
    qwen_options: QwenSettingsPayload = Field(default_factory=QwenSettingsPayload)

    @model_validator(mode="after")
    def resolve_ui_options(self) -> "VideoProcessPayload":
        if self.exam_focus is not None or self.extension_focus is not None:
            exam = self.exam_focus is not False
            extension = self.extension_focus is not False
            if not exam and not extension:
                raise ValueError("请至少选择期末考点或扩展重点")
            self.analysis_mode = "strict_exam_intent" if exam and not extension else "high_recall"
        self.analysis_modes = list(dict.fromkeys(self.analysis_modes or [self.analysis_mode]))
        self.analysis_mode = self.analysis_modes[0]
        self.keywords = list(dict.fromkeys(word.strip() for word in self.keywords if word.strip()))
        if self.keywords:
            self.use_keyword_prefilter = True
        if self.filter_low_information is not None:
            self.filter_formula_noise = self.filter_low_information
        return self


class ExperimentPayload(LabConfig):
    name: str = Field(min_length=1, max_length=200)
    approved_snapshot_hash: str | None = None


class TranscribePayload(BaseModel):
    asr_model_id: str | None = None
    force_retranscribe: bool = False
    qwen_options: QwenSettingsPayload = Field(default_factory=QwenSettingsPayload)


class SlideRoiPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x: int = Field(default=0, ge=0, strict=True)
    y: int = Field(default=0, ge=0, strict=True)
    width: int | None = Field(default=None, ge=1, strict=True)
    height: int | None = Field(default=None, ge=1, strict=True)

    def to_roi(self) -> SlideRoi:
        return SlideRoi(self.x, self.y, self.width, self.height)


class SlideExtractionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roi: SlideRoiPayload | None = None
    ignore_regions: list[SlideRoiPayload] = Field(default_factory=list, max_length=16)
    force: bool = False
    backend: Literal["auto", "cpu", "cuda"] | None = None


class SlideSelectionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    backend: Literal["auto", "cpu", "cuda"] | None = None
    min_stable_seconds: Literal[2, 3, 4] | None = None

    @field_validator("min_stable_seconds", mode="before")
    @classmethod
    def validate_stable_duration(cls, value):
        if not valid_min_stable_seconds(value):
            raise ValueError("PPT 最短稳定时长只能为 2、3 或 4 秒")
        return value

    @model_validator(mode="after")
    def validate_changes(self):
        if not self.model_fields_set or ("backend" in self.model_fields_set and self.backend is None):
            raise ValueError("请选择有效的 PPT 处理设备或最短稳定时长")
        return self


class SlideCleanupPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Literal["runtime", "downloads", "all"] = "all"


class RecallSelectionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: str = Field(min_length=1, max_length=100)
    analysis_modes: list[ModeId] = Field(max_length=8)
    expected_revision: int = Field(ge=0, strict=True)

    @model_validator(mode="after")
    def visible_modes(self):
        if "strict_exam_intent" in self.analysis_modes:
            raise ValueError("旧兼容分析方案不能保存为界面处理偏好")
        return self


class RecallAnalysisPayload(BaseModel):
    analysis_mode: ModeId


class BatchProcessPayload(VideoProcessPayload):
    folders: list[str] = Field(default_factory=list)
    paths: list[str] = Field(default_factory=list)
    folder_paths: list[str] = Field(default_factory=list)
    folder_ids: list[int] = Field(default_factory=list)
    video_ids: list[Annotated[int, Field(gt=0, strict=True)]] = Field(default_factory=list)
    import_only: bool = False
    process_transcript: bool = True
    extract_slides: bool = False

    @model_validator(mode="after")
    def resolve_folders(self) -> "BatchProcessPayload":
        values = [*self.folders, *self.paths, *self.folder_paths]
        self.folders = list(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))
        self.folder_ids = list(dict.fromkeys(int(value) for value in self.folder_ids))
        self.video_ids = list(dict.fromkeys(self.video_ids))
        if not self.folders and not self.folder_ids and not self.video_ids:
            raise ValueError("请至少选择一个视频或视频文件夹")
        if not self.import_only and not (self.process_transcript or self.extract_slides):
            raise ValueError("请至少开启一项视频处理")
        if not self.process_transcript and self.force_retranscribe:
            raise ValueError("开启字幕转录后才能重新转写")
        return self


class BatchTrashPayload(BaseModel):
    video_ids: list[Annotated[int, Field(gt=0, strict=True)]] = Field(min_length=1)


class BatchPreviewPayload(BaseModel):
    folders: list[str] = Field(min_length=1)


class AISettingsPayload(BaseModel):
    connection_id: str | None = None
    connection_name: str | None = Field(default=None, min_length=1, max_length=80)
    api_key: str | None = Field(default=None, repr=False)
    remove_key: bool = False
    provider: Literal["deepseek", "openai_compatible"] | None = None
    service_type: Literal["deepseek", "openai_compatible"] | None = None
    base_url: str
    model: str
    max_tokens: int = Field(default=DEFAULT_OUTPUT_TOKENS, ge=256, le=131072)
    output_tokens: int | None = Field(default=None, ge=1, le=131072)
    token_parameter: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    json_mode: bool = True
    timeout_seconds: float = Field(default=DEFAULT_TIMEOUT_SECONDS, ge=5, le=600)
    max_retries: int = Field(default=DEFAULT_MAX_RETRIES, ge=0, le=5)
    request_concurrency: int = Field(
        default=DEFAULT_REQUEST_CONCURRENCY, ge=1, le=MAX_REQUEST_CONCURRENCY, strict=True,
    )
    reasoning_effort: Literal["low", "medium", "high"] = DEFAULT_REASONING_EFFORT

    @field_validator("reasoning_effort", mode="before")
    @classmethod
    def default_missing_reasoning_effort(cls, value: object) -> object:
        return DEFAULT_REASONING_EFFORT if value is None or value == "" else value

    @model_validator(mode="after")
    def resolve_output_tokens(self) -> "AISettingsPayload":
        if self.output_tokens is not None:
            self.max_tokens = max(256, self.output_tokens)
        return self


class AIKeyPayload(BaseModel):
    api_key: str
    base_url: str | None = None
    connection_id: str | None = None


class AIEndpointPayload(BaseModel):
    base_url: str | None = None
    connection_id: str | None = None
    model: str | None = None
    api_key: str | None = Field(default=None, repr=False)
    settings: AISettingsPayload | None = None


class AIConnectionPayload(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    source_id: str | None = None
    settings: AISettingsPayload | None = None
    api_key: str | None = Field(default=None, repr=False)
    remove_key: bool = False


class AIConnectionRenamePayload(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class PickerPayload(BaseModel):
    kind: Literal["file", "directory"]


class JobManager:
    """Single local worker with durable status rows and restart recovery."""

    def __init__(self, provider: "StoreProvider") -> None:
        from classcue.video_transcription.live_transcript import LiveTranscriptBuffer

        self.provider = provider
        self.live_transcripts = LiveTranscriptBuffer()
        from classcue.recall_analysis.events import LiveAnalysisBuffer
        self.live_analysis = LiveAnalysisBuffer()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="classroom-job")
        self._lock = RLock()
        self._futures: dict[str, Future[Any]] = {}
        self._cancel_events: dict[str, Event] = {}
        self._pause_events: dict[str, Event] = {}
        self._deferred: dict[str, tuple] = {}
        self._redispatched: set[str] = set()
        self._resuming: set[str] = set()
        self._closing = False
        self.before_submit = lambda _kind: None

    @staticmethod
    def _timestamp() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _row_payload(row: sqlite3.Row, store=None) -> dict[str, object]:
        options = json.loads(row["request_json"] or "{}").get("options", {})
        return {
            "id": str(row["id"]),
            "video_id": int(row["video_id"]) if row["video_id"] is not None else None,
            "video_name": row["video_name"] if "video_name" in row.keys() else None,
            "job_type": row["job_type"],
            "status": row["status"],
            "stage": row["stage"],
            "progress": float(row["progress"] or 0),
            "message": row["message"] or "",
            "error_message": row["error_message"] or "",
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "created_at": row["created_at"],
            "resource": json.loads(row["resource_json"]) if row["resource_json"] else None,
            "preparation": json.loads(row["preparation_json"]) if row["preparation_json"] else None,
            "cleanup": json.loads(row["cleanup_json"]) if row["cleanup_json"] else None,
            "migration": json.loads(row["request_json"] or "{}").get("migration"),
            "model_id": (json.loads(row["request_json"] or "{}").get("model_id")
                         or (json.loads(row["request_json"] or "{}").get("selection") or {}).get("model_id")),
            **({"alignment": json.loads(row["request_json"] or "{}").get("alignment", {}).get("result")}
               if row["job_type"] == "secondary_view_align" else {}),
            "analysis_modes": options.get("analysis_modes") or ([options["analysis_mode"]] if options.get("analysis_mode") else []),
            "analysis_schemes": {key: {field: value.get(field) for field in ("id", "name", "base_mode", "revision")}
                                 for key, value in options.get("analysis_schemes", {}).items()},
            **JobManager._batch_payload(row, store),
        }

    @staticmethod
    def _batch_payload(row: sqlite3.Row, store=None) -> dict:
        if row["job_type"] in {"course_transcribe", "course_sequence"}:
            state = json.loads(row["request_json"] or "{}")
            entries = state.get("entries", [])
            counts = {status: sum(entry["status"] == status for entry in entries)
                      for status in ("completed", "skipped", "failed")}
            def entry_payload(entry):
                video = store.get_video(entry["video_id"]) if store is not None else None
                status = entry["status"]
                if status == "running" and row["status"] != "running":
                    status = "pending"
                steps = [{**step, "status": "pending" if step["status"] == "running"
                          and row["status"] != "running" else step["status"]}
                         for step in entry.get("steps", [])]
                return {**entry, "status": status, **({"steps": steps} if "steps" in entry else {}),
                        "label": (video["display_name"] or video["filename"]) if video else None}
            return {
                "batch_summary": {**counts, "total": len(entries), "awaiting_ai": 0,
                                  "pending_asr": len(entries) - sum(counts.values())},
                "batch_entries": [entry_payload(entry) for entry in entries],
                **({"message": state["interruption_reason"]} if state.get("interruption_reason") else {}),
            }
        if row["job_type"] != "batch_video_process":
            return {}
        state = json.loads(row["request_json"] or "{}")
        if state.get("version") not in {2, 3}:
            if store is None or (state.get("kind") != "batch" and "items" not in state):
                return {"can_retry": False}
            state = normalize_batch(state, store)
        summary = batch_summary(state, store, source_job_id=row["id"])
        can_retry = not batch_retry_block_reason(row["status"], state, has_work=summary["retryable"] > 0)

        def batch_entry_payload(entry):
            if state.get("version") == 3:
                steps = [
                    {key: ("pending" if key == "status" and value == "running" and row["status"] != "running" else value)
                     for key, value in step.items() if key in {"name", "status", "count", "error"}}
                    for step in entry["steps"]
                ]
                return {
                    **{key: entry.get(key) for key in ("video_id", "source_path", "label", "status", "error", "warning")},
                    "operations": entry["operations"], "steps": steps,
                }
            steps = [entry["ppt_result"]] if entry.get("ppt_result") else []
            errors = entry.get("step_errors", {})
            steps.extend({"name": step, "status": "failed"} for step in errors)
            if entry.get("ai_waiting"):
                steps.append({"name": "ai", "status": "pending"})
            return {
                **{key: entry.get(key) for key in ("video_id", "source_path", "label", "status", "error", "warning")},
                **({"steps": steps} if steps else {}),
            }

        return {
            "batch_summary": summary,
            **({"batch_phase": state["batch_phase"]} if state.get("batch_phase") else {}),
            "can_retry": can_retry,
            **(batch_recovery_warnings(store, state, status=row["status"], job_id=row["id"], can_retry=can_retry)
               if store is not None else {}),
            "import_only": bool(state.get("import_only", False)),
            "batch_entries": [batch_entry_payload(entry) for entry in state.get("entries", [])],
            "folders": state.get("folders", []),
        }

    def is_running(self) -> bool:
        with self._lock:
            return bool(self._closing or self._cancel_events or self.provider.get().list_active_jobs())

    def _record_failure(self, store, job_id: str, exc: BaseException, **context) -> None:
        log_exception(LOGGER, "Background job failed", exc=exc, job_id=job_id, **context)
        if store is None:
            return
        try:
            store.update_job(
                job_id, status="failed", stage="failed", message="任务失败",
                error_message=redact_text(str(exc) or type(exc).__name__),
                finished_at=self._timestamp(),
            )
        except Exception as write_error:
            log_exception(
                LOGGER, "Could not persist job failure", exc=write_error, job_id=job_id,
            )

    def submit(
        self,
        job_type: str,
        video_id: int | None,
        operation: Callable[
            [Callable[[float, str, str | None], None], Callable[[], bool]], object
        ],
        request: dict | None = None,
        *,
        job_id: str | None = None,
        allow_queue: bool = False,
        resume_from: str | None = None,
    ) -> str:
        with self._lock:
            if self._closing:
                raise RuntimeError("后端正在关闭，不能启动新任务。")
            self.before_submit(job_type)
            store = self.provider.get()
            occupied = bool(self._cancel_events or store.list_active_jobs())
            if not allow_queue and not resume_from and occupied:
                raise RuntimeError("已有任务正在运行，请等待当前任务完成。")
            job_id = job_id or uuid.uuid4().hex
            try:
                store.create_job(job_id, job_type, video_id,
                                 request_json=json.dumps(request, ensure_ascii=False) if request else None)
                if occupied:
                    store.update_job(job_id, message="排队中，等待前面的任务完成后自动开始")
                self._cancel_events[job_id] = Event()
                self._pause_events[job_id] = Event()
                if resume_from:
                    self._resuming.add(job_id)
                model_id = (request or {}).get("model_id") or (request or {}).get("options", {}).get("asr_model_id")
                future = self.executor.submit(
                    self._run, job_id, operation, store, job_type, video_id, model_id,
                )
                self._futures[job_id] = future
                return job_id
            except Exception as exc:
                self._futures.pop(job_id, None)
                self._cancel_events.pop(job_id, None)
                self._pause_events.pop(job_id, None)
                self._resuming.discard(job_id)
                self._record_failure(store, job_id, exc, stage="submitting", job_type=job_type)
                raise

    def _run(
        self,
        job_id: str,
        operation: Callable[
            [Callable[[float, str, str | None], None], Callable[[], bool]], object
        ],
        store: VideoStore | None = None,
        job_type: str | None = None,
        video_id: int | None = None,
        model_id: str | None = None,
    ) -> None:
        current_stage = "starting"
        deferred = False

        def should_cancel() -> bool:
            return cancel_event.is_set()

        def checkpoint() -> None:
            if should_cancel():
                raise ProcessingCancelled("用户已请求停止处理")
            event = self._pause_events.get(job_id)
            if event and event.is_set():
                raise PreparationPaused("下载已暂停，已保留文件和续传记录")

        def update(progress: float, message: str, stage: str | None = None) -> None:
            nonlocal current_stage
            checkpoint()
            current_stage = stage or _infer_job_stage(message)
            store.update_job(
                job_id,
                status="running",
                progress=max(0.0, min(1.0, float(progress))),
                message=str(message),
                stage=current_stage,
            )

        try:
            store = store if store is not None else self.provider.get()
            cancel_event = self._cancel_events[job_id]
            with self._lock:
                checkpoint()
                # Release the worker while resource recovery waits for user input.
                # A resumed task gets priority over tasks already in the executor.
                if job_id not in self._resuming and (
                    self._resuming or store.list_paused_jobs()
                    or (self._redispatched and job_id not in self._redispatched)
                ):
                    self._deferred[job_id] = (job_id, operation, store, job_type, video_id, model_id)
                    store.update_job(job_id, message="排队中，等待资源暂停的任务继续或停止")
                    self._redispatched.discard(job_id)
                    deferred = True
                    return
                store.update_job(job_id, status="running", stage=current_stage, message="正在准备处理",
                                 started_at=self._timestamp())

            def report_resource(resource):
                nonlocal current_stage
                if should_cancel():
                    raise ProcessingCancelled("用户已请求停止处理")
                if resource.get("status") == "recovering":
                    current_stage = "recovering"
                store.update_job(job_id, resource_json=json.dumps(resource, ensure_ascii=False),
                                 stage="recovering" if resource.get("status") == "recovering" else None)

            from classcue.video_transcription.preparation_progress import preparation_events
            from classcue.slides.runtime import release_idle_worker
            release_idle_worker(job_type)
            def report_preparation(detail):
                checkpoint()
                store.update_job(job_id, preparation_json=json.dumps(detail, ensure_ascii=False))

            def report_cleanup(detail):
                nonlocal current_stage
                # Cleanup publishes its final deletion counts even after a stop request.
                current_stage = "cleaning"
                fraction = detail.get("phase_progress")
                store.update_job(job_id, cleanup_json=json.dumps(detail, ensure_ascii=False),
                                 progress=fraction if fraction is not None else 0,
                                 stage="cleaning", message=detail["message"])

            from classcue.video_transcription.transcript_events import transcript_observer
            from classcue.recall_analysis.events import analysis_observer

            preview = (
                (lambda segments, watermark: self.live_transcripts.publish(job_id, video_id, segments, watermark))
                if video_id is not None and job_type in {"video_process", "video_transcribe"} else None
            )
            def analysis_preview(current_video, mode, **state):
                if current_video == video_id and job_type in {"video_process", "video_analysis"}:
                    self.live_analysis.publish(job_id, video_id, mode, **state)

            # Cache maintenance must save partial deletion totals before stopping.
            cleanup_checkpoint = (lambda: None) if job_type == "cache_cleanup" else checkpoint
            with analysis_observer(analysis_preview), transcript_observer(preview), resource_events(report_resource), preparation_events(report_preparation, checkpoint=cleanup_checkpoint), cleanup_events(report_cleanup), asr_session():
                result = operation(update, should_cancel)
            if should_cancel() and not (isinstance(result, dict) and result.get("committed")):
                raise ProcessingCancelled("用户已请求停止处理")
            store.update_job(
                job_id,
                status=result.get("job_status", "completed") if isinstance(result, dict) else "completed",
                stage=result.get("job_status", "completed") if isinstance(result, dict) else "completed",
                progress=1.0,
                message=result.get("message", "任务完成") if isinstance(result, dict) else "任务完成",
                finished_at=self._timestamp(),
            )
        except (ResourcePaused, ProcessingCancelled) as exc:
            with self._lock:
                try:
                    if isinstance(exc, ResourcePaused) and should_cancel():
                        release_paused_video(store, job_type, video_id, exc.resume_request or {})
                        exc = ProcessingCancelled("用户已请求停止处理")
                    if isinstance(exc, ResourcePaused):
                        store.update_job(
                            job_id, status="resource_paused", stage="resource_paused",
                            message="资源不足，进度已保存，等待继续", error_message=redact_text(exc),
                            request_json=json.dumps(exc.resume_request, ensure_ascii=False) if exc.resume_request else None,
                            finished_at=self._timestamp(),
                        )
                    else:
                        row = store.get_job(job_id)
                        paused = isinstance(exc, PreparationPaused)
                        store.update_job(
                            job_id, status="interrupted", stage="download_paused" if paused else "interrupted",
                            message="下载已暂停，已保留文件和续传记录" if paused else "已停止处理",
                            error_message="" if paused else redact_text(exc),
                            finished_at=self._timestamp(),
                        )
                        if (row and row["video_id"] is not None and row["status"] != "queued"
                                and row["job_type"] != "secondary_view_align"):
                            store.mark_interrupted_video_failed(int(row["video_id"]))
                except Exception as write_error:
                    log_exception(
                        LOGGER, "Could not persist job interruption", exc=write_error,
                        job_id=job_id, reason=type(exc).__name__,
                    )
        except Exception as exc:
            self._record_failure(
                store, job_id, exc, job_type=job_type, video_id=video_id,
                model_id=model_id, stage=current_stage,
            )
        finally:
            with self._lock:
                if not deferred:
                    self._deferred.pop(job_id, None)
                    self._futures.pop(job_id, None)
                    self._cancel_events.pop(job_id, None)
                    self._pause_events.pop(job_id, None)
                    self._resuming.discard(job_id)
                    self._redispatched.discard(job_id)
                    self._dispatch_deferred()

    def _dispatch_deferred(self) -> None:
        if self._closing or self._resuming or self._redispatched or not self._deferred:
            return
        store = self.provider.get()
        if store.list_paused_jobs():
            return
        for job_id in [key for key in self._cancel_events if key in self._deferred]:
            args = self._deferred.pop(job_id)
            try:
                self._redispatched.add(job_id)
                self._futures[job_id] = self.executor.submit(self._run, *args)
            except Exception as exc:
                self._redispatched.discard(job_id)
                self._futures.pop(job_id, None)
                self._cancel_events.pop(job_id, None)
                self._pause_events.pop(job_id, None)
                self._record_failure(store, job_id, exc, stage="dispatching")

    def stop_all(self) -> None:
        with self._lock:
            store = self.provider.get()
            with store.connect() as connection:
                rows = connection.execute(
                    "SELECT id, job_type FROM processing_jobs WHERE status IN "
                    "('queued', 'running', 'resource_paused', 'awaiting_api')"
                ).fetchall()
            if any(row["job_type"] == "storage_migration" for row in rows):
                raise ValueError("目录迁移会自动完成或恢复原设置，请等待迁移结束")
            self._closing = True
            for event in self._cancel_events.values():
                event.set()
            for row in rows:
                self.cancel(str(row["id"]))

    def pause_preparation(self, job_id: str) -> dict[str, object]:
        with self._lock:
            row = self.provider.get().get_job(job_id)
            if row is None:
                raise KeyError(job_id)
            if row["job_type"] != "asr_prepare":
                raise ValueError("只有独立模型准备任务支持暂停下载")
            if row["status"] not in {"queued", "running"}:
                return self._row_payload(row, self.provider.get())
            detail = json.loads(row["preparation_json"] or "{}")
            if detail.get("phase") in {"installing", "finalizing"} or row["stage"] in {"verifying", "finalizing"}:
                raise ValueError("当前正在安装环境或完成准备，请在权重下载阶段暂停")
            event = self._pause_events.get(job_id)
            if event is None:
                raise ValueError("任务进程已退出，请刷新后继续下载")
            event.set()
            self.provider.get().update_job(job_id, stage="pausing", message="正在暂停，正在保存续传记录…")
            return self._row_payload(self.provider.get().get_job(job_id), self.provider.get())

    def cancel(self, job_id: str) -> dict[str, object]:
        with self._lock:
            existing = self.provider.get().get_job(job_id)
            if existing and existing["job_type"] == "storage_migration":
                raise ValueError("目录迁移会自动完成或恢复原设置，请等待迁移结束")
            event = self._cancel_events.get(job_id)
            if event is not None:
                event.set()
            row = self.provider.get().get_job(job_id)
            if row is None:
                raise KeyError(job_id)
            if row["status"] in {"completed", "failed", "interrupted"}:
                return self._row_payload(row, self.provider.get())
            if row["status"] in {"resource_paused", "awaiting_api"}:
                store = self.provider.get()
                if row["status"] == "resource_paused":
                    request_data = json.loads(row["request_json"] or "{}")
                    release_paused_video(store, row["job_type"], row["video_id"], request_data)
                store.update_job(job_id, status="interrupted", stage="interrupted",
                                 message="已停止暂停的队列，缓存仍保留",
                                 finished_at=self._timestamp())
                self._dispatch_deferred()
                return self._row_payload(self.provider.get().get_job(job_id), self.provider.get())

            future = self._futures.get(job_id)
            if job_id in self._deferred or (future is not None and future.cancel()):
                try:
                    video_id = row["video_id"]
                    self.provider.get().update_job(
                        job_id,
                        status="interrupted",
                        stage="interrupted",
                        message="已停止排队任务",
                        finished_at=self._timestamp(),
                    )
                    if video_id is not None and row["status"] != "queued" and row["job_type"] != "secondary_view_align":
                        self.provider.get().mark_interrupted_video_failed(int(video_id))
                finally:
                    self._futures.pop(job_id, None)
                    self._cancel_events.pop(job_id, None)
                    self._pause_events.pop(job_id, None)
                    self._deferred.pop(job_id, None)
                    self._resuming.discard(job_id)
                    self._redispatched.discard(job_id)
                    self._dispatch_deferred()
            else:
                self.provider.get().update_job(
                    job_id,
                    message="正在停止，等待当前步骤安全退出",
                )
            current = self.provider.get().get_job(job_id)
            return self._row_payload(current or row, self.provider.get())

    def get(self, job_id: str) -> dict[str, object] | None:
        store = self.provider.get()
        row = store.get_job(job_id)
        return self._row_payload(row, store) if row else None

    def recent(self, limit: int = 20) -> list[dict[str, object]]:
        store = self.provider.get()
        return [self._row_payload(row, store) for row in store.list_recent_jobs(limit)]

    def shutdown(self, *, wait: bool = False) -> None:
        with self._lock:
            self._closing = True
            job_ids = list(self._cancel_events)
            for event in self._cancel_events.values():
                event.set()
        for job_id in job_ids:
            try:
                self.cancel(job_id)
            except Exception as exc:
                log_exception(LOGGER, "Job cancellation during shutdown failed", exc=exc, job_id=job_id)
        self.executor.shutdown(wait=wait, cancel_futures=True)
        with self._lock:
            for job_id, future in list(self._futures.items()):
                if future.done():
                    self._futures.pop(job_id, None)
                    self._cancel_events.pop(job_id, None)
                    self._pause_events.pop(job_id, None)


def _infer_job_stage(message: str) -> str:
    text = message.lower()
    if "ai" in text or "筛选" in message:
        return "analyzing"
    if (any(token in message for token in ("转写", "音轨", "字幕", "读取音频"))
            or "transcrib" in text or "vad" in text):
        return "transcribing"
    if "保存重点" in message:
        return "saving_markers"
    if "完成" in message:
        return "completed"
    return "processing"


class StoreProvider:
    """Resolve and pin exactly one database for this server's lifetime."""

    def __init__(self, injected_store: VideoStore | None = None) -> None:
        self.injected_store = injected_store
        self._store = injected_store
        self._database: Path | None = (
            Path(injected_store.path).expanduser().resolve() if injected_store is not None else None
        )

    def database_path(self) -> Path:
        if self._database is None:
            self._database = load_data_root() / "project.db"
        return self._database

    def data_root(self) -> Path:
        return self.database_path().parent

    def get(self) -> VideoStore:
        if self._store is None:
            asr_storage.initialize_import_preference(DIRECTORY_PROJECT_ROOT, self.data_root())
            self._store = VideoStore(self.database_path())
        return self._store

    def library_id(self) -> str:
        return asr_storage.library_identity(DIRECTORY_PROJECT_ROOT, self.database_path())


def _row_to_dict(row: sqlite3.Row) -> dict[str, object]:
    return {key: row[key] for key in row.keys()}


def _video_or_404(store: VideoStore, video_id: int) -> sqlite3.Row:
    video = store.get_video(video_id)
    if video is None:
        raise HTTPException(status_code=404, detail=f"视频 {video_id} 不存在")
    return video


def _marker_or_404(store: VideoStore, marker_id: int) -> sqlite3.Row:
    with store.connect() as connection:
        marker = connection.execute(
            "SELECT * FROM video_markers WHERE id = ?", (marker_id,)
        ).fetchone()
    if marker is None:
        raise HTTPException(status_code=404, detail=f"重点 {marker_id} 不存在")
    return marker


def _marker_rows(
    store: VideoStore,
    video_id: int,
    mode: str | None,
    status: MarkerStatusFilter | None,
) -> list[sqlite3.Row]:
    if status == "excluded":
        rows = store.list_excluded_markers(video_id)
        return [row for row in rows if mode is None or row["analysis_mode"] == mode]

    if status in {"active", "mastered", None}:
        rows = store.list_markers(video_id, mode)
        if status is None:
            return rows
        return [row for row in rows if row["review_status"] == status]

    # ``all`` is intentionally implemented here rather than by changing
    # VideoStore.list_markers(), whose existing contract hides excluded rows.
    with store.connect() as connection:
        if mode is None:
            return connection.execute(
                "SELECT * FROM video_markers WHERE video_id = ? ORDER BY start_ms, id",
                (video_id,),
            ).fetchall()
        return connection.execute(
            """
            SELECT * FROM video_markers
            WHERE video_id = ? AND analysis_mode = ?
            ORDER BY start_ms, id
            """,
            (video_id, mode),
        ).fetchall()


def _iter_file(path: Path, start: int, end: int, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
    remaining = end - start + 1
    with path.open("rb") as source:
        source.seek(start)
        while remaining:
            chunk = source.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _parse_range(value: str, size: int) -> tuple[int, int] | None:
    if not value.startswith("bytes=") or "," in value:
        return None
    range_spec = value[6:].strip()
    if "-" not in range_spec:
        return None
    start_text, end_text = (part.strip() for part in range_spec.split("-", 1))
    try:
        if not start_text:
            suffix_length = int(end_text)
            if suffix_length <= 0:
                return None
            return max(0, size - suffix_length), size - 1
        start = int(start_text)
        if start < 0 or start >= size:
            return None
        end = size - 1 if not end_text else min(int(end_text), size - 1)
        if end < start:
            return None
        return start, end
    except ValueError:
        return None


def create_app(store: VideoStore | None = None) -> FastAPI:
    """Create the local review API around an optional VideoStore instance."""

    provider = StoreProvider(store)
    jobs = JobManager(provider)
    imports = VideoImports()
    lease = DatabaseLease()
    instance_id = uuid.uuid4().hex
    pickers = PickerManager(
        start=lambda kind: start_path_picker(kind),
        read=lambda state: read_path_picker_result(state),
        discard=lambda state: discard_path_picker(state),
    )
    status_cache = AsrStatusCache(
        DIRECTORY_PROJECT_ROOT / ".runtime" / "asr_status_cache.json" if store is None else None,
    )
    storage_migrating = Event()
    updating = Event()
    from classcue.updates.center import UpdateCenter, read_json as read_update_json, write_json as write_update_json
    from classcue.updates.version import VERSION
    from api.updates import router as update_router
    update_center = UpdateCenter(DIRECTORY_PROJECT_ROOT)
    recovery_needs_restart = Event()
    from api.cache_cleanup import router as cache_cleanup_router
    cache_routes, schedule_cache_cleanup = cache_cleanup_router(
        DIRECTORY_PROJECT_ROOT, provider, jobs, update_center,
        on_slide_cleanup=lambda: status_cache.clear_sizes("slides|"),
    )

    def check_storage_before_job(kind):
        if imports.has_conflicts():
            raise RuntimeError("请先完成导入或取消清理，再开始任务")
        if updating.is_set():
            raise RuntimeError("正在准备更新，请等待软件重启")
        if storage_migrating.is_set() and kind != "storage_migration":
            raise RuntimeError("目录正在迁移，请等待迁移完成")
        if (kind != "storage_migration" and (recovery_needs_restart.is_set() or (
                asr_storage.read_configuration(DIRECTORY_PROJECT_ROOT).get("migration_requires_restart")
                and asr_storage.storage_root(DIRECTORY_PROJECT_ROOT) != ACTIVE_ASR_STORAGE_ROOT))):
            raise RuntimeError("模型资源已迁移，请重启软件后再处理或准备模型")
    jobs.before_submit = check_storage_before_job

    async def reap_pickers():
        while True:
            await asyncio.sleep(30)
            try:
                await asyncio.to_thread(pickers.reap_expired)
            except Exception as exc:
                log_exception(LOGGER, "Path picker reaper failed", exc=exc)

    async def maintain_caches():
        from filelock import Timeout
        from classcue.updates.install import cleanup_completed_install

        initial = True
        while True:
            try:
                await asyncio.to_thread(cleanup_completed_install, update_center, VERSION)
            except (OSError, Timeout, ValueError) as exc:
                log_exception(LOGGER, "Completed update artifact cleanup deferred", exc=exc)
            try:
                await asyncio.to_thread(schedule_cache_cleanup, installers_only=initial)
            except RuntimeError:
                # Maintenance waits for a later idle window, never queues ahead of study.
                pass
            except Exception as exc:
                log_exception(LOGGER, "Scheduled cache cleanup deferred", exc=exc)
            initial = False
            await asyncio.sleep(300)

    @asynccontextmanager
    async def lifespan(_api: FastAPI):
        reaper = None
        cache_maintenance = None
        try:
            # Acquire ownership before recovery can alter another server's jobs.
            lease.acquire(provider.database_path())
            configure_logging()
            provider.get().mark_jobs_interrupted()
            from classcue.question_evidence.captures import QuestionCaptures
            QuestionCaptures(provider.get()).collect()
            from classcue.library_edit.legacy_search import LegacySearchFrames
            LegacySearchFrames(provider.get()).collect()
            before_recovery = asr_storage.storage_root(DIRECTORY_PROJECT_ROOT)
            storage_migration.recover_migration(DIRECTORY_PROJECT_ROOT, provider.get())
            try:
                await asyncio.to_thread(recover_managed_rename, provider.get())
            except (OSError, ValueError, KeyError, TypeError) as exc:
                log_exception(LOGGER, "Video rename recovery requires attention; files preserved", exc=exc)
            try:
                await asyncio.to_thread(provider.get().recover_pending_recycle)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                log_exception(LOGGER, "Video delete recovery requires attention; files preserved", exc=exc)
            provider.get().begin_library_edit_session()
            if before_recovery != asr_storage.storage_root(DIRECTORY_PROJECT_ROOT):
                # Modules may already have captured the uncommitted model path.
                recovery_needs_restart.set()
            reaper = asyncio.create_task(reap_pickers())
            if store is None:
                cache_maintenance = asyncio.create_task(maintain_caches())
                transaction_path = update_center.directory / "transaction.json"
                transaction = read_update_json(transaction_path, {})
                if (transaction.get("status") == "installed" and transaction.get("version") == VERSION
                        and update_center.portable()):
                    transaction.update(status="completed", message="新版本已启动；程序和数据库备份已保留")
                    write_update_json(transaction_path, transaction)
                update_center.start_background()
            yield
        finally:
            if cache_maintenance is not None:
                cache_maintenance.cancel()
                try:
                    await cache_maintenance
                except asyncio.CancelledError:
                    pass
            if getattr(_api.state, "device_transfers", None) is not None:
                await asyncio.to_thread(_api.state.device_transfers.close)
            update_center.close()
            if reaper is not None:
                reaper.cancel()
                try:
                    await reaper
                except asyncio.CancelledError:
                    pass
            try:
                await asyncio.to_thread(pickers.shutdown)
            finally:
                try:
                    await asyncio.to_thread(jobs.shutdown, wait=True)
                finally:
                    from classcue.slides.runtime import close_workers
                    try:
                        await asyncio.to_thread(close_workers)
                    finally:
                        lease.release()

    api = FastAPI(title="课堂视频重点复习 API", version=VERSION, lifespan=lifespan)
    api.include_router(cache_routes)
    api.include_router(denoise_router)
    api.include_router(question_router(
        provider, jobs, lambda: asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
    ))
    api.include_router(materials_router(provider, jobs))
    api.include_router(course_identity_router(provider))
    api.include_router(study_bookmarks_router(provider))
    api.include_router(secondary_alignment_router(provider, jobs, storage_migrating.is_set))
    from api.clip_discussion import router as clip_discussion_router
    api.include_router(clip_discussion_router(
        provider, jobs._lock,
        lambda: asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
    ))
    api.include_router(update_router(update_center, jobs, provider, storage_migrating, updating))
    api.state.update_center = update_center
    api.state.updating = updating
    api.state.jobs = jobs
    api.state.video_imports = imports
    api.state.pickers = pickers
    api.state.database_lease = lease
    api.state.asr_status_cache = status_cache
    api.state.storage_migrating = storage_migrating

    @api.exception_handler(study_share.ShareError)
    async def share_error(_request: Request, exc: study_share.ShareError):
        return JSONResponse(status_code=exc.status, content={"detail": str(exc)})

    @api.middleware("http")
    async def guard_storage_migration(request: Request, call_next):
        if updating.is_set() and request.method not in {"GET", "HEAD", "OPTIONS"} and request.url.path != "/api/updates/cancel-install":
            return JSONResponse(status_code=409, content={"detail": "正在准备更新，请等待软件重启"})
        if storage_migrating.is_set() and request.method not in {"GET", "HEAD", "OPTIONS"}:
            return JSONResponse(status_code=409, content={"detail": "目录正在迁移，请等待迁移完成后操作"})
        return await call_next(request)

    @api.middleware("http")
    async def reject_untrusted_request_sources(request: Request, call_next):
        reason = _untrusted_request_reason(request)
        if reason is not None:
            return JSONResponse(status_code=403, content={"detail": reason})
        return await call_next(request)

    @api.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception):
        log_exception(
            LOGGER, "Unhandled API error", exc=exc, instance_id=instance_id,
            method=request.method, endpoint=request.url.path,
        )
        return JSONResponse(status_code=500, content={"detail": "后端发生异常，请查看本地诊断日志"})

    def library_payload() -> dict[str, object]:
        root = provider.data_root()
        database_path = provider.database_path()
        audio_dir = asr_storage.audio_directory(DIRECTORY_PROJECT_ROOT, root)
        active_jobs = provider.get().list_active_jobs()
        return {
            "data_root": str(root),
            "database_path": str(database_path),
            "temporary_audio_dir": str(audio_dir),
            "video_count": len(provider.get().list_videos()),
            "processing": bool(active_jobs),
            "active_job_id": str(active_jobs[0]["id"]) if active_jobs else None,
            "library_id": provider.library_id(),
            "library_scope": asr_storage.library_scope(DIRECTORY_PROJECT_ROOT, database_path),
        }

    @api.get("/api/library/status")
    def get_library_status() -> dict[str, object]:
        return library_payload()

    def directories_payload() -> dict[str, object]:
        root = provider.data_root()
        assets = asr_storage.storage_root(DIRECTORY_PROJECT_ROOT)
        logs = asr_storage.log_directory(DIRECTORY_PROJECT_ROOT)
        paused = bool(provider.get().list_paused_jobs())
        videos = asr_storage.video_directory(DIRECTORY_PROJECT_ROOT, root)
        audio = asr_storage.audio_directory(DIRECTORY_PROJECT_ROOT, root)
        configured_media = asr_storage.configured_media_root(DIRECTORY_PROJECT_ROOT)
        media = configured_media
        if media is None and videos.parent == audio.parent:
            media = videos.parent
        with provider.get().connect() as connection:
            migration_row = connection.execute(
                "SELECT * FROM processing_jobs WHERE job_type = 'storage_migration' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            ).fetchone()
        return {
            "media_storage_root": str(media) if media is not None else None,
            "media_storage_bound": configured_media is not None,
            "media_storage_default_root": str(root),
            "asr_storage_root": str(assets),
            "audio_cache_dir": str(asr_storage.audio_directory(DIRECTORY_PROJECT_ROOT, root)),
            "audio_cache_default_dir": str(root / "temporary_audio"),
            "video_library_dir": str(asr_storage.video_directory(DIRECTORY_PROJECT_ROOT, root)),
            "video_library_default_dir": str(root / "videos"),
            "delete_source_after_import": asr_storage.delete_source_after_import(DIRECTORY_PROJECT_ROOT, root),
            "log_dir": str(logs),
            "model_dir": str(assets / "models" / "asr"),
            "runtime_dir": str(assets / ".runtime"),
            "package_cache_dir": str(assets / ".runtime" / "cache"),
            "active_asr_storage_root": str(ACTIVE_ASR_STORAGE_ROOT),
            "active_log_dir": str(ACTIVE_LOG_DIR),
            "restart_required": assets != ACTIVE_ASR_STORAGE_ROOT or logs != ACTIVE_LOG_DIR,
            "busy": storage_migrating.is_set() or jobs.is_running() or paused,
            "has_paused_jobs": paused,
            "config_dir": str(asr_storage.application_config_directory(DIRECTORY_PROJECT_ROOT)),
            "application_data": application_data_migration.status(DIRECTORY_PROJECT_ROOT, provider.database_path()),
            "data_root": str(root),
            "library_id": provider.library_id(),
            "migration_job": JobManager._row_payload(migration_row, provider.get()) if migration_row else None,
        }

    @api.get("/api/settings/directories")
    def get_directories() -> dict[str, object]:
        try:
            return directories_payload()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def check_application_data_change(payload):
        if updating.is_set():
            raise HTTPException(status_code=409, detail="正在准备更新")
        if payload.library_id != provider.library_id():
            raise HTTPException(status_code=409, detail="视频库身份已变化，请刷新设置")
        if storage_migrating.is_set() or jobs.is_running() or provider.get().list_paused_jobs():
            raise HTTPException(status_code=409, detail="请先完成或停止任务，再迁移应用数据")

    @api.post("/api/settings/application-data/preview")
    def preview_application_data(payload: ApplicationDataPayload):
        with jobs._lock:
            check_application_data_change(payload)
            try:
                return application_data_migration.public_plan(application_data_migration.plan(
                    DIRECTORY_PROJECT_ROOT, provider.database_path(), payload.destination,
                ))
            except (ValueError, OSError) as exc:
                raise HTTPException(status_code=400, detail=f"无法迁移应用数据：{exc}") from exc

    @api.post("/api/settings/application-data/migrate", status_code=202)
    def migrate_application_data(payload: ApplicationDataPayload, background: BackgroundTasks):
        with jobs._lock:
            check_application_data_change(payload)
            try:
                application_data_migration.require_owned_launcher(DIRECTORY_PROJECT_ROOT, instance_id)
                record = application_data_migration.schedule(
                    DIRECTORY_PROJECT_ROOT, provider.database_path(), payload.destination, payload.plan_id,
                )
                storage_migrating.set()
                def restart():
                    try:
                        process = application_data_migration.restart_owned_application(DIRECTORY_PROJECT_ROOT, instance_id, record["id"])
                        # Usually this API process exits during the helper's restart.
                        # If ownership checks fail before shutdown, restore interactivity.
                        if process.wait() != 0:
                            raise RuntimeError("自动重启未完成，请查看本地启动日志")
                    except Exception as exc:
                        record.update(status="failed", message=f"无法启动迁移重启：{exc}")
                        application_data_migration._write_json(application_data_migration.journal_path(DIRECTORY_PROJECT_ROOT), record)
                        storage_migrating.clear()
                background.add_task(restart)
                return {"id": record["id"], "status": "restarting"}
            except (ValueError, OSError) as exc:
                raise HTTPException(status_code=400, detail=f"无法迁移并重启：{exc}") from exc

    def check_directory_change(payload):
        if updating.is_set():
            raise HTTPException(status_code=409, detail="正在准备更新")
        if payload.library_id is not None and payload.library_id != provider.library_id():
            raise HTTPException(status_code=409, detail="连接的视频库已变化，请刷新目录设置后重试")
        if storage_migrating.is_set() or jobs.is_running() or provider.get().list_paused_jobs():
            raise HTTPException(status_code=409, detail="请先完成或停止正在运行、暂停中的任务，再修改存储目录")
        # Protect sources outside the managed library too.
        _media, _videos, audio = asr_storage.resolve_media_directories(
            DIRECTORY_PROJECT_ROOT, provider.data_root(), media_storage_root=payload.media_storage_root,
            video_library_dir=payload.video_library_dir, audio_cache_dir=payload.audio_cache_dir,
        )
        temporary_paths = (
            audio,
            asr_storage.validate_directory(payload.log_dir),
            asr_storage.validate_directory(payload.asr_storage_root) / "models" / "asr",
            asr_storage.validate_directory(payload.asr_storage_root) / ".runtime",
        )
        for video in provider.get().list_videos(include_secondary=True):
            asr_storage.validate_video_directory(Path(video["video_path"]).resolve(), *temporary_paths)

    @api.post("/api/settings/directories/preview")
    def preview_directory_migration(payload: StorageDirectoriesPayload) -> dict:
        with jobs._lock:
            try:
                check_directory_change(payload)
                return storage_migration.public_plan(storage_migration.plan_migration(
                    DIRECTORY_PROJECT_ROOT, provider.get(), payload.model_dump(),
                ))
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"无法迁移目录：{exc}") from exc

    @api.post("/api/settings/directories/migrate", status_code=202)
    def start_directory_migration(payload: StorageMigrationPayload) -> dict:
        with jobs._lock:
            try:
                check_directory_change(payload)
                job_id = uuid.uuid4().hex
                values = payload.model_dump(exclude={"plan_id"}) | {"_job_id": job_id}
                # Re-inventory in the worker; its signature must match the reviewed plan.
                def operation(_update, cancelled):
                    last_report = 0
                    def checkpoint():
                        if cancelled():
                            raise ProcessingCancelled("目录迁移已停止，原文件保留")
                    def report(detail):
                        nonlocal last_report
                        now = time.monotonic()
                        if now - last_report < .2 and detail["phase"] in {"copying", "verifying"}:
                            return
                        last_report = now
                        total = detail["bytes_total"]
                        progress = .9 * detail["bytes_completed"] / max(1, total)
                        if detail["phase"] == "completed":
                            progress = 1
                        provider.get().update_job(
                            job_id, stage=detail["phase"], progress=progress,
                            message={"copying": "正在复制文件", "verifying": "正在校验文件",
                                     "committing": "正在切换目录", "cleaning": "正在清理原文件",
                                     "completed": "目录迁移完成"}[detail["phase"]],
                            request_json=json.dumps({"migration": detail}, ensure_ascii=False),
                        )
                    try:
                        return storage_migration.migrate(
                            DIRECTORY_PROJECT_ROOT, provider.get(), values, expected_plan=payload.plan_id,
                            report=report, checkpoint=checkpoint,
                        )
                    finally:
                        storage_migrating.clear()
                storage_migrating.set()
                try:
                    jobs.submit("storage_migration", None, operation, job_id=job_id)
                except BaseException:
                    storage_migrating.clear()
                    raise
                return {"job_id": job_id}
            except (OSError, ValueError, RuntimeError) as exc:
                raise HTTPException(status_code=400, detail=f"无法迁移目录：{exc}") from exc

    @api.put("/api/settings/directories")
    def update_directories(payload: StorageDirectoriesPayload) -> dict[str, object]:
        # Retain the synchronous API for local clients; it uses the same safe mover.
        with jobs._lock:
            claimed = False
            try:
                check_directory_change(payload)
                storage_migrating.set()
                claimed = True
                storage_migration.migrate(DIRECTORY_PROJECT_ROOT, provider.get(), payload.model_dump())
                storage_migrating.clear()
                return directories_payload()
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"无法保存存储目录：{exc}") from exc
            finally:
                if claimed:
                    storage_migrating.clear()

    @api.get("/api/pickers")
    def invalid_picker_get() -> dict[str, str]:
        raise HTTPException(status_code=405, detail="请使用 POST /api/pickers 创建选择器")

    @api.post("/api/pickers")
    def create_picker(payload: PickerPayload) -> dict[str, str]:
        try:
            return pickers.create(payload.kind)
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.get("/api/pickers/{picker_id}")
    def get_picker(picker_id: str) -> dict[str, object]:
        try:
            return pickers.get(picker_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="选择器不存在") from exc

    @api.delete("/api/pickers/{picker_id}")
    def cancel_picker(picker_id: str) -> dict[str, object]:
        try:
            return pickers.cancel(picker_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="选择器不存在") from exc

    @api.get("/api/health")
    def health() -> dict[str, str]:
        return {
            "status": "ok", "library_id": provider.library_id(),
            "service": "classroom-video-study", "instance_id": instance_id, "version": VERSION,
        }

    def video_file_change_locks(*, exclude_job_id: str | None = None) -> tuple[dict[int, str], str | None]:
        store = provider.get()
        locked = {}
        if storage_migrating.is_set():
            return locked, "目录正在迁移，请等待迁移完成后修改文件名"
        for row in [*store.list_active_jobs(), *store.list_paused_jobs()]:
            if str(row["id"]) == exclude_job_id:
                continue
            if row["job_type"] == "storage_migration":
                return locked, "目录正在迁移，请等待迁移完成后修改文件名"
            reason = ("该视频被资源暂停任务占用，请继续或停止任务后修改文件名"
                      if row["status"] == "resource_paused"
                      else "该视频在处理任务或批次队列中，请完成或停止任务后修改文件名")
            if row["video_id"] is not None:
                locked[int(row["video_id"])] = reason
            if row["job_type"] == "secondary_view_align":
                snapshot = json.loads(row["request_json"] or "{}").get("alignment", {}).get("snapshot", {})
                if snapshot.get("secondary_id"):
                    locked[int(snapshot["secondary_id"])] = reason
            if row["job_type"] not in {"batch_video_process", "course_transcribe", "course_sequence"}:
                continue
            try:
                state = json.loads(row["request_json"] or "{}")
                # Legacy queues store (ID, path) pairs; durable queues keep all entries.
                ids = [item[0] for item in state.get("items", [])]
                for entry in state.get("entries", []):
                    if entry.get("video_id"):
                        ids.append(entry["video_id"])
                        continue
                    existing = store.get_video_by_path(entry["source_path"]) if entry.get("source_path") else None
                    if existing is None and entry.get("content_hash"):
                        existing = store.get_video_by_hash(entry["content_hash"])
                    if existing is not None:
                        ids.append(existing["id"])
                for video_id in ids:
                    locked[int(video_id)] = reason
            except (ValueError, TypeError, KeyError, IndexError, AttributeError):
                return locked, "批次队列信息暂不可用，请完成或停止任务后修改文件名"
        return locked, None

    def video_payload(
        video: sqlite3.Row, importance_counts: dict[str, int] | None = None,
        file_locks: tuple[dict[int, str], str | None] | None = None,
    ) -> dict[str, object]:
        if importance_counts is None:
            importance_counts = provider.get().marker_importance_counts(int(video["id"])).get(int(video["id"]), {})
        locked, global_reason = file_locks if file_locks is not None else video_file_change_locks()
        return {
            "id": int(video["id"]),
            "name": video["display_name"] or video["filename"],
            "display_name": video["display_name"],
            "filename": video["filename"],
            "duration_ms": int(video["duration_ms"]),
            "source_path": video["video_path"],
            "video_path": video["video_path"],
            "source_folder": video["source_folder"],
            "folder_id": int(video["library_folder_id"]) if video["library_folder_id"] is not None else None,
            "library_order": int(video["library_order"] or 0),
            "status": video["status"],
            "file_change_block_reason": global_reason or locked.get(int(video["id"])),
            "transcription_model": video["transcription_model"] if "transcription_model" in video.keys() else "",
            "has_transcript": bool(video["has_transcript"]) if "has_transcript" in video.keys()
            else provider.get().has_transcript(int(video["id"])),
            "created_at": video["created_at"],
            "source_size": int(video["source_size"]),
            "source_mtime_ns": int(video["source_mtime_ns"]),
            "slide_count": int(video["slide_count"]) if "slide_count" in video.keys() else 0,
            "library_id": provider.library_id(),
            "marker_importance_counts": {level: importance_counts.get(level, 0)
                                         for level in ("standard", "important", "critical")},
        }

    def video_payloads(videos: list[sqlite3.Row]) -> list[dict[str, object]]:
        counts = provider.get().marker_importance_counts()
        file_locks = video_file_change_locks()
        return [video_payload(video, counts.get(int(video["id"]), {}), file_locks) for video in videos]

    def folder_payload(folder: sqlite3.Row) -> dict[str, object]:
        store = provider.get()
        folder_id = int(folder["id"])
        return {
            "id": folder_id,
            "name": folder["name"],
            "parent_id": int(folder["parent_id"]) if folder["parent_id"] is not None else None,
            "library_order": int(folder["library_order"] or 0),
            "created_at": folder["created_at"],
            "updated_at": folder["updated_at"],
            "video_count": int(folder["video_count"]) if "video_count" in folder.keys()
            else len(store.list_folder_videos(folder_id)),
            "marker_importance_counts": {
                level: int(folder[f"{level}_count"]) for level in ("standard", "important", "critical")
            },
            "library_id": provider.library_id(),
        }

    def folder_or_404(folder_id: int) -> sqlite3.Row:
        folder = provider.get().get_folder(folder_id)
        if folder is None:
            raise HTTPException(status_code=404, detail=f"文件夹 {folder_id} 不存在")
        return folder

    def asr_status_fingerprint(model_id: str) -> str:
        model = get_model(model_id)
        runtime_names = {
            "qwen": ("qwen-asr",), "firered": ("firered-asr2",),
            "paraformer": ("paraformer-cpu", "paraformer-gpu"),
            "nano": ("fun-asr-nano-cpu", "fun-asr-nano-gpu"),
            "dolphin": ("dolphin-cpu", "dolphin-gpu"),
        }.get(model.engine, ())
        paths = [MODEL_ROOT / model.id / "ready.json"]
        paths.extend(MODEL_ROOT.parent.parent / ".runtime" / name / "ready.json" for name in runtime_names)
        # Earlier full snapshots did not include device identity for these engines.
        signatures = ["gpu-device-v1"] if model.engine in {"qwen", "firered"} else []
        if model.engine in {"paraformer", "dolphin"}:
            signatures.append("cpu-gpu-readiness-v1")
        for path in paths:
            try:
                stat = path.stat()
                signatures.append((stat.st_mtime_ns, stat.st_size))
            except OSError:
                signatures.append(None)
        return hashlib.sha256(json.dumps(signatures).encode()).hexdigest()[:12]

    def asr_status_key(model_id: str) -> str:
        model = get_model(model_id)
        device = {
            "firered": selected_firered_device,
            "paraformer": selected_paraformer_device,
            "nano": selected_nano_device,
            "dolphin": selected_dolphin_device,
        }.get(model.engine, lambda: "")()
        return f"{MODEL_ROOT}|{model.id}|{device}|{asr_status_fingerprint(model.id)}"

    def invalidate_asr_status(model_id: str, *, sizes: bool = True) -> None:
        status_cache.invalidate(f"{MODEL_ROOT}|{get_model(model_id).id}|", sizes=sizes)

    from classcue.video_transcription.setup import ASRSetup
    asr_setup = ASRSetup(jobs, invalidate=invalidate_asr_status)

    def asr_model_payload(
        model_id: str, *, inspect_status: bool = True, full_check: bool = True,
        refresh_gpu: bool = False,
    ) -> dict[str, object]:
        model = get_model(model_id)
        retired = model.id in RETIRED_MODELS
        downloaded = model_is_downloaded(model.id) if inspect_status else None
        size_key = f"{MODEL_ROOT}|{model.id}|{asr_status_fingerprint(model.id)}"
        size = (
            status_cache.size(size_key + "|model-size", lambda: cache_size(model.id))
            if inspect_status and full_check else None
        )
        device_for_engine = {
            "firered": selected_firered_device, "paraformer": selected_paraformer_device,
            "nano": selected_nano_device, "dolphin": selected_dolphin_device,
        }.get(model.engine)
        device = device_for_engine() if device_for_engine else None
        dual_device_runtime = {
            "paraformer": paraformer_runtime_is_ready, "dolphin": dolphin_runtime_is_ready,
        }.get(model.engine)
        runtime_ready = (
            runtime_is_ready() if model.engine == "qwen" and inspect_status else
            firered_runtime_is_ready(device) if model.engine == "firered" and inspect_status else
            dual_device_runtime(device) if dual_device_runtime and inspect_status else
            nano_runtime_is_ready(device) if model.engine == "nano" and inspect_status else
            True if model.engine not in {"qwen", "firered", "paraformer", "nano", "dolphin"} else None
        )
        cpu_runtime_ready = None
        if model.engine == "firered" and inspect_status:
            cpu_runtime_ready = firered_runtime_is_ready("cpu")
        if dual_device_runtime and inspect_status:
            if device == "cpu":
                cpu_runtime_ready = runtime_ready
            elif full_check:
                cpu_runtime_ready = dual_device_runtime("cpu")
        recommendations = {
            "whisper-turbo": "日常课程，速度优先",
            "whisper-large-v3": "嘈杂音频或更看重识别准确率",
            "qwen3-asr-1.7b": "需要 Qwen 强制对齐或中文识别增强",
            "fireredasr2-aed": "官方 FireRedVAD 切段 + AED 字词时间戳，适合中文长课程",
            "paraformer-large-cpu": "中文离线转写，官方 BiCIF 字词时间戳 + FSMN-VAD",
            "fun-asr-nano-2512": "中文会议转写，官方 CTC 字级时间戳 + FSMN-VAD",
            "dolphin-small-cn": "中文与方言离线转写，CTC 时间戳 + 批量编码",
        }
        capabilities = (
            ["word_timestamps", "vad"] if model.engine in {"firered", "paraformer", "nano", "dolphin"}
            else []
        )
        gpu_probe = {
            "paraformer": paraformer_cuda_status,
            "nano": nano_cuda_status if not retired else None,
            "dolphin": dolphin_cuda_status,
        }.get(model.engine)
        gpu_status = (
            (gpu_probe(refresh=True) if refresh_gpu else gpu_probe())
            if gpu_probe and inspect_status and full_check else {}
        )
        if model.engine in {"qwen", "firered"} and inspect_status and full_check:
            python = qwen_runtime_python() if model.engine == "qwen" else firered_runtime_python()
            gpu_status = inspect_cuda_device(
                python, bool(runtime_ready) if model.engine == "qwen" else firered_runtime_is_ready("gpu"),
                "Qwen" if model.engine == "qwen" else "FireRedASR2S",
            )
            from classcue.video_transcription.gpu_status import has_nvidia
            gpu_status["gpu_prepare_available"] = has_nvidia()
        runtime_scan = {
            "qwen": runtime_size, "firered": firered_runtime_size, "paraformer": paraformer_runtime_size,
            "nano": nano_runtime_size, "dolphin": dolphin_runtime_size,
        }.get(model.engine)
        storage = {}
        if runtime_scan and inspect_status and full_check:
            from classcue.storage.install_cache import install_cache_targets
            from classcue.storage.torch_packages import ASR_ENVIRONMENTS, STORE, cached_storage_stats, runtime_targets
            root = MODEL_ROOT.parent.parent / ".runtime"
            names = ASR_ENVIRONMENTS.get(model.engine, ())
            if names and (root / STORE).is_dir():
                if dual_device_runtime:
                    names = tuple(name for name in names if name.endswith(f"-{device}"))
                owners = [model.engine] if model.engine in {"qwen", "firered"} else names
                targets = [target for name in names for target in runtime_targets(root / name, name)]
                targets.extend(install_cache_targets(root, owners))
                storage = cached_storage_stats(root, [path for path, _ in targets], refresh=refresh_gpu)
        return {
            "id": model.id,
            "model_id": model.id,
            "name": model.label,
            "label": model.label,
            "engine": model.engine,
            "selectable": not retired,
            "retired_notice": NANO_RETIRED_NOTICE if retired else None,
            "downloaded": downloaded,
            "cache_size": size,
            "cache_size_bytes": size,
            "cache_size_display": format_size(int(size or 0)) if size is not None else None,
            "qwen_runtime_ready": runtime_ready if model.engine == "qwen" else None,
            "qwen_ready": runtime_ready if model.engine == "qwen" else None,
            "firered_runtime_ready": runtime_ready if model.engine == "firered" else None,
            "paraformer_runtime_ready": runtime_ready if model.engine == "paraformer" else None,
            "nano_runtime_ready": runtime_ready if model.engine == "nano" else None,
            "dolphin_runtime_ready": runtime_ready if model.engine == "dolphin" else None,
            "cpu_runtime_ready": cpu_runtime_ready,
            "gpu_runtime_ready": runtime_ready if dual_device_runtime and device == "gpu" and not full_check else None,
            "batch_size": 6 if model.engine == "nano" else 8 if model.engine == "dolphin" else None,
            "timestamp_batch_mode": "sequential" if model.engine == "nano"
            else "batched-encoder" if model.engine == "dolphin" else None,
            "aed_ready": bool(runtime_ready and downloaded)
            if model.engine == "firered" and inspect_status else None,
            "supports_aed": model.engine == "firered",
            "capabilities": capabilities,
            "model_family": (
                "FireRedASR2" if model.engine == "firered"
                else model.engine
            ),
            "runtime_size_bytes": (
                status_cache.size(size_key + "|runtime-size", runtime_scan)
                if runtime_scan and inspect_status and full_check else None
            ),
            "recommended_use": recommendations.get(model.id, ""),
            "recommendation": recommendations.get(model.id, ""),
            "selected": model.id == selected_model_id(),
            "device": device,
            "cpu_notice": FIRERED_CPU_NOTICE if model.engine == "firered" else None,
            "cpu_available": True if model.engine == "firered" else None,
            **storage,
            **gpu_status,
        }

    observation_fields = {
        "downloaded", "cache_size", "cache_size_bytes", "cache_size_display", "runtime_size_bytes",
        "exclusive_bytes", "shared_bytes", "reclaimable_bytes",
        "qwen_runtime_ready", "qwen_ready", "firered_runtime_ready", "paraformer_runtime_ready",
        "nano_runtime_ready", "dolphin_runtime_ready", "aed_ready", "gpu_available",
        "cpu_runtime_ready", "gpu_runtime_ready", "gpu_prepare_available", "gpu_unavailable_reason", "gpu_name",
        "gpu_total_memory_mib", "gpu_batch_size",
    }

    def asr_snapshot(model_id: str, active_jobs=None) -> dict[str, object]:
        payload = asr_model_payload(model_id, inspect_status=False)
        saved = status_cache.peek(asr_status_key(model_id))
        if saved:
            payload.update({key: value for key, value in saved["data"].items() if key in observation_fields})
        payload["inspection_status"] = "cached" if saved else "unknown"
        payload["status_checked_at"] = saved["checked_at"] if saved else None
        payload.update(active_job_id=None, active_job_kind=None)
        for row in active_jobs if active_jobs is not None else provider.get().list_active_jobs():
            if row["job_type"] not in {"asr_prepare", "asr_delete", "asr_download_cleanup", "asr_runtime_delete"}:
                continue
            request = json.loads(row["request_json"] or "{}")
            if request.get("model_id") == payload["id"]:
                payload.update(active_job_id=row["id"],
                               active_job_kind={"asr_prepare": "preparing", "asr_delete": "deleting",
                                                "asr_download_cleanup": "cleaning_partial",
                                                "asr_runtime_delete": "cleaning_runtime"}[row["job_type"]])
                break
        payload["download_state"] = download_snapshot(model_id, active=payload["active_job_kind"] == "preparing")
        return payload

    @api.get("/api/asr/models")
    def list_asr_models() -> list[dict[str, object]]:
        active = provider.get().list_active_jobs()
        return [asr_snapshot(model_id, active) for model_id in MODELS]

    @api.get("/api/asr/models/{model_id}/status")
    def get_asr_model_status(
        model_id: str, full: bool = Query(default=True), refresh: bool = Query(default=False),
    ) -> dict[str, object]:
        try:
            key = asr_status_key(model_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        previous = status_cache.peek(key)

        def inspect() -> dict:
            if refresh and full:
                status_cache.clear_sizes(f"{MODEL_ROOT}|{get_model(model_id).id}|")
            payload = asr_model_payload(model_id, full_check=full, refresh_gpu=refresh)
            return {
                name: value for name, value in payload.items()
                if name in observation_fields and (full or value is not None)
            }
        try:
            status_cache.inspect(key, inspect, full=full, refresh=refresh)
        except Exception as exc:
            log_exception(LOGGER, "ASR status inspection failed", exc=exc, model_id=model_id)
            raise HTTPException(status_code=503, detail="模型状态检查失败，可重新检查；上次结果仍保留") from exc
        payload = asr_snapshot(model_id)
        current = status_cache.peek(key)
        if current and payload["status_checked_at"] is not None:
            payload["inspection_status"] = (
                "cached" if previous and previous["revision"] == current["revision"] else "ready"
            )
        return payload

    @api.get("/api/asr/models/{model_id}/resource-profile")
    def get_asr_resource_profile(model_id: str) -> dict[str, object]:
        try:
            model = get_model(model_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if model.engine != "firered":
            raise HTTPException(status_code=400, detail="Resource profile is only available for FireRed")
        try:
            return resource_profile()
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"FireRed resource probe failed: {exc}") from exc

    @api.put("/api/asr/selection")
    def put_asr_selection(payload: ASRSelectionPayload) -> dict[str, object]:
        try:
            model = get_model(payload.model_id)
            options = {"firered_device": payload.firered_device,
                       "paraformer_device": payload.paraformer_device}
            if payload.nano_device is not None:
                options["nano_device"] = payload.nano_device
            if payload.dolphin_device is not None:
                options["dolphin_device"] = payload.dolphin_device
            select_model(model.id, **options)
            invalidate_asr_status(model.id, sizes=False)
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        # Selection must not trigger a disk scan.
        return {"model_id": model.id, "selected": True,
                "firered_device": selected_firered_device(),
                "paraformer_device": selected_paraformer_device(),
                "nano_device": selected_nano_device(),
                "dolphin_device": selected_dolphin_device()}

    @api.get("/api/asr/selection")
    def get_asr_selection() -> dict[str, object]:
        return asr_snapshot(selected_model_id())

    @api.post("/api/asr/models/{model_id}/prepare", status_code=202)
    def prepare_asr(model_id: str, device: Literal["cpu", "gpu"] | None = Query(default=None)) -> dict[str, object]:
        try:
            model = get_model(model_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        try:
            require_selectable_model(model.id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if device is not None and model.engine not in {"firered", "paraformer", "nano", "dolphin"}:
            raise HTTPException(status_code=400, detail="此模型不接受独立设备参数")
        gpu_status = (dolphin_cuda_status if model.engine == "dolphin"
                      else paraformer_cuda_status if model.engine == "paraformer" else nano_cuda_status)
        if device == "gpu":
            from classcue.video_transcription.gpu_status import has_nvidia
            available = has_nvidia() if model.engine == "firered" else gpu_status()["gpu_prepare_available"]
            if not available:
                raise HTTPException(status_code=400, detail="GPU 无法使用 PyTorch 2.10，请准备 CPU 环境。")

        def operation(
            update: Callable[[float, str, str | None], None],
            _should_cancel: Callable[[], bool],
        ) -> object:
            invalidate_asr_status(model.id)
            progress = lambda value, message: update(value, message, "preparing")
            try:
                if device is not None and model.engine == "dolphin":
                    prepare_asr_model(model.id, progress, dolphin_device=device)
                elif device is not None and model.engine == "firered":
                    prepare_asr_model(model.id, progress, firered_device=device)
                elif device is not None and model.engine == "nano":
                    prepare_asr_model(model.id, progress, nano_device=device)
                elif device is not None:
                    prepare_asr_model(model.id, progress, paraformer_device=device)
                else:
                    prepare_asr_model(model.id, progress)
            finally:
                invalidate_asr_status(model.id)
            return {"model_id": model.id}

        try:
            job_id = jobs.submit("asr_prepare", None, operation, request={"model_id": model.id})
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"job_id": job_id, "model_id": model.id}

    @api.post("/api/asr/models/{model_id}/download/resume", status_code=202)
    def resume_asr_download(model_id: str) -> dict[str, object]:
        try:
            model = require_selectable_model(model_id)
            state = download_snapshot(model.id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if state is None:
            raise HTTPException(status_code=409, detail="没有可继续的模型下载，请重新准备模型")
        if not state["resumable"]:
            raise HTTPException(status_code=409, detail="模型已就绪，可清理遗留下载文件，无需继续下载")
        device = state.get("device")
        try:
            with jobs._lock:
                resumed = asr_setup.resume_download(provider.get(), model.id, device)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if resumed is not None:
            return resumed
        return prepare_asr(model.id, device=device if device in {"cpu", "gpu"} else None)

    @api.delete("/api/asr/models/{model_id}/download/incomplete", status_code=202)
    def cleanup_asr_download(model_id: str) -> dict[str, object]:
        try:
            model = get_model(model_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        def operation(update, _should_cancel):
            update(0, "正在清理未完成下载，保留已完成权重和运行环境", "cleaning")
            try:
                released = cleanup_incomplete(model.id)
            finally:
                invalidate_asr_status(model.id)
            return {"released_bytes": released}

        try:
            job_id = jobs.submit("asr_download_cleanup", None, operation, request={"model_id": model.id})
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"job_id": job_id, "model_id": model.id}

    @api.delete("/api/asr/models/{model_id}", status_code=202)
    def delete_asr(model_id: str, remove_runtime: bool = Query(default=False)) -> dict[str, object]:
        try:
            model = get_model(model_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        def operation(
            update: Callable[[float, str, str | None], None],
            _should_cancel: Callable[[], bool],
        ) -> object:
            update(0, f"释放 {model.label} 已加载模型并清理缓存", "cleaning")
            invalidate_asr_status(model.id)
            try:
                released = clear_asr_model(model.id, remove_runtime=remove_runtime)
            finally:
                invalidate_asr_status(model.id)
            return {"released_bytes": released}

        try:
            job_id = jobs.submit("asr_delete", None, operation,
                                 request={"model_id": model.id, "remove_runtime": remove_runtime})
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"job_id": job_id, "model_id": model.id}

    @api.delete("/api/asr/models/{model_id}/runtime", status_code=202)
    def delete_asr_runtime(model_id: str, device: Literal["cpu", "gpu"] | None = Query(default=None)) -> dict[str, object]:
        try:
            model = get_model(model_id)
            if model.engine not in {"qwen", "firered", "paraformer", "dolphin", "nano"}:
                raise ValueError("该模型没有可单独清理的推理环境")
            if model.engine in {"qwen", "firered"} and device is not None:
                raise ValueError("该模型使用一个运行环境，请省略设备参数")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        def operation(update, _should_cancel):
            CleanupProgress(f"{model.label} 运行环境").report(
                force=True, phase="checking", message="释放已加载模型，等待文件占用结束")
            invalidate_asr_status(model.id)
            try:
                released = clear_asr_runtime(model.id, device=device)
            finally:
                invalidate_asr_status(model.id)
            return {"released_bytes": released, "message": "运行环境清理完成，模型权重已保留"}

        try:
            job_id = jobs.submit("asr_runtime_delete", None, operation,
                                 request={"model_id": model.id, "device": device})
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"job_id": job_id, "model_id": model.id}

    def ai_settings_payload() -> dict[str, object]:
        try:
            settings = load_provider_settings()
        except ValueError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        profile = settings.active_profile
        provider_name = interface_provider(profile)
        key = resolve_interface_key(profile, settings)
        return {
            "connection_id": getattr(settings, "active_connection_id", "default"),
            "connection_name": getattr(getattr(settings, "active_connection", None), "name", ""),
            "connections": [
                {"id": connection.id, "name": connection.name, "base_url": connection.profile.base_url,
                 "model": connection.profile.model,
                 "has_api_key": bool(resolve_interface_key(connection.profile, settings))}
                for connection in getattr(settings, "connections", [])
            ],
            "provider": provider_name,
            "service_type": provider_name,
            "base_url": profile.base_url,
            "model": profile.model,
            "max_tokens": profile.max_tokens,
            "output_tokens": profile.max_tokens,
            "token_parameter": profile.token_parameter,
            "json_mode": profile.json_mode,
            "timeout_seconds": profile.timeout_seconds,
            "max_retries": profile.max_retries,
            "request_concurrency": profile.request_concurrency,
            "reasoning_effort": profile.reasoning_effort,
            "has_api_key": bool(key),
            "configured": bool(profile.base_url and profile.model and key),
        }

    def profile_from_ai_payload(payload: AISettingsPayload) -> ProviderProfile:
        try:
            return ProviderProfile(
                base_url=payload.base_url,
                model=payload.model,
                max_tokens=payload.max_tokens,
                token_parameter=payload.token_parameter,
                json_mode=payload.json_mode,
                timeout_seconds=payload.timeout_seconds,
                max_retries=payload.max_retries,
                request_concurrency=payload.request_concurrency,
                reasoning_effort=payload.reasoning_effort,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @api.get("/api/settings/ai")
    def get_ai_settings() -> dict[str, object]:
        return ai_settings_payload()

    def persist_ai_connection(settings: ProviderSettings, api_key: str | None, remove_key: bool) -> None:
        """Commit encrypted credentials and configuration together, restoring on failure."""
        if api_key is not None and (not api_key.strip() or remove_key):
            raise ValueError("API Key 不能为空，也不能同时保存和移除。")
        if api_key is None and not remove_key:
            save_provider_settings(settings)
            return
        key_path = interface_key_path(settings.active_profile)
        disabled_path = key_path.with_suffix(".disabled")
        previous_key = key_path.read_bytes() if key_path.exists() else None
        was_disabled = disabled_path.exists()
        try:
            if remove_key:
                delete_api_key(key_path)
                key_path.parent.mkdir(parents=True, exist_ok=True)
                disabled_path.touch()
            else:
                save_api_key(key_path, api_key.strip())
                disabled_path.unlink(missing_ok=True)
            save_provider_settings(settings)
        except Exception:
            if previous_key is None:
                key_path.unlink(missing_ok=True)
            else:
                key_path.write_bytes(previous_key)
            if was_disabled:
                disabled_path.touch()
            else:
                disabled_path.unlink(missing_ok=True)
            raise

    @api.put("/api/settings/ai")
    def put_ai_settings(payload: AISettingsPayload) -> dict[str, object]:
        profile = profile_from_ai_payload(payload)
        try:
            with provider_settings_lock():
                settings = load_provider_settings()
                if payload.connection_id and payload.connection_id != settings.active_connection_id:
                    raise HTTPException(status_code=409, detail="当前连接已变化，请刷新后保存。")
                updated = settings.with_active_profile(profile)
                if payload.connection_name is not None:
                    updated.active_connection.name = SavedConnection(
                        id=updated.active_connection_id, name=payload.connection_name,
                        profile=updated.active_profile,
                    ).name
                persist_ai_connection(updated, payload.api_key, payload.remove_key)
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"无法保存 AI 配置：{exc}") from exc
        return ai_settings_payload()

    def find_connection(settings: ProviderSettings, connection_id: str) -> SavedConnection:
        connection = next((item for item in settings.connections if item.id == connection_id), None)
        if connection is None:
            raise HTTPException(status_code=404, detail="连接不存在，请刷新连接列表。")
        return connection

    @api.post("/api/settings/ai/connections", status_code=201)
    def create_ai_connection(payload: AIConnectionPayload) -> dict[str, object]:
        try:
            with provider_settings_lock():
                settings = load_provider_settings()
                source = find_connection(settings, payload.source_id) if payload.source_id else None
                connection_id = uuid.uuid4().hex
                profile = profile_from_ai_payload(payload.settings) if payload.settings else (
                    source.profile.model_copy(deep=True) if source else ProviderProfile()
                )
                profile.credential_id = connection_id
                connection = SavedConnection(id=connection_id, name=payload.name, profile=profile)
                copied_key = resolve_interface_key(source.profile, settings) if (
                    source and source.profile.base_url == profile.base_url and not payload.remove_key
                ) else ""
                values = settings.model_dump()
                values["connections"].append(connection.model_dump())
                values["active_connection_id"] = connection_id
                persist_ai_connection(
                    ProviderSettings.model_validate(values),
                    payload.api_key if payload.api_key is not None else copied_key or None,
                    payload.remove_key,
                )
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"无法新增连接：{exc}") from exc
        return ai_settings_payload()

    @api.post("/api/settings/ai/connections/{connection_id}/activate")
    def activate_ai_connection(connection_id: str) -> dict[str, object]:
        try:
            with provider_settings_lock():
                settings = load_provider_settings()
                find_connection(settings, connection_id)
                values = settings.model_dump()
                values["active_connection_id"] = connection_id
                save_provider_settings(ProviderSettings.model_validate(values))
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"无法切换连接：{exc}") from exc
        return ai_settings_payload()

    @api.patch("/api/settings/ai/connections/{connection_id}")
    def rename_ai_connection(connection_id: str, payload: AIConnectionRenamePayload) -> dict[str, object]:
        try:
            with provider_settings_lock():
                settings = load_provider_settings()
                connection = find_connection(settings, connection_id)
                connection.name = SavedConnection(id=connection.id, name=payload.name, profile=connection.profile).name
                save_provider_settings(settings)
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"无法重命名连接：{exc}") from exc
        return ai_settings_payload()

    @api.delete("/api/settings/ai/connections/{connection_id}")
    def delete_ai_connection(connection_id: str) -> dict[str, object]:
        try:
            with provider_settings_lock():
                settings = load_provider_settings()
                find_connection(settings, connection_id)
                values = settings.model_dump()
                values["connections"] = [item for item in values["connections"] if item["id"] != connection_id]
                if settings.active_connection_id == connection_id:
                    values["active_connection_id"] = values["connections"][0]["id"] if values["connections"] else ""
                # Credentials remain encrypted locally so a task using this
                # connection can finish. Deleted connections are no longer selectable.
                save_provider_settings(ProviderSettings.model_validate(values))
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"无法删除连接：{exc}") from exc
        return ai_settings_payload()

    def profile_for_endpoint(base_url: str | None = None, connection_id: str | None = None,
                             model: str | None = None) -> tuple[ProviderProfile, ProviderSettings]:
        try:
            settings = load_provider_settings()
        except ValueError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        profile = find_connection(settings, connection_id).profile if connection_id else settings.active_profile
        if base_url is not None:
            values = profile.model_dump()
            values["base_url"] = base_url
            try:
                profile = ProviderProfile(**values)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        if model is not None:
            profile = profile.model_copy(update={"model": model.strip()})
        return profile, settings

    @api.post("/api/settings/ai/key/reveal")
    def reveal_ai_key(request: Request, payload: AIEndpointPayload | None = None) -> JSONResponse:
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (
            origin and urlsplit(origin).netloc != request.url.netloc
        ):
            raise HTTPException(status_code=403, detail="只能从本地设置页面查看 API Key")
        profile, settings = profile_for_endpoint(payload.base_url if payload else None, payload.connection_id if payload else None)
        key = resolve_interface_key(profile, settings)
        if not key:
            raise HTTPException(status_code=404, detail="当前服务尚未保存 API Key")
        return JSONResponse(
            {"api_key": key},
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    @api.post("/api/settings/ai/key")
    def put_ai_key(payload: AIKeyPayload) -> dict[str, object]:
        try:
            with provider_settings_lock():
                profile, settings = profile_for_endpoint(payload.base_url, payload.connection_id)
                save_api_key(interface_key_path(profile), payload.api_key)
                interface_key_path(profile).with_suffix(".disabled").unlink(missing_ok=True)
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"无法保存 API Key：{exc}") from exc
        result = ai_settings_payload()
        result.update({
            "base_url": profile.base_url,
            "has_api_key": True,
            "configured": bool(profile.base_url and profile.model and payload.api_key.strip()),
        })
        return result

    @api.delete("/api/settings/ai/key")
    def delete_ai_key(payload: AIEndpointPayload | None = None, base_url: str | None = None) -> dict[str, object]:
        requested_url = base_url or (payload.base_url if payload else None)
        try:
            with provider_settings_lock():
                profile, _settings = profile_for_endpoint(requested_url, payload.connection_id if payload else None)
                deleted = delete_api_key(interface_key_path(profile))
                disabled = interface_key_path(profile).with_suffix(".disabled")
                disabled.parent.mkdir(parents=True, exist_ok=True)
                disabled.touch()
        except (OSError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=f"无法删除 API Key：{exc}") from exc
        result = ai_settings_payload()
        result.update({"base_url": profile.base_url, "has_api_key": False})
        result["deleted"] = deleted
        return result

    def endpoint_judge(payload: AIEndpointPayload | None = None, *, list_models: bool = False):
        profile, settings = profile_for_endpoint(
            payload.base_url if payload else None, payload.connection_id if payload else None,
            payload.model if payload else None,
        )
        if payload and payload.settings:
            draft_profile = profile_from_ai_payload(payload.settings)
            profile = draft_profile.model_copy(update={"credential_id": profile.credential_id})
        key = payload.api_key.strip() if payload and payload.api_key is not None else resolve_interface_key(profile, settings)
        # Listing models needs the address and credential, before a model can be chosen.
        if list_models and not profile.model:
            profile = profile.model_copy(update={"model": "model-list"})
        try:
            judge = create_judge(profile, key, interface_provider(profile))
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return judge

    @api.post("/api/settings/ai/test")
    def test_ai_endpoint(payload: AIEndpointPayload | None = None) -> dict[str, object]:
        judge = endpoint_judge(payload)
        try:
            reply = judge.test_api_connection()
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"API 测试失败：{exc}") from exc
        finally:
            judge.close()
        return {"ok": True, "message": reply}

    @api.post("/api/settings/ai/models")
    def list_ai_models(payload: AIEndpointPayload | None = None) -> dict[str, object]:
        judge = endpoint_judge(payload, list_models=True)
        try:
            models = judge.list_remote_models()
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"获取远程模型失败：{exc}") from exc
        finally:
            judge.close()
        return {"models": models}

    @api.get("/api/library")
    def list_library(
        background: BackgroundTasks,
        folder_id: int | None = Query(default=None),
        sort: Literal["manual", "name", "created_at", "duration"] = Query(default="manual"),
        order: Literal["asc", "desc"] = Query(default="asc"),
    ) -> dict[str, object]:
        """Return one logical directory containing mixed folders and videos."""
        store = provider.get()
        if folder_id is not None:
            folder = folder_or_404(folder_id)
            folders = store.list_folders(folder_id)
        else:
            folder = None
            folders = store.list_folders(None)
        videos = store.list_folder_videos(folder_id)
        ancestors = []
        current = folder
        while current is not None:
            ancestors.append(folder_payload(current))
            current = store.get_folder(int(current["parent_id"])) if current["parent_id"] is not None else None
        folder_items = [{"type": "folder", "folder": folder_payload(row)} for row in folders]
        video_items = [{"type": "video", "video": video} for video in video_payloads(videos)]
        items: list[dict[str, object]] = folder_items + video_items
        if sort == "manual":
            items.sort(
                key=lambda item: int(
                    (item["folder"] if item["type"] == "folder" else item["video"])["library_order"]  # type: ignore[index]
                )
            )
        else:
            reverse = order == "desc"
            def sort_key(item: dict[str, object]) -> object:
                value = item["folder"] if item["type"] == "folder" else item["video"]
                assert isinstance(value, dict)
                if sort == "name":
                    return str(value.get("name") or "").casefold()
                if sort == "created_at":
                    return str(value.get("created_at") or "")
                if sort == "duration":
                    return int(value.get("duration_ms") or 0)
                return int(value.get("library_order") or 0)
            items.sort(key=sort_key, reverse=reverse)
        result = {
            "folder": folder_payload(folder) if folder is not None else None,
            "parent_id": folder_id,
            "ancestors": list(reversed(ancestors)),
            "sort": sort,
            "order": order,
            "items": items,
        }
        return result

    @api.get("/api/library/search")
    def search_library_subtitles(
        q: str = Query(min_length=1, max_length=MAX_QUERY_LENGTH),
        limit: int = Query(default=20, ge=1, le=MAX_PAGE_SIZE),
        offset: int = Query(default=0, ge=0, le=MAX_SQLITE_INTEGER),
        video_id: int | None = Query(default=None, ge=1, le=MAX_SQLITE_INTEGER),
        preferred_video_id: int | None = Query(default=None, ge=1, le=MAX_SQLITE_INTEGER),
        folder_id: int | None = Query(default=None, ge=1, le=MAX_SQLITE_INTEGER),
    ) -> dict[str, object]:
        try:
            query = validate_query(q)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # Use the same database snapshot and identity for this search.
        with jobs._lock:
            store = provider.get()
            library_id = provider.library_id()
        return {
            **store.search_subtitles(query, limit=limit, offset=offset, video_id=video_id,
                                    preferred_video_id=preferred_video_id, folder_id=folder_id),
            "library_id": library_id,
        }

    @api.get("/api/folders")
    def list_folders(parent_id: int | None = Query(default=None)) -> list[dict[str, object]]:
        return [folder_payload(folder) for folder in provider.get().list_folders(parent_id)]

    @api.post("/api/folders", status_code=201)
    def create_folder(payload: FolderCreatePayload) -> dict[str, object]:
        try:
            folder_id = provider.get().create_folder(payload.name, payload.parent_id, record_undo=True)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return folder_payload(folder_or_404(folder_id))

    @api.get("/api/folders/{folder_id}")
    def get_folder(folder_id: int) -> dict[str, object]:
        return folder_payload(folder_or_404(folder_id))

    @api.get("/api/folders/{folder_id}/videos")
    def list_folder_videos(folder_id: int) -> list[dict[str, object]]:
        folder_or_404(folder_id)
        return video_payloads(provider.get().list_folder_videos(folder_id))

    @api.patch("/api/folders/{folder_id}")
    @api.put("/api/folders/{folder_id}")
    def rename_folder(folder_id: int, payload: FolderRenamePayload) -> dict[str, object]:
        folder_or_404(folder_id)
        try:
            provider.get().update_folder(folder_id, payload.name, record_undo=True)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return folder_payload(folder_or_404(folder_id))

    @api.post("/api/folders/{folder_id}/parent")
    def move_folder(folder_id: int, payload: FolderParentPayload) -> dict[str, object]:
        folder_or_404(folder_id)
        if payload.parent_id is not None:
            folder_or_404(payload.parent_id)
        try:
            with jobs._lock:
                provider.get().set_folder_parent(folder_id, payload.parent_id, record_undo=True,
                                                 previous_order=payload.previous_items())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return folder_payload(folder_or_404(folder_id))

    @api.delete("/api/folders/{folder_id}")
    def delete_folder(folder_id: int) -> dict[str, object]:
        # The idle check and the move-to-trash must be one critical section with
        # jobs.submit, or a task could start on a video that is being deleted.
        with jobs._lock:
            ensure_file_changes_allowed()
            try:
                result = provider.get().trash_folder(
                    folder_id,
                    asr_storage.video_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()) / ".recycle_bin",
                    asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
                )
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"id": folder_id, "deleted": True, **result, "message": "已移入 Windows 回收站，本次使用期间可按 Ctrl+Z 撤销"}

    @api.delete("/api/videos/{video_id}")
    def delete_video(video_id: int) -> dict[str, object]:
        with jobs._lock:
            ensure_file_changes_allowed()
            try:
                result = provider.get().trash_video(
                    video_id,
                    asr_storage.video_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()) / ".recycle_bin",
                    asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
                )
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"id": video_id, "deleted": True, **result, "message": "已移入 Windows 回收站，本次使用期间可按 Ctrl+Z 撤销"}

    @api.post("/api/library/trash")
    def trash_selected_videos(payload: BatchTrashPayload) -> dict[str, object]:
        with jobs._lock:
            ensure_file_changes_allowed()
            try:
                result = provider.get().trash_videos(
                    payload.video_ids,
                    asr_storage.video_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()) / ".recycle_bin",
                    asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
                )
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"deleted": True, **result}

    @api.post("/api/recycle-bin/undo")
    def undo_recycle_bin() -> dict[str, object]:
        with jobs._lock:
            ensure_file_changes_allowed()
            try:
                return provider.get().undo_latest_recycle(
                    asr_storage.video_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()) / ".recycle_bin",
                    asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
                )
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.get("/api/recycle-bin/latest")
    def latest_recycle_bin() -> dict[str, object] | None:
        return provider.get().latest_recycle()

    @api.get("/api/library/undo/latest")
    def latest_library_undo() -> dict[str, object] | None:
        return provider.get().latest_library_undo()

    @api.post("/api/library/undo")
    def undo_library_edit(payload: LibraryReplayPayload | None = None) -> dict[str, object]:
        with jobs._lock:
            store = provider.get()
            try:
                return store.undo_latest_library_edit(
                    asr_storage.video_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()) / ".recycle_bin",
                    asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
                    before_file_changes=ensure_file_changes_allowed,
                    library_root=asr_storage.video_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
                    expected_operation_id=payload.operation_id if payload else None,
                )
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.get("/api/library/redo/latest")
    def latest_library_redo() -> dict[str, object] | None:
        return provider.get().latest_library_redo()

    @api.post("/api/library/redo")
    def redo_library_edit(payload: LibraryReplayPayload | None = None) -> dict[str, object]:
        with jobs._lock:
            store = provider.get()
            try:
                return store.undo_latest_library_edit(
                    asr_storage.video_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()) / ".recycle_bin",
                    asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()), redo=True,
                    before_file_changes=ensure_file_changes_allowed,
                    library_root=asr_storage.video_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
                    expected_operation_id=payload.operation_id if payload else None,
                )
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.post("/api/library/reorder")
    def reorder_library(payload: LibraryReorderPayload, background: BackgroundTasks) -> dict[str, object]:
        folder_id = payload.parent_id
        if folder_id is not None:
            folder_or_404(folder_id)
        ordered: list[tuple[str, int]] = []
        try:
            for item in payload.ordered_items:
                kind = str(item.get("type") or item.get("kind") or "")
                item_id = int(item.get("id") or item.get("folder_id") or item.get("video_id"))
                ordered.append((kind, item_id))
            with jobs._lock:
                provider.get().reorder_library(folder_id, ordered, record_undo=True,
                                              previous_order=payload.previous_items())
        except (TypeError, ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return list_library(background, folder_id=folder_id, sort="manual", order="asc")

    @api.get("/api/videos")
    def list_videos() -> list[dict[str, object]]:
        return video_payloads(provider.get().list_videos())

    @api.post("/api/videos/register")
    def register_video(payload: VideoRegisterPayload) -> dict[str, object]:
        if payload.operation_id:
            return controlled_register(payload)
        with jobs._lock:
            ensure_file_changes_allowed()
            try:
                video_id, _path, existed, warning = import_video(payload.path or "", payload.filename)
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            try:
                return video_import_receipt(video_id, existed, warning, payload.display_name)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    def import_operation(identity: str) -> ImportOperation:
        try:
            return imports.get(identity, provider.database_path())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="找不到该导入操作，请核对视频库中的结果") from exc

    def targeted_import_operation(identity: str, secondary_for: int | None) -> ImportOperation:
        operation = import_operation(identity)
        if operation.secondary_for != secondary_for:
            raise HTTPException(status_code=409, detail="导入操作与目标视频不匹配")
        return operation

    @api.post("/api/videos/imports")
    def create_video_import(
        filename: str | None = Query(default=None, max_length=200),
        secondary_for: int | None = Query(default=None, gt=0, le=MAX_SQLITE_INTEGER),
    ) -> dict[str, object]:
        with jobs._lock:
            ensure_file_changes_allowed()
            if secondary_for is not None:
                _video_or_404(provider.get(), secondary_for)
            _audio, library = video_import_directories()
            library.mkdir(parents=True, exist_ok=True)
            try:
                return imports.create(
                    provider.database_path(), library, filename, secondary_for=secondary_for,
                ).snapshot()
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.get("/api/videos/imports")
    def list_video_imports(
        secondary_for: int | None = Query(default=None, gt=0, le=MAX_SQLITE_INTEGER),
    ) -> list[dict]:
        # Do not take jobs._lock: recovery must work while an import owns it.
        return imports.pending(provider.database_path(), secondary_for=secondary_for)

    @api.get("/api/videos/imports/{operation_id}")
    def get_video_import(operation_id: str) -> dict[str, object]:
        return import_operation(operation_id).snapshot()

    @api.post("/api/videos/imports/{operation_id}/cancel")
    def cancel_video_import(operation_id: str) -> dict[str, object]:
        # Cancellation must remain available while the importer holds jobs._lock.
        return import_operation(operation_id).cancel()

    @api.post("/api/videos/imports/{operation_id}/cleanup")
    def retry_video_import_cleanup(operation_id: str) -> dict[str, object]:
        operation = import_operation(operation_id)
        with jobs._lock:
            return operation.retry_cleanup()

    @api.post("/api/videos/imports/{operation_id}/acknowledge")
    def acknowledge_video_import(operation_id: str) -> dict[str, object]:
        try:
            return import_operation(operation_id).acknowledge()
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def video_import_receipt(video_id, existed, warning, display_name=None, secondary_for=None):
        store = provider.get()
        secondary = store.get_secondary_view(secondary_for) if secondary_for is not None else None
        if secondary_for is not None and (secondary is None or secondary["video_id"] != video_id):
            return None
        if display_name is not None:
            with store.manual_library_import():
                store.update_video_display_name(video_id, display_name)
        video = video_payload(_video_or_404(store, video_id))
        video["storage_warning"] = warning
        return {"video": video, "video_id": video_id, "existed": existed,
                **({"secondary_view": _row_to_dict(secondary)} if secondary is not None else {})}

    def describe_import_error(error):
        return str(error.detail) if isinstance(error, HTTPException) else str(error)

    def import_operation_response(state):
        if state["status"] == "succeeded":
            return state["result"]
        if state["status"] == "cleanup_failed":
            detail = "导入临时文件清理未完成，请重试清理"
        else:
            detail = state["error"] or "导入已取消"
        raise HTTPException(status_code=409 if state["status"] != "failed" else 400, detail=detail)

    def controlled_register(payload, *, secondary_for=None):
        operation = targeted_import_operation(payload.operation_id, secondary_for)
        try:
            state = import_executor.import_path(
                operation, payload.path, payload.filename,
                display_name=payload.display_name if secondary_for is None else None,
            )
        except ImportStartConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return import_operation_response(state)

    def prepare_controlled_upload(operation, filename):
        suffix = Path(filename).suffix.lower()
        if suffix not in SUPPORTED_VIDEO_SUFFIXES:
            raise ValueError("不支持该视频文件格式")
        video_filename(filename, Path(f"upload{suffix}"))
        directory = Path(mkdtemp(prefix="classroom-upload-", dir=operation.library)).resolve()
        operation.own(directory, directory=True)
        return directory / filename

    async def controlled_upload(request, filename, identity, secondary_for):
        operation = targeted_import_operation(identity, secondary_for)

        async def receive_source(operation, source):
            await stage_upload(
                source, request.stream(), max_bytes=MAX_VIDEO_BYTES, run_io=run_upload_io,
                checkpoint=operation.checkpoint,
            )

        try:
            state = await import_executor.import_upload(
                operation, filename, prepare_source=prepare_controlled_upload,
                receive_source=receive_source, run_io=run_upload_io,
            )
        except ImportStartConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return import_operation_response(state)

    @api.post("/api/videos/upload", dependencies=[Depends(_check_video_upload_channel)])
    async def upload_video(
        request: Request, filename: str = Query(min_length=1, max_length=200),
        secondary_for: int | None = Query(default=None, gt=0, le=MAX_SQLITE_INTEGER),
        operation_id: str | None = Query(default=None, pattern=r"^[a-f0-9]{32}$"),
    ) -> dict[str, object]:
        if isinstance(operation_id, str):
            return await controlled_upload(request, filename, operation_id, secondary_for)
        suffix = Path(filename).suffix.lower()
        if suffix not in SUPPORTED_VIDEO_SUFFIXES:
            raise HTTPException(status_code=400, detail="不支持该视频文件格式")
        try:
            video_filename(filename, Path(f"upload{suffix}"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        def validate_upload():
            with jobs._lock:
                ensure_file_changes_allowed()
                if secondary_for is not None:
                    _video_or_404(provider.get(), secondary_for)
                try:
                    _audio, library = video_import_directories()
                    library.mkdir(parents=True, exist_ok=True)
                    return library
                except (OSError, ValueError) as exc:
                    raise HTTPException(status_code=400, detail="无法准备视频库上传目录，请检查存储设置和磁盘空间") from exc

        # Imports hold the task lock while copying; waiting here must not stall HTTP.
        upload_library = await run_in_threadpool(validate_upload)

        def upload_directory():
            try:
                return TemporaryDirectory(prefix="classroom-upload-", dir=upload_library)
            except OSError as exc:
                raise HTTPException(status_code=400, detail="无法创建视频临时文件，请检查视频库所在磁盘空间") from exc

        # Stream browser files to disk; never buffer a classroom recording in memory.
        async with upload_io_context(upload_directory, run_upload_io) as temporary:
            # Windows TEMP may use an 8.3 alias; canonicalize this server-owned directory.
            source = (await run_in_threadpool(Path(temporary).resolve)) / filename
            try:
                await stage_upload(source, request.stream(), max_bytes=MAX_VIDEO_BYTES, run_io=run_upload_io)

                def finish_import() -> dict[str, object]:
                    with jobs._lock:
                        ensure_file_changes_allowed()
                        if secondary_for is not None:
                            return import_secondary_video(secondary_for, source, filename, browser_upload=True)
                        video_id, _path, existed, warning = import_video(
                            source, filename, browser_upload=True,
                        )
                        return video_import_receipt(video_id, existed, warning)

                return await run_upload_io(finish_import)
            except UploadTooLarge as exc:
                raise HTTPException(status_code=413, detail=str(exc)) from exc
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    def ensure_file_changes_allowed(operation=None) -> None:
        if imports.has_conflicts(operation):
            raise HTTPException(status_code=409, detail="请先完成导入或取消清理，再操作文件")
        if storage_migrating.is_set() or jobs.is_running() or provider.get().list_paused_jobs():
            raise HTTPException(status_code=409, detail="请先完成或停止任务，再移动视频或修改文件名")

    def register_secondary_video(video_id: int, path: str | Path, filename: str | None,
                                 *, browser_upload: bool = False, operation=None):
        store = provider.get()
        primary = _video_or_404(store, video_id)

        def validate_content(digest: str) -> None:
            if primary["content_hash"] == digest:
                raise ValueError("副视角不能使用主视频本身，请选择另一个视频")

        def bind_secondary(secondary_id: int) -> None:
            store.set_secondary_view(video_id, secondary_id, record_undo=True)
            if operation is not None:
                operation.mark_secondary_bound()

        return import_video(
            path, filename, browser_upload=browser_upload, secondary_only=True,
            validate_content=validate_content, on_registered=bind_secondary, operation=operation,
        )

    def import_secondary_video(video_id: int, path: str | Path, filename: str | None,
                               *, browser_upload: bool = False) -> dict[str, object]:
        imported, _path, existed, warning = register_secondary_video(video_id, path, filename, browser_upload=browser_upload)
        return video_import_receipt(imported, existed, warning, secondary_for=video_id)

    @api.post("/api/videos/{video_id}/secondary-view/import")
    def import_secondary_view(video_id: int, payload: VideoRegisterPayload) -> dict[str, object]:
        if payload.operation_id:
            return controlled_register(payload, secondary_for=video_id)
        with jobs._lock:
            ensure_file_changes_allowed()
            try:
                return import_secondary_video(video_id, payload.path or "", payload.filename)
            except (OSError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    def secondary_view_response(store: VideoStore, video_id: int) -> dict[str, object] | None:
        view = store.get_secondary_view(video_id)
        if not view:
            return None
        result = _row_to_dict(view)
        latest = latest_alignment(store, video_id, view["video_id"])
        if latest:
            result["alignment_job_id"] = latest["id"]
        return result

    @api.get("/api/videos/{video_id}/secondary-view")
    def get_secondary_view(video_id: int) -> dict[str, object] | None:
        store = provider.get()
        _video_or_404(store, video_id)
        return secondary_view_response(store, video_id)

    @api.put("/api/videos/{video_id}/secondary-view")
    def put_secondary_view(video_id: int, payload: SecondaryViewPayload) -> dict[str, object]:
        with jobs._lock:
            if storage_migrating.is_set():
                raise HTTPException(status_code=409, detail="存储迁移期间暂不能修改副视角")
            store = provider.get()
            _video_or_404(store, video_id)
            secondary = _video_or_404(store, payload.secondary_video_id)
            if not Path(secondary["video_path"]).is_file():
                raise HTTPException(status_code=404, detail="副视角视频源文件不存在")
            try:
                store.set_secondary_view(video_id, payload.secondary_video_id, payload.offset_ms, record_undo=True)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return secondary_view_response(store, video_id)

    @api.patch("/api/videos/{video_id}/secondary-view")
    def patch_secondary_view(video_id: int, payload: SecondaryViewSettingsPayload) -> dict[str, object]:
        with jobs._lock:
            store = provider.get()
            _video_or_404(store, video_id)
            try:
                store.set_secondary_view_offset(
                    video_id, payload.offset_ms, payload.use_primary_audio,
                    expected_video_id=payload.expected_video_id, expected_offset_ms=payload.expected_offset_ms,
                    expected_use_primary_audio=payload.expected_use_primary_audio,
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except RuntimeError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return secondary_view_response(store, video_id)

    @api.delete("/api/videos/{video_id}/secondary-view")
    def delete_secondary_view(video_id: int) -> dict[str, object]:
        with jobs._lock:
            store = provider.get()
            _video_or_404(store, video_id)
            try:
                return store.trash_secondary_view(
                    video_id,
                    asr_storage.video_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()) / ".recycle_bin",
                    asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
                    before_recycle=ensure_file_changes_allowed,
                )
            except OSError as exc:
                if getattr(exc, "winerror", None) in {32, 33}:
                    raise HTTPException(status_code=409, detail="副视角文件仍在播放或被占用。请关闭其他正在播放它的窗口，再点删除。") from exc
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    def video_import_directories() -> tuple[Path, Path]:
        root = provider.data_root()
        audio = asr_storage.audio_directory(DIRECTORY_PROJECT_ROOT, root)
        library = asr_storage.video_directory(DIRECTORY_PROJECT_ROOT, root)
        assets = asr_storage.storage_root(DIRECTORY_PROJECT_ROOT)
        asr_storage.validate_video_directory(
            library, audio, asr_storage.log_directory(DIRECTORY_PROJECT_ROOT),
            assets / "models" / "asr", assets / ".runtime", DIRECTORY_PROJECT_ROOT / ".runtime",
        )
        return audio, library

    def import_video(path: str | Path, filename: str | None = None, *, on_registered=None,
                     rename: bool = False, browser_upload: bool = False, secondary_only: bool = False,
                     validate_content=None, _verified_source=None, operation=None):
        root = provider.data_root()
        audio, library = video_import_directories()
        store = provider.get()
        with store.manual_library_import():
            return register_managed_video(
                store, path, audio, library, filename, on_registered=on_registered,
                delete_source_after_import=(
                    rename or asr_storage.delete_source_after_import(DIRECTORY_PROJECT_ROOT, root)
                ),
                source_folder="" if browser_upload else None,
                secondary_only=secondary_only,
                validate_content=validate_content,
                _verified_source=_verified_source,
                _consume_upload=browser_upload,
                rename=rename,
                **({"operation": operation} if operation else {}),
            )

    def register_import_source(path, filename, *, browser_upload, operation):
        if operation.secondary_for is not None:
            return register_secondary_video(
                operation.secondary_for, path, filename, browser_upload=browser_upload, operation=operation,
            )
        return import_video(path, filename, browser_upload=browser_upload, operation=operation)

    import_executor = VideoImportExecutor(
        jobs._lock, ensure_file_changes_allowed, register_import_source, video_import_receipt, describe_import_error,
    )

    @api.patch("/api/videos/{video_id}/filename")
    def rename_video_file(video_id: int, payload: VideoFilenamePayload) -> dict[str, object]:
        with jobs._lock:
            video = _video_or_404(provider.get(), video_id)
            locked, global_reason = video_file_change_locks()
            reason = global_reason or locked.get(video_id)
            if reason:
                raise HTTPException(status_code=409, detail=reason)
            try:
                path = Path(video["video_path"])
                if not path.is_file():
                    raise ValueError("视频源文件不存在，请先重新选择文件")
                _audio, library = video_import_directories()
                renamed = rename_managed_video(provider.get(), video_id, payload.filename, library, record_undo=True)
                warning = None
                if renamed is None:
                    if provider.get().file_hash(path) != video["content_hash"]:
                        raise ValueError("视频内容已变化，请先重新导入，未修改文件名")
                    _id, _path, _existed, warning = import_video(path, payload.filename, rename=True)
            except sqlite3.Error as exc:
                raise HTTPException(status_code=409, detail="保存文件名失败，原视频已保留，请稍后重试") from exc
            except (OSError, ValueError) as exc:
                if getattr(exc, "winerror", None) in {32, 33}:
                    raise HTTPException(status_code=409, detail="视频文件正在使用，请停止播放或关闭占用它的程序后重试") from exc
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            result = video_payload(_video_or_404(provider.get(), video_id))
            result["storage_warning"] = warning
            return result

    @api.post("/api/videos/{video_id}/folder")
    @api.patch("/api/videos/{video_id}/folder")
    def move_video_to_folder(video_id: int, payload: VideoFolderPayload) -> dict[str, object]:
        _video_or_404(provider.get(), video_id)
        if payload.folder_id is not None:
            folder_or_404(payload.folder_id)
        try:
            with jobs._lock:
                provider.get().set_video_folder(video_id, payload.folder_id, record_undo=True,
                                               previous_order=payload.previous_items())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return video_payload(_video_or_404(provider.get(), video_id))

    @api.get("/api/settings/recall-selection")
    def get_recall_selection() -> dict:
        return {"library_id": provider.library_id(), **provider.get().get_recall_selection()}

    @api.put("/api/settings/recall-selection")
    def put_recall_selection(payload: RecallSelectionPayload) -> dict:
        with jobs._lock:
            if payload.library_id != provider.library_id():
                raise HTTPException(409, "视频库身份已变化，请重新读取处理方案")
            try:
                saved = provider.get().save_recall_selection(payload.analysis_modes, payload.expected_revision)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None
            return {"library_id": provider.library_id(), **saved}

    @api.get("/api/settings/recall-schemes")
    def list_recall_schemes() -> list[dict]:
        return provider.get().list_recall_schemes()

    @api.post("/api/settings/recall-schemes/prompt-preview")
    def recall_prompt_preview(payload: RecallPromptInput) -> dict:
        return preview_recall_prompt(payload)

    @api.post("/api/settings/recall-schemes", status_code=201)
    def create_recall_scheme(payload: RecallSchemeInput) -> dict:
        try:
            return provider.get().save_recall_scheme(payload.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.put("/api/settings/recall-schemes/{scheme_id}")
    def update_recall_scheme(scheme_id: ModeId, payload: RecallSchemeInput) -> dict:
        if provider.get().get_recall_scheme(scheme_id) is None:
            raise HTTPException(status_code=404, detail="自定义召回方案不存在")
        try:
            return provider.get().save_recall_scheme(payload.model_dump(), scheme_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.delete("/api/settings/recall-schemes/{scheme_id}")
    def archive_recall_scheme(scheme_id: ModeId) -> dict:
        try:
            provider.get().archive_recall_scheme(scheme_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"archived": True}

    def freeze_processing_options(options: VideoProcessPayload, *, restore=False):
        modes = options.analysis_modes or [options.analysis_mode]
        if restore:
            if any(mode.startswith("custom_") and mode not in options.analysis_schemes for mode in modes):
                raise HTTPException(status_code=409, detail="任务缺少自定义方案快照，请重新选择方案创建任务")
            return options
        try:
            return options.model_copy(update={"analysis_schemes": freeze_schemes(provider.get(), modes)})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    def create_processing_judge(profile, key, mode, options):
        extras = {"scheme_snapshot": options.analysis_schemes.get(mode)} if mode.startswith("custom_") else {}
        return create_judge(profile, key, interface_provider(profile), mode=mode, **extras)

    @api.get("/api/videos/{video_id}/processing-options")
    def get_processing_options(video_id: int) -> dict[str, object]:
        video = _video_or_404(provider.get(), video_id)
        ai = ai_settings_payload()
        active_jobs = [
            JobManager._row_payload(row, provider.get())
            for row in [*provider.get().list_active_jobs(), *provider.get().list_paused_jobs()]
            if row["video_id"] is not None and int(row["video_id"]) == video_id
        ]
        return {
            "video_id": video_id,
            "asr_model": asr_snapshot(selected_model_id()),
            "ai_service": {
                "provider": ai["provider"],
                "service_type": ai["service_type"],
                "base_url": ai["base_url"],
                "model": ai["model"],
                "configured": ai["configured"],
            },
            "analysis_modes": ["high_recall", "medium_recall", "low_recall", "question_extraction",
                               *[item["id"] for item in provider.get().list_recall_schemes() if not item["archived"]]],
            "llm_chunk_seconds": 600,
            "llm_request_concurrency": ai["request_concurrency"],
            "reasoning_effort": ai["reasoning_effort"],
            "status": video["status"],
            "active_job": active_jobs[0] if active_jobs else None,
            "active_jobs": active_jobs,
        }

    def process_operation(
        video_id: int,
        options: VideoProcessPayload,
        *,
        retain_folder: bool = False,
    ) -> Callable[
        [Callable[[float, str, str | None], None], Callable[[], bool]], object
    ]:
        settings = load_provider_settings()
        profile = settings.active_profile.model_copy(deep=True)
        key = resolve_interface_key(profile, settings)
        def operation(
            update: Callable[[float, str, str | None], None],
            should_cancel: Callable[[], bool],
        ) -> object:
            modes = options.analysis_modes or [options.analysis_mode]
            counts = 0
            outcomes = []
            for index, mode in enumerate(modes):
                if should_cancel():
                    raise ProcessingCancelled("用户已请求停止处理")
                judge = create_processing_judge(profile, key, mode, options)
                try:
                    trigger_groups = (
                        {"custom": {"用户关键词": options.keywords}}
                        if options.keywords else None
                    )
                    outcome, count = process_video_once(
                        provider.get(),
                        video_id,
                        judge,
                        progress=lambda value, message: update((index + value) / len(modes), message, None),
                        use_keyword_prefilter=options.use_keyword_prefilter,
                        trigger_groups=trigger_groups,
                        analysis_mode=mode,
                        asr_model_id=options.asr_model_id,
                        filter_formula_noise=options.filter_formula_noise,
                        filter_formula=options.filter_formula,
                        should_stop=should_cancel,
                        force_retranscribe=options.force_retranscribe and index == 0,
                        qwen_options=options.qwen_options.model_dump(),
                    )
                    counts += count
                    outcomes.append(outcome)
                finally:
                    judge.close()
            if not retain_folder:
                # A single-video workflow publishes its result at the root.
                provider.get().set_video_folder(video_id, None)
            outcome = "skipped" if all(value == "skipped" for value in outcomes) else "completed"
            return {
                "outcome": outcome,
                "candidate_count": counts,
                # A late cancellation stays completed only when every requested mode
                # ended finally complete — published this run ("completed") or an
                # identical completed result already persisted ("skipped") — and at
                # least one mode really published; pure-reuse runs stay interruptible
                # and failures never reach this return.
                "committed": (
                    all(value in {"completed", "skipped"} for value in outcomes)
                    and any(value == "completed" for value in outcomes)
                ),
            }
        return operation

    def batch_operation(state: dict, options: VideoProcessPayload, job_id: str):
        process_transcript = state.get("process_transcript", True)
        combined = process_transcript and state.get("extract_slides")
        selected = state.get("version") == 3
        will_analyze = state.get("analyze") if selected else process_transcript and state.get("batch_phase") != "slides"
        profile = key = ai_config_error = None
        if will_analyze:
            try:
                settings = load_provider_settings()
                profile = settings.active_profile.model_copy(deep=True)
                key = resolve_interface_key(profile, settings)
            except (ValueError, OSError) as exc:
                if not combined and not selected:
                    raise
                ai_config_error = redact_text(exc)
        slide_selection = SlideSelection(**state["slide_selection"]) if state.get("extract_slides") else None
        @qwen_queue()
        @firered_queue()
        def operation(update, should_cancel):
            store = provider.get()

            def extract_slides(video_id, progress, stop, *, assign_images=True):
                saved = store.list_slides(video_id, include_auxiliary=True)
                layout = slide_metadata(saved[0]) if saved else {}
                _, extract = prepare_slide_task(video_id, SlideExtractionPayload(
                    roi=layout.get("roi") or None,
                    ignore_regions=layout.get("ignore_regions") or [],
                ), store=store, selection=slide_selection, assign_images=assign_images,
                    check_cuda_on_prepare=False)
                return extract(progress, stop)

            def assign_slide_images(video_id, stop):
                from classcue.question_evidence.visuals import assign_after_extraction

                assign_after_extraction(
                    store, video_id,
                    slide_root=asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
                    should_cancel=stop,
                )

            def judge_factory(mode):
                if ai_config_error is not None:
                    raise ApiUnavailable(ai_config_error)
                try:
                    profile.require_ready(key)
                except ValueError as exc:
                    raise ApiUnavailable(str(exc)) from None
                return create_processing_judge(profile, key, mode, options)

            def run():
                return run_web_batch(
                    store, state, options,
                    save=lambda: store.update_job(job_id, request_json=json.dumps(state, ensure_ascii=False)),
                    update=update, should_cancel=should_cancel, import_video=import_video,
                    judge_factory=judge_factory,
                    slide_step=extract_slides if state.get("extract_slides") else None,
                    assign_slide_images=assign_slide_images if combined else None,
                    slide_cached=(lambda video_id: course_slides_cached(video_id, state["slide_selection"]))
                    if selected and slide_selection is not None else None,
                    analysis_cache=(lambda video_id, mode: matching_analysis_run(
                        store, video_id, mode, options.model_dump(), profile,
                    )) if selected and will_analyze else None,
                )
            if process_transcript:
                with frozen_selection(state["asr_selection"], allow_preparation=state["allow_asr_preparation"]):
                    return run()
            return run()

        return operation

    def require_web_asr_ready(model_id: str) -> None:
        try:
            require_prepared_asr_model(model_id)
        except ASRPreparationRequired as exc:
            raise HTTPException(status_code=409, detail="当前转写模型尚未准备好，请前往 ASR 设置准备模型。") from exc

    def submit_batch_state(state: dict, options: VideoProcessPayload, *, restore=False,
                           resume_from: str | None = None, mcp_request: dict | None = None,
                           asr_confirmation: str | None = None, source_job_id: str | None = None) -> str:
        process_transcript = state.get("process_transcript", True)
        selected = state.get("version") == 3
        if state.get("extract_slides") and "slide_selection" not in state:
            if "slide_backend" in state:
                # Batches saved before duration was configurable used a fixed two seconds.
                state["slide_selection"] = asdict(SlideSelection(state["slide_backend"], 2))
            else:
                state["slide_selection"] = slide_selection_snapshot()
        selection = None
        if (state.get("analyze") if selected else process_transcript):
            options = freeze_processing_options(options, restore=restore)
        if process_transcript:
            selection = state.get("asr_selection") or selection_snapshot(options.asr_model_id or selected_model_id())
            options = options.model_copy(update={"asr_model_id": selection["model_id"]})
        restricted = mcp_request is not None or state.get("asr_preparation_requires_consent", False)
        allow_preparation = restricted and (
            state.get("asr_preparation_requires_consent", False) and state.get("allow_asr_preparation", False)
        )
        if not state["entries"] and not selected:
            raise HTTPException(status_code=400, detail="所选文件夹中没有可处理的视频")
        store = provider.get()
        if selection is not None and not state.get("import_only") and any(
            batch_entry_needs_transcription(store, entry, options.force_retranscribe)
            for entry in state["entries"] if entry["status"] not in {"completed", "skipped", "failed"}
        ):
            try:
                with frozen_selection(selection, allow_preparation=allow_preparation):
                    require_selectable_model(options.asr_model_id)
                    if restricted and (not allow_preparation or asr_confirmation is not None):
                        allow_preparation = check_asr_preparation_consent(options.asr_model_id, asr_confirmation)
                    elif not restricted:
                        require_web_asr_ready(options.asr_model_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        state["options"] = options.model_dump()
        if selected and not state.get("analyze"):
            for key in ("analysis_mode", "analysis_modes", "analysis_schemes"):
                state["options"].pop(key, None)
        if selected and state.get("extract_slides"):
            state["slide_root"] = str(asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()))
        state["asr_selection"] = selection
        state["asr_preparation_requires_consent"] = restricted
        state["allow_asr_preparation"] = allow_preparation
        if mcp_request is not None:
            state["mcp_request"] = mcp_request
        job_id = uuid.uuid4().hex
        initialize_batch_retranscription(store, state, source_job_id or job_id)
        try:
            return jobs.submit(
                "batch_video_process", None, batch_operation(state, options, job_id),
                request=state, job_id=job_id, resume_from=resume_from, allow_queue=selected,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    def submit_batch(
        items: list[tuple[int, Path]],
        options: VideoProcessPayload,
    ) -> str:
        state = normalize_batch({
            "kind": "batch", "items": [[v, str(p)] for v, p in items], "options": options.model_dump(),
        }, provider.get(), restore_completed=False)
        return submit_batch_state(state, options)

    @api.post("/api/batch/preview")
    def preview_batch(payload: BatchPreviewPayload) -> dict:
        result = preview_directories([path.strip() for path in payload.folders if path.strip()])
        return {"valid": result["valid"], "folders": [
            {key: value for key, value in folder.items() if key not in {"videos", "directories"}} for folder in result["folders"]
        ]}

    @api.get("/api/batch/latest")
    def latest_batch() -> dict | None:
        row = provider.get().latest_batch_job()
        return jobs.get(str(row["id"])) if row else None

    @api.post("/api/batch/process", status_code=202)
    def process_batch(payload: BatchProcessPayload) -> dict[str, object]:
        return start_batch(payload)

    def start_batch(payload: BatchProcessPayload, *, mcp_request=None, asr_confirmation=None) -> dict[str, object]:
        with jobs._lock:
            ensure_file_changes_allowed()
            preview = preview_directories(payload.folders)
            if payload.folders and not preview["valid"]:
                raise HTTPException(status_code=400, detail="；".join(
                    f"{row['path']}：{row['error']}" for row in preview["folders"] if not row["valid"]
                ))
            registered, known = [], set()
            for folder_id in payload.folder_ids:
                folder_or_404(folder_id)
                for row in provider.get().list_folder_videos(folder_id, recursive=True):
                    video_id = int(row["id"])
                    if video_id not in known:
                        registered.append({
                            "video_id": video_id, "source_path": "", "source_root": "",
                            "status": "pending_asr", "error": "",
                        })
                        known.add(video_id)
            for video_id in payload.video_ids:
                row = _video_or_404(provider.get(), video_id)
                if row["status"] == "processing":
                    raise HTTPException(status_code=409, detail=f"{row['filename']}：该视频正在处理中")
                if not Path(row["video_path"]).is_file():
                    raise HTTPException(status_code=400, detail=f"{row['filename']}：视频文件已被移动或删除")
                if video_id not in known:
                    registered.append({
                        "video_id": video_id, "video_path": row["video_path"], "label": row["filename"],
                        "source_path": "", "source_root": "", "error": "",
                        "status": "pending_ai" if provider.get().get_segments(video_id) else "pending_asr",
                    })
                    known.add(video_id)
            state = make_batch(preview, payload.model_dump(), registered)
            state["import_only"] = payload.import_only
            if payload.extract_slides and not payload.import_only:
                state.update(extract_slides=True, process_transcript=payload.process_transcript)
                for entry in state["entries"]:
                    if entry.get("video_id") and not payload.process_transcript:
                        entry["status"] = "pending_ppt"
            job_id = submit_batch_state(state, payload, mcp_request=mcp_request, asr_confirmation=asr_confirmation)
            return {
                "job_id": job_id, "status": "queued", "job_type": "batch_video_process",
                "video_ids": [entry["video_id"] for entry in registered], "total": len(state["entries"]), "errors": [],
            }

    def start_mcp_batch(entries, options, *, mcp_request=None, asr_confirmation=None,
                        source_directories=None, retranscription_confirmation=None, slide_selection=None):
        with jobs._lock:
            if imports.has_conflicts() or storage_migrating.is_set() or updating.is_set():
                raise HTTPException(status_code=409, detail="请先完成导入、清理或目录迁移")
            store = provider.get()
            warning, snapshots = selected_batch.replacement_warning(store, entries, options)
            if warning and retranscription_confirmation != warning["confirmation"]:
                raise HTTPException(status_code=409, detail=warning["message"] + " 请重新预览并确认后再提交。")
            options_model = VideoProcessPayload.model_validate({
                key: value for key, value in options.items() if key in VideoProcessPayload.model_fields
                and (key != "analysis_modes" or value)
            })
            state = make_batch({"folders": []}, options_model.model_dump())
            operations = {op for entry in entries for op in entry["operations"]}
            known_transcriptions = {
                entry.get("video_id") or entry.get("matched_video_id") for entry in entries
                if "transcribe" in entry["operations"]
            } - {None}
            incoming_transcriptions = {
                entry["content_hash"] for entry in entries
                if entry.get("content_hash") and "transcribe" in entry["operations"]
            }
            state.update(version=3, process_transcript="transcribe" in operations,
                         extract_slides="extract_slides" in operations, analyze="analyze" in operations,
                         import_only=bool(options.get("import_only")), source_directories=source_directories or [])
            if state["extract_slides"] and slide_selection is not None:
                if slide_selection != slide_selection_snapshot():
                    raise HTTPException(status_code=409, detail="PPT 设置在预览后已改变，请重新预览")
                state["slide_selection"] = slide_selection
            # Registered matches are canonical when an imported copy has the same hash.
            for item in sorted(entries, key=lambda entry: not entry.get("video_id")):
                video_id = item.get("video_id")
                matched_id = video_id or item.get("matched_video_id")
                entry = {"video_id": video_id, "source_path": item.get("source_path", ""),
                         "source_root": item.get("source_root", ""), "status": "pending_import", "error": ""}
                if video_id:
                    video = _video_or_404(store, video_id)
                    entry.update(video_path=video["video_path"], label=video["display_name"] or video["filename"])
                else:
                    entry["label"] = Path(entry["source_path"]).name
                    if item.get("content_hash"):
                        entry["content_hash"] = item["content_hash"]
                    if matched_id is not None:
                        entry["matched_video_id"] = matched_id
                if "transcribe" in item["operations"] and matched_id in snapshots:
                    entry["retranscription_input"] = snapshots[matched_id]
                if "analyze" in item["operations"] and "transcribe" not in item["operations"]:
                    snapshot = selected_batch.transcript_input(store, matched_id) if matched_id else None
                    # A local and a registered record can share the same transcript step.
                    batch_transcribes = (matched_id in known_transcriptions
                                         or item.get("content_hash") in incoming_transcriptions)
                    if not batch_transcribes and (snapshot is None or snapshot["revision"] is None):
                        raise HTTPException(status_code=400, detail=f"{entry['label']}：AI 分析需要已有字幕或转写操作")
                    entry["analysis_input"] = snapshot
                selected_batch.set_operations(entry, item["operations"])
                state["entries"].append(entry)
            job_id = submit_batch_state(state, options_model, mcp_request=mcp_request, asr_confirmation=asr_confirmation)
            return {"job_id": job_id}

    @api.post("/api/folders/{folder_id}/process", status_code=202)
    def process_folder(folder_id: int, payload: VideoProcessPayload | None = None) -> dict[str, object]:
        """Queue all videos in a logical library folder and its descendants.

        The no-body response remains the old discovery contract for clients
        that only probe the endpoint; sending options starts the real batch.
        """
        with jobs._lock:
            folder = folder_or_404(folder_id)
            video_rows = provider.get().list_folder_videos(folder_id, recursive=True)
            if payload is None:
                return JSONResponse(
                    status_code=501,
                    content={
                        "folder_id": folder_id,
                        "video_ids": [int(row["id"]) for row in video_rows],
                        "status": "not_implemented",
                        "detail": "请提交处理选项以启动文件夹批处理",
                    },
                )
            items = [(int(row["id"]), Path(row["video_path"])) for row in video_rows]
            job_id = submit_batch(items, payload)
        return {
            "job_id": job_id,
            "status": "queued",
            "job_type": "batch_video_process",
            "folder_id": folder_id,
            "folder_name": folder["name"],
            "video_ids": [video_id for video_id, _path in items],
            "errors": [],
        }

    def start_video_process(video_id: int, options: VideoProcessPayload, *, restore=False,
                            resume_from: str | None = None, asr_selection=None) -> dict[str, object]:
        # Validate the video and submit under the same lock as delete/undo so a
        # video cannot disappear between the check and job creation.
        with jobs._lock:
            options = freeze_processing_options(options, restore=restore)
            video_store = provider.get()
            video = _video_or_404(video_store, video_id)
            locked, global_reason = video_file_change_locks(exclude_job_id=resume_from)
            if video["status"] == "processing" or video_id in locked or global_reason:
                raise HTTPException(status_code=409, detail=global_reason or "该视频已在任务队列中，请完成或停止后重试")
            if any(str(row["id"]) != resume_from for row in video_store.list_paused_jobs()):
                raise HTTPException(status_code=409, detail="请先继续或停止资源暂停的任务")
            selection = asr_selection or selection_snapshot(options.asr_model_id or selected_model_id())
            options = options.model_copy(update={"asr_model_id": selection["model_id"]})
            if options.force_retranscribe or not video_store.get_segments(video_id):
                try:
                    with frozen_selection(selection, allow_preparation=False):
                        require_selectable_model(options.asr_model_id)
                        require_web_asr_ready(options.asr_model_id)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            process = process_operation(video_id, options)

            def operation(update, should_cancel):
                with frozen_selection(selection, allow_preparation=False):
                    return process(update, should_cancel)

            try:
                job_id = jobs.submit("video_process", video_id, operation, request={
                    "kind": "single", "video_id": video_id, "options": options.model_dump(),
                    "asr_selection": selection,
                }, allow_queue=True, resume_from=resume_from)
            except RuntimeError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return {"job_id": job_id, "video_id": video_id, "status": "queued", "analysis_modes": options.analysis_modes,
                    "analysis_schemes": {key: {field: value[field] for field in ("id", "name", "base_mode", "revision")}
                                         for key, value in options.analysis_schemes.items()}}

    @api.post("/api/videos/{video_id}/process", status_code=202)
    def process_video(video_id: int, payload: VideoProcessPayload | None = None) -> dict[str, object]:
        return start_video_process(video_id, payload or VideoProcessPayload())

    @api.post("/api/videos/{video_id}/analysis", status_code=202)
    def analyze_saved_video(video_id: int, payload: RecallAnalysisPayload) -> dict[str, object]:
        """Add one recall mode using saved subtitles, preserving library and review state."""
        with jobs._lock:
            store = provider.get()
            _video_or_404(store, video_id)
            if not store.get_segments(video_id):
                raise HTTPException(status_code=409, detail="字幕尚未就绪，请先完成转写")
            options = freeze_processing_options(VideoProcessPayload(analysis_mode=payload.analysis_mode))
            locked, global_reason = video_file_change_locks()
            if global_reason:
                raise HTTPException(status_code=409, detail=global_reason)
            if store.list_paused_jobs():
                raise HTTPException(status_code=409, detail="请先继续或停止资源暂停的任务")
            active_jobs = store.list_active_jobs()
            same_video_jobs = [active for active in active_jobs if active["video_id"] == video_id]
            if (video_id in locked and not same_video_jobs) or any(
                active["job_type"] != "video_analysis" for active in same_video_jobs
            ):
                raise HTTPException(status_code=409, detail="该视频已在任务队列中，请完成或停止后重试")
            for active in same_video_jobs:
                if active["job_type"] != "video_analysis":
                    continue
                try:
                    active_options = json.loads(active["request_json"] or "{}").get("options", {})
                except (TypeError, ValueError):
                    active_options = {}
                active_modes = active_options.get("analysis_modes") or (
                    [active_options["analysis_mode"]] if active_options.get("analysis_mode") else []
                )
                if payload.analysis_mode in active_modes:
                    raise HTTPException(status_code=409, detail="该召回方案已在队列中，请等待当前任务完成")
            previous = store.get_analysis_run(video_id, payload.analysis_mode)
            requested_revision = options.analysis_schemes.get(payload.analysis_mode, {}).get("revision", 0)
            if previous and previous["status"] == "completed" and previous["scheme_revision"] == requested_revision:
                raise HTTPException(status_code=409, detail="该召回方案已完成识别，请刷新结果")
            settings = load_provider_settings()
            profile = settings.active_profile.model_copy(deep=True)
            key = resolve_interface_key(profile, settings)
            try:
                profile.require_ready(key)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            mode = payload.analysis_mode

            def operation(update, should_cancel):
                if should_cancel():
                    raise ProcessingCancelled("用户已请求停止处理")
                judge = create_processing_judge(profile, key, mode, options)
                try:
                    outcome, count = process_saved_analysis_once(
                        store, video_id, judge, mode,
                        progress=lambda value, message: update(value, message, "analyzing"),
                        filter_formula_noise=False, should_stop=should_cancel,
                    )
                    return {"outcome": outcome, "candidate_count": count,
                            "committed": outcome == "completed"}
                finally:
                    judge.close()

            try:
                job_id = jobs.submit("video_analysis", video_id, operation, request={
                    "kind": "analysis", "video_id": video_id,
                    "options": options.model_dump(),
                }, allow_queue=True)
            except RuntimeError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return {"job_id": job_id, "video_id": video_id, "status": "queued", "analysis_modes": [mode]}

    def start_video_transcription(video_id: int, options: TranscribePayload, *,
                                  resume_from: str | None = None, asr_selection=None,
                                  video_status_before_pause: str | None = None) -> dict[str, object]:
        with jobs._lock:
            video_store = provider.get()
            video = _video_or_404(video_store, video_id)
            locked, global_reason = video_file_change_locks(exclude_job_id=resume_from)
            if video["status"] == "processing" or video_id in locked or global_reason:
                raise HTTPException(status_code=409, detail="该视频正在处理中")
            selection = asr_selection or selection_snapshot(options.asr_model_id or selected_model_id())
            options = options.model_copy(update={"asr_model_id": selection["model_id"]})
            try:
                with frozen_selection(selection, allow_preparation=False):
                    require_selectable_model(options.asr_model_id)
                    if options.force_retranscribe or not video_store.has_transcript(video_id):
                        require_web_asr_ready(options.asr_model_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            request = {
                "kind": "transcribe",
                "video_id": video_id,
                "options": options.model_dump(),
                "asr_selection": selection,
                "video_status_before_pause": video_status_before_pause,
            }

            def operation(update, should_cancel):
                return run_transcription_task(video_store, request, update, should_cancel)

            try:
                job_id = jobs.submit(
                    "video_transcribe",
                    video_id,
                    operation,
                    request=request,
                    resume_from=resume_from,
                )
            except RuntimeError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return {"job_id": job_id, "video_id": video_id, "status": "queued"}

    @api.post("/api/videos/{video_id}/transcribe", status_code=202)
    def transcribe_video(video_id: int, payload: TranscribePayload | None = None) -> dict[str, object]:
        return start_video_transcription(video_id, payload or TranscribePayload())

    @api.post("/api/videos/{video_id}/retry", status_code=202)
    def retry_video(video_id: int, payload: VideoProcessPayload | None = None) -> dict[str, object]:
        video_store = provider.get()
        video = _video_or_404(video_store, video_id)
        if video["status"] not in {"failed", "interrupted", "processing", "resource_paused"}:
            raise HTTPException(status_code=409, detail="只有失败或中断的视频可以重试")
        if video["status"] == "processing":
            video_store.mark_interrupted_video_failed(video_id)
        return start_video_process(video_id, payload or VideoProcessPayload())

    def job_payload_or_404(job_id: str) -> dict[str, object]:
        payload = jobs.get(job_id)
        if payload is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        return payload

    @api.get("/api/jobs/paused")
    def paused_jobs() -> list[dict[str, object]]:
        return [JobManager._row_payload(row, provider.get()) for row in provider.get().list_paused_jobs()]

    @api.get("/api/jobs/recent")
    def recent_jobs(limit: int = Query(default=20, ge=1, le=100)) -> list[dict[str, object]]:
        return jobs.recent(limit)

    @api.post("/api/jobs/stop-all")
    def stop_all_jobs() -> dict[str, str]:
        with jobs._lock:
            if storage_migrating.is_set() or updating.is_set():
                raise HTTPException(status_code=409, detail="正在迁移目录或准备更新，请等待完成后退出")
            try:
                jobs.stop_all()
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"status": "stopping"}

    @api.post("/api/jobs/{job_id}/retry", status_code=202)
    def retry_batch(job_id: str, payload: RetryBatchPayload | None = None) -> dict:
        return retry_batch_task(job_id, retranscription_confirmation=payload.retranscription_confirmation if payload else None)

    def retry_batch_task(job_id: str, *, mcp_request=None, asr_confirmation=None, retranscription_confirmation=None) -> dict:
        with jobs._lock:
            ensure_file_changes_allowed()
            store = provider.get()
            row = store.get_job(job_id)
            if row is None:
                raise HTTPException(status_code=404, detail="任务不存在")
            if row["job_type"] != "batch_video_process":
                raise HTTPException(status_code=400, detail="此入口仅支持批处理任务")
            state = normalize_batch(json.loads(row["request_json"] or "{}"), store)
            options = VideoProcessPayload.model_validate(state.get("options", {}))
            try:
                prepare_batch_retry(
                    store, state, status=row["status"], force_retranscribe=options.force_retranscribe,
                    source_job_id=job_id, confirmation=retranscription_confirmation,
                )
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            new_id = submit_batch_state(state, options, restore=True, mcp_request=mcp_request,
                                        asr_confirmation=asr_confirmation, source_job_id=job_id)
            return JobManager._row_payload(store.get_job(new_id), store)

    @api.post("/api/jobs/{job_id}/resume", status_code=202)
    def resume_job(job_id: str, payload: ResumePayload | None = None) -> dict[str, object]:
        return resume_job_task(job_id, payload)

    def resume_job_task(job_id: str, payload: ResumePayload | None = None, *, mcp_request=None,
                        asr_confirmation=None) -> dict[str, object]:
        # The paused check, queue rebuild, submission and the old row's final
        # status are one critical section with cancel/delete/undo, or a paused
        # batch could be cancelled and deleted, then resumed from a stale
        # snapshot of an already-deleted video.
        with jobs._lock:
            row = provider.get().get_job(job_id)
            if row is None:
                raise HTTPException(status_code=404, detail="任务不存在")
            if row["status"] != "resource_paused":
                raise HTTPException(status_code=409, detail="任务不是资源暂停状态")
            request_data = json.loads(row["request_json"] or "{}")
            stored_options = request_data.get("options", {})
            skip = bool(payload and payload.skip_current)
            if request_data.get("kind") == "batch":
                state = normalize_batch(request_data, provider.get())
                try:
                    has_work = prepare_batch_resume(
                        provider.get(), state, skip_current=skip, source_job_id=job_id,
                        confirmation=payload.retranscription_confirmation if payload else None,
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=409, detail=str(exc)) from exc
                if has_work:
                    options = VideoProcessPayload.model_validate(stored_options)
                    new_id = submit_batch_state(state, options,
                                                restore=True, resume_from=job_id, mcp_request=mcp_request,
                                                asr_confirmation=asr_confirmation, source_job_id=job_id)
                    result = {"job_id": new_id, "status": "queued"}
                else:
                    jobs.cancel(job_id)
                    return job_payload_or_404(job_id)
            elif request_data.get("kind") == "single" and not skip:
                options = VideoProcessPayload.model_validate(stored_options)
                result = start_video_process(int(request_data["video_id"]), options, restore=True,
                                             resume_from=job_id, asr_selection=request_data.get("asr_selection"))
            elif request_data.get("kind") == "transcribe" and not skip:
                result = start_video_transcription(
                    int(request_data["video_id"]), TranscribePayload.model_validate(stored_options),
                    resume_from=job_id, asr_selection=request_data.get("asr_selection"),
                    video_status_before_pause=request_data.get("video_status_before_pause"),
                )
            else:
                raise HTTPException(status_code=400, detail="该任务没有可恢复的队列")
            store = provider.get()
            release_paused_video(store, row["job_type"], row["video_id"], request_data)
            store.update_job(job_id, status="interrupted", stage="resumed", message="已创建续跑任务")
            return result

    @api.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, object]:
        return job_payload_or_404(job_id)

    @api.post("/api/jobs/{job_id}/download/pause")
    def pause_asr_download(job_id: str) -> dict[str, object]:
        try:
            return jobs.pause_preparation(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="任务不存在") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict[str, object]:
        try:
            return jobs.cancel(job_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="任务不存在") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.get("/api/jobs/{job_id}/transcript")
    def live_job_transcript(job_id: str):
        job = job_payload_or_404(job_id)
        return jobs.live_transcripts.snapshot(job_id, job.get("video_id"))

    @api.get("/api/jobs/{job_id}/analysis-preview")
    def live_job_analysis(job_id: str):
        job = job_payload_or_404(job_id)
        return jobs.live_analysis.snapshot(job_id, job.get("video_id"))

    @api.get("/api/jobs/{job_id}/events")
    def stream_job_events(job_id: str):
        job_payload_or_404(job_id)

        def events():
            previous: str | None = None
            deadline = time.monotonic() + 24 * 60 * 60
            while time.monotonic() < deadline:
                current = jobs.get(job_id)
                if current is None:
                    break
                encoded = json.dumps(current, ensure_ascii=False)
                if encoded != previous:
                    previous = encoded
                    yield f"event: job\ndata: {encoded}\n\n"
                if current["status"] in {"completed", "failed", "interrupted", "resource_paused", "awaiting_api"}:
                    break
                time.sleep(0.5)

        return StreamingResponse(events(), media_type="text/event-stream")

    def share_block_reason(video_id: int) -> str | None:
        if updating.is_set():
            return "正在准备更新，请等待软件重启"
        locked, global_reason = video_file_change_locks()
        if global_reason:
            return "目录迁移或批次队列占用中，请完成或停止任务后再分享资料"
        if video_id in locked:
            return "该视频被处理任务或暂停队列占用，请完成或停止任务后再分享资料"
        return None

    def device_transfer_manager():
        # Lazy initialization keeps ordinary startup and isolated tests free of COM.
        if getattr(api.state, "device_transfers", None) is None:
            from classcue.device_exchange.transfers import TransferManager
            with jobs._lock:
                if getattr(api.state, "device_transfers", None) is None:
                    directory, previous_databases = asr_storage.device_transfer_location(
                        DIRECTORY_PROJECT_ROOT, provider.database_path(),
                    )
                    api.state.device_transfers = TransferManager(
                        provider.get, directory, previous_databases=previous_databases,
                        block_reason=share_block_reason, operation_lock=jobs._lock,
                    )
                    api.state.device_transfers.start()
        return api.state.device_transfers

    from api.device_transfers import device_transfer_router
    api.include_router(device_transfer_router(device_transfer_manager, provider.library_id))

    async def read_share_package(request: Request) -> study_share.StudyPackage:
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > study_share.MAX_SHARE_BYTES:
                raise study_share.ShareError("分享包超过 32 MB", 413)
            content.extend(chunk)
        return await run_in_threadpool(study_share.decode_package, bytes(content))

    def single_share_snapshot(video_id: int, expected_library: str | None = None):
        from classcue.device_exchange.single_share import desktop_snapshot
        from classcue.question_evidence.captures import QuestionCaptures

        with jobs._lock:
            library_id = provider.library_id()
            if expected_library is not None and expected_library != library_id:
                raise study_share.ShareError("当前视频库已切换，请重新预检分享范围", 409)
            if reason := share_block_reason(video_id):
                raise study_share.ShareError(reason, 409)
            current_store = provider.get()
            with study_share.export_source(current_store, video_id) as (connection, source):
                return desktop_snapshot(connection, source, library_id,
                    slide_root=lambda: asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
                    capture_resolver=lambda: QuestionCaptures(current_store).path)

    def share_download_response(content: bytes):
        return Response(content, media_type="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename=\"study.studyshare\"; filename*=UTF-8''"
            + quote("课堂学习资料.studyshare"),
            "Cache-Control": "no-store",
        })

    @api.get("/api/videos/{video_id}/study-share/preview")
    def preview_study_share_export(video_id: int, library_id: str | None = Query(default=None, max_length=100)):
        plan = single_share_snapshot(video_id, library_id)
        return JSONResponse(plan.preview(), headers={"Cache-Control": "no-store"})

    @api.get("/api/videos/{video_id}/study-share")
    def export_study_share(video_id: int):
        return share_download_response(single_share_snapshot(video_id).download())

    @api.post("/api/videos/{video_id}/study-share")
    def download_previewed_study_share(video_id: int, payload: SingleShareDownload):
        try:
            plan = single_share_snapshot(video_id, payload.library_id)
            content = plan.download(payload.snapshot_id, allow_omitting_questions=payload.allow_omitting_questions)
        except study_share.ShareError as exc:
            if "预检" in str(exc):
                raise
            raise study_share.ShareError(f"{exc}。请解决后重新预检", exc.status) from exc
        return share_download_response(content)

    @api.post("/api/study-shares/preview")
    async def preview_study_share(request: Request):
        package = await read_share_package(request)

        def preview():
            with jobs._lock:
                store = provider.get()
                video = study_share.target_video(store, package)
                result = study_share.preview_package(store, package, share_block_reason(int(video["id"])))
                return {**result, "library_id": provider.library_id()}

        return await run_in_threadpool(preview)

    @api.post("/api/study-shares/import")
    async def import_study_share(
        request: Request,
        package_hash: str = Query(pattern=r"^[0-9a-f]{64}$"),
        video_id: int = Query(gt=0),
        library_id: str = Query(min_length=1, max_length=100),
    ):
        package = await read_share_package(request)

        def commit():
            with jobs._lock:
                if library_id != provider.library_id():
                    raise study_share.ShareError("当前视频库已切换，请重新预览分享包", 409)
                if reason := share_block_reason(video_id):
                    raise study_share.ShareError(reason, 409)
                store = provider.get()
                imported_id = study_share.import_package(
                    store, package, expected_hash=package_hash, expected_video_id=video_id,
                )
                return {"video": video_payload(_video_or_404(store, imported_id))}

        return await run_in_threadpool(commit)

    @api.get("/api/videos/{video_id}")
    def get_video(video_id: int) -> dict[str, object]:
        video = _video_or_404(provider.get(), video_id)
        return video_payload(video)

    def slide_payload(slide: dict) -> dict[str, object]:
        return {
            **slide,
            "image_url": f"/api/videos/{slide['video_id']}/slides/{slide['id']}/image",
        }

    def subtitle_payload(segment) -> dict[str, object]:
        return {
            "id": int(segment.id),
            "start_ms": int(segment.start_ms),
            "end_ms": int(segment.end_ms),
            "text": segment.text,
        }

    @api.get("/api/slides/acceleration")
    def get_slide_acceleration(refresh: bool = False):
        from classcue.slides.runtime import acceleration_status
        return acceleration_status(refresh=refresh)

    def slide_resource_key():
        from classcue.slides.runtime import runtime_directory
        return f"slides|{runtime_directory()}|"

    @api.get("/api/slides/resources")
    def get_slide_resources(refresh: bool = False):
        from classcue.slides.runtime import (
            acceleration_status, cached_wheel, download_resources, resource_size,
            runtime_directory, runtime_trim_available,
        )
        from classcue.storage.torch_packages import STORE, cached_storage_stats, runtime_targets
        prefix = slide_resource_key()
        if refresh:
            status_cache.clear_sizes(prefix)
        active = provider.get().list_active_jobs()
        owned_job = next((row for row in active
                          if row["job_type"] in {"slide_prepare", "slide_cache_cleanup"}), None)
        environment = runtime_directory()
        storage = cached_storage_stats(environment.parent,
            [path for path, _ in runtime_targets(environment, "")], refresh=refresh) if (
            environment.parent / STORE
        ).is_dir() else {}
        return {
            **acceleration_status(refresh=refresh),
            **storage,
            "runtime_trim_available": runtime_trim_available(),
            "runtime_size_bytes": status_cache.size(prefix + "runtime-size",
                                                   lambda: resource_size(runtime_directory())),
            "download_cache_size_bytes": status_cache.size(prefix + "download-size",
                                                          lambda: sum(resource_size(path) for path, _ in download_resources())),
            "shared_download_cache_bytes": resource_size(cached_wheel()),
            "busy": jobs.is_running(),
            "active_job_id": owned_job["id"] if owned_job else None,
            "active_job_kind": owned_job["job_type"] if owned_job else None,
        }

    @api.get("/api/slides/selection")
    def get_slide_selection():
        from classcue.slides.runtime import load_selection
        return asdict(load_selection(DIRECTORY_PROJECT_ROOT))

    @api.put("/api/slides/selection")
    def put_slide_selection(payload: SlideSelectionPayload):
        from classcue.slides.runtime import save_selection
        with jobs._lock:
            if payload.backend == "cuda" and any(
                row["job_type"] == "slide_cache_cleanup"
                for row in provider.get().list_active_jobs()
            ):
                raise HTTPException(status_code=409, detail="PPT 资源正在清理，请等待完成后再选择 GPU。")
            try:
                selection = save_selection(DIRECTORY_PROJECT_ROOT, **payload.model_dump(exclude_unset=True))
            except (ValueError, RuntimeError, OSError) as error:
                raise HTTPException(status_code=400, detail=str(error)) from error
        return asdict(selection)

    @api.post("/api/slides/acceleration/prepare", status_code=202)
    def prepare_slide_acceleration():
        from classcue.slides.runtime import install_runtime, require_gpu_hardware
        try:
            require_gpu_hardware()
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        def operation(update, _stop):
            try:
                message = install_runtime(update)
                return {"message": message or "PPT GPU 环境已准备"}
            finally:
                status_cache.clear_sizes(slide_resource_key())
        try:
            job_id = jobs.submit("slide_prepare", None,
                                 operation,
                                 request={"kind": "slide_prepare"})
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return {"job_id": job_id, "status": "queued", "job_type": "slide_prepare"}

    @api.post("/api/slides/cache/cleanup", status_code=202)
    def cleanup_slide_resources(payload: SlideCleanupPayload):
        from classcue.slides.runtime import clear_resources, selected_backend

        def operation(_update, _stop):
            try:
                released = clear_resources(payload.scope, DIRECTORY_PROJECT_ROOT)
                return {"released_bytes": released, "message": "PPT 资源清理完成"}
            finally:
                status_cache.clear_sizes(slide_resource_key())
        try:
            with jobs._lock:
                if payload.scope != "downloads" and selected_backend(DIRECTORY_PROJECT_ROOT) == "cuda":
                    raise HTTPException(status_code=400, detail="请先将 PPT 默认设备切换到 CPU 或自动，再清理 GPU 环境。")
                job_id = jobs.submit("slide_cache_cleanup", None, operation,
                                     request={"kind": "slide_cache_cleanup", "scope": payload.scope})
        except RuntimeError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return {"job_id": job_id, "job_type": "slide_cache_cleanup"}

    @api.post("/api/videos/{video_id}/slides/extract", status_code=202)
    def extract_video_slides(
        video_id: int,
        payload: SlideExtractionPayload | None = None,
    ) -> dict[str, object]:
        with jobs._lock:
            store = provider.get()
            video = _video_or_404(store, video_id)
            if video["status"] == "processing":
                raise HTTPException(status_code=409, detail="该视频正在处理中")
            options, operation = prepare_slide_task(video_id, payload, store=store)
            try:
                job_id = jobs.submit(
                    "slide_extract",
                    video_id,
                    operation,
                    request={
                        "kind": "slide_extract",
                        "video_id": video_id,
                        "options": options,
                    },
                )
            except RuntimeError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return {"job_id": job_id, "video_id": video_id, "status": "queued", "job_type": "slide_extract"}

    def prepare_slide_task(video_id, options=None, *, store=None, selection=None,
                           assign_images=True, check_cuda_on_prepare=True):
        options = options or SlideExtractionPayload()
        try:
            selection, operation = prepare_extraction(
                store if store is not None else provider.get(),
                video_id, DIRECTORY_PROJECT_ROOT, provider.data_root(),
                roi=options.roi.to_roi() if options.roi is not None else None,
                ignore_regions=tuple(region.to_roi() for region in options.ignore_regions),
                force=options.force, backend=options.backend, selection=selection,
                invalidate_size_cache=lambda: status_cache.clear_sizes(slide_resource_key()),
                assign_images=assign_images, check_cuda_on_prepare=check_cuda_on_prepare,
            )
        except SlideCudaError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        return {**options.model_dump(), **asdict(selection)}, operation

    def slide_selection_snapshot():
        from classcue.slides.runtime import load_selection
        return asdict(load_selection(DIRECTORY_PROJECT_ROOT))

    def course_slides_cached(video_id, selection=None):
        from classcue.slides.extraction import has_cached_slides

        return has_cached_slides(
            provider.get(), video_id, asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
            SlideSelection(**(selection or slide_selection_snapshot())),
        )

    def matching_analysis_run(store, video_id, mode, options, profile):
        from classcue.recall_analysis.exam_point_judge import ExamPointJudge

        previous = store.get_analysis_run(video_id, mode)
        if not previous or previous["status"] != "completed":
            return None
        if mode == "strict_exam_intent":
            video = store.get_video(video_id)
            return previous if video is not None and video["status"] == "review_ready" else None
        if profile is None:
            return None
        try:
            judge = ExamPointJudge(profile, "", mode=mode,
                                   scheme_snapshot=options["analysis_schemes"].get(mode))
            if judge.has_cached_result(
                store, video_id, previous,
                use_keyword_prefilter=options["use_keyword_prefilter"],
                trigger_groups={"custom": {"用户关键词": options["keywords"]}},
                filter_formula_noise=options["filter_formula_noise"], filter_formula=options["filter_formula"],
            ):
                return previous
        except (OSError, ValueError):
            pass
        return None

    def course_analysis_cached(video_id, options):
        try:
            profile = load_provider_settings().active_profile
        except (OSError, ValueError):
            profile = None
        store = provider.get()
        modes = options["analysis_modes"]
        return bool(modes) and all(matching_analysis_run(store, video_id, mode, options, profile) for mode in modes)

    def run_course_slide_step(video_id, update, should_cancel, selection):
        _, operation = prepare_slide_task(video_id, selection=SlideSelection(**selection))
        return operation(update, should_cancel)

    @api.get("/api/videos/{video_id}/slides")
    def get_video_slides(
        video_id: int,
        start_ms: int | None = Query(default=None, ge=0),
        end_ms: int | None = Query(default=None, gt=0),
        include_auxiliary: bool = Query(default=False),
        context_ms: int = Query(default=0, ge=0, le=600_000),
    ) -> list[dict[str, object]]:
        store = provider.get()
        _video_or_404(store, video_id)
        try:
            slides = list_saved_slides(
                store, video_id, start_ms=start_ms, end_ms=end_ms,
                include_auxiliary=include_auxiliary, context_ms=context_ms,
            )
        except InvalidSlideRange as error:
            raise HTTPException(status_code=400, detail=str(error)) from None
        return [slide_payload(slide) for slide in slides]

    @api.get("/api/videos/{video_id}/slides/export")
    def export_video_slides(
        video_id: int,
        mode: Literal["preferred_pages", "timeline_states"] = Query(default="preferred_pages"),
        library_id: str | None = Query(default=None),
    ):
        if library_id is not None and library_id != provider.library_id():
            raise HTTPException(status_code=409, detail="当前视频库已变化，请重新打开 PPT 查看器。")
        store = provider.get()
        video = _video_or_404(store, video_id)
        rows = store.list_slides(video_id, include_auxiliary=True)
        if mode == "preferred_pages":
            rows = [row for row in rows if row["is_llm_preferred"]]
        if not rows:
            raise HTTPException(status_code=409, detail="当前模式没有可导出的 PPT 图片")
        label = "PPT 页面精选" if mode == "preferred_pages" else "PPT 时间轴状态"
        title = str(video["display_name"] or video["filename"])
        # Large exports spill to a temporary file instead of retaining every PDF byte in RAM.
        output = SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b", dir=temp_root(DIRECTORY_PROJECT_ROOT))
        try:
            write_slide_pdf(
                rows, asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
                output, title=f"{title} - {label}",
            )
            length = output.tell()
            output.seek(0)
        except (OSError, ValueError) as exc:
            output.close()
            raise HTTPException(status_code=409, detail="PPT 图片缺失或无法读取，请重新提取后再导出") from exc
        except BaseException:
            output.close()
            raise
        filename = "".join("_" if ord(char) < 32 or char in '<>:"/\\|?*' else char for char in title)[:140]
        return _PdfResponse(
            output, media_type="application/pdf",
            headers={
                "Content-Disposition": 'attachment; filename="slides.pdf"; filename*=UTF-8\'\''
                + quote(f"{filename} - {label}.pdf"),
                "Content-Length": str(length),
                "Cache-Control": "no-store",
            },
        )

    @api.get("/api/videos/{video_id}/visual-evidence")
    def get_visual_evidence(
        video_id: int,
        start_ms: int = Query(..., ge=0),
        end_ms: int = Query(..., gt=0),
        context_ms: int = Query(default=20_000, ge=0, le=600_000),
    ) -> dict[str, object]:
        store = provider.get()
        _video_or_404(store, video_id)
        if end_ms <= start_ms:
            raise HTTPException(status_code=400, detail="end_ms 必须大于 start_ms")
        query_start = max(0, start_ms - context_ms)
        query_end = end_ms + context_ms
        segments = [
            subtitle_payload(segment)
            for segment in store.get_segments(video_id)
            if segment.end_ms > query_start and segment.start_ms < query_end
        ]
        slides = [
            slide_payload(slide_metadata(row))
            for row in store.list_slides(
                video_id,
                start_ms=query_start,
                end_ms=query_end,
                include_auxiliary=True,
            )
        ]
        matched_page_groups = {
            (int(slide["page_start_ms"]), int(slide["page_end_ms"]))
            for slide in slides
        }
        preferred_slides = [
            slide_payload(slide_metadata(row))
            for row in store.list_slides(video_id, include_auxiliary=True)
            if bool(row["is_llm_preferred"] if row["is_llm_preferred"] is not None else 1)
            and (int(row["page_start_ms"]), int(row["page_end_ms"])) in matched_page_groups
        ]
        images: dict[str, dict] = {}
        for slide in preferred_slides:
            image = images.setdefault(slide["image_hash"], {
                "image_hash": slide["image_hash"], "image_url": slide["image_url"],
                "slide_ids": [], "time_instances": [],
            })
            image["slide_ids"].append(slide["id"])
            image["time_instances"].append({
                key: slide[key] for key in (
                    "id", "start_ms", "end_ms", "representative_ms", "visible_from_ms",
                    "visible_until_ms", "page_start_ms", "page_end_ms", "retention_class",
                )
            })
        return {
            "video_id": int(video_id),
            "requested_range": {"start_ms": int(start_ms), "end_ms": int(end_ms)},
            "context_range": {"start_ms": int(query_start), "end_ms": int(query_end)},
            "subtitles": segments,
            "slides": slides,
            "images": list(images.values()),
        }

    @api.get("/api/videos/{video_id}/slides/{slide_id}/image")
    def get_slide_image(video_id: int, slide_id: int):
        store = provider.get()
        _video_or_404(store, video_id)
        try:
            image, _ = locate_slide_image(
                store, asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()), video_id, slide_id,
            )
        except SlideImageNotFound as error:
            raise HTTPException(status_code=404, detail=str(error)) from None
        return FileResponse(image, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})

    @api.get("/api/videos/{video_id}/subtitles")
    def get_subtitles(video_id: int) -> list[dict[str, object]]:
        video_store = provider.get()
        _video_or_404(video_store, video_id)
        return [
            {
                "id": int(segment.id),
                "start_ms": int(segment.start_ms),
                "end_ms": int(segment.end_ms),
                "text": segment.text,
            }
            for segment in video_store.get_segments(video_id)
        ]

    @api.get("/api/videos/{video_id}/markers")
    def get_markers(
        video_id: int,
        mode: str | None = Query(default=None, min_length=1),
        review_status: MarkerStatusFilter | None = Query(default=None, alias="status"),
    ) -> list[dict[str, object]]:
        video_store = provider.get()
        _video_or_404(video_store, video_id)
        rows = _marker_rows(video_store, video_id, mode, review_status)
        emphasis = video_store.question_emphasis_states(video_id) if any(
            row["analysis_mode"] == "question_extraction" for row in rows
        ) else {}
        return [
            {**_row_to_dict(row), **({"question_emphasized": emphasis.get(int(row["id"]), False)}
                                   if row["analysis_mode"] == "question_extraction" else {})}
            for row in rows
        ]

    @api.post("/api/videos/{video_id}/manual-questions", status_code=201)
    def create_manual_question(video_id: int, payload: ManualQuestionPayload) -> dict[str, object]:
        video_store = provider.get()
        try:
            row = video_store.create_manual_question(video_id, payload.time_ms)
            return {**_row_to_dict(row),
                    "question_emphasized": video_store.question_emphasis_states(video_id)[int(row["id"])]}
        except KeyError:
            raise HTTPException(status_code=404, detail="视频不存在")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api.get("/api/videos/{video_id}/analysis-runs")
    def get_analysis_runs(video_id: int) -> list[dict[str, object]]:
        video_store = provider.get()
        _video_or_404(video_store, video_id)
        with video_store.connect() as connection:
            rows = connection.execute(
                """
                SELECT r.analysis_mode, r.status, r.candidate_count, r.updated_at,
                    r.analysis_signature, r.experiment_id, r.scheme_revision,
                    s.name AS scheme_name, s.revision AS latest_scheme_revision, s.archived
                FROM video_analysis_runs r LEFT JOIN recall_schemes s ON s.id = r.analysis_mode
                WHERE r.video_id = ?
                ORDER BY r.analysis_mode
                """,
                (video_id,),
            ).fetchall()
        return [_row_to_dict(row) for row in rows]

    @api.get("/api/videos/{video_id}/experiments")
    def get_experiments(video_id: int) -> list[dict[str, object]]:
        video_store = provider.get()
        _video_or_404(video_store, video_id)
        return [_row_to_dict(row) for row in video_store.list_experiments(video_id)]

    def experiment_snapshot(video_id: int, payload: ExperimentPayload) -> dict:
        video_store = provider.get()
        _video_or_404(video_store, video_id)
        try:
            config = LabConfig.model_validate(payload.model_dump(
                exclude={"name", "approved_snapshot_hash"},
            ))
            return prepare_snapshot(
                video_store, video_id, config, load_provider_settings().active_profile,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @api.post("/api/videos/{video_id}/experiments/preview")
    def preview_experiment(video_id: int, payload: ExperimentPayload) -> dict:
        """Render actual extraction requests without constructing an API client."""
        return experiment_snapshot(video_id, payload)

    @api.post("/api/videos/{video_id}/experiments", status_code=202)
    def start_experiment(video_id: int, payload: ExperimentPayload) -> dict[str, object]:
        # Snapshot, registration and submit share the delete/undo lock so the
        # experiment row never references a video deleted mid-request.
        with jobs._lock:
            video_store = provider.get()
            snapshot = experiment_snapshot(video_id, payload)
            try:
                require_approval(snapshot, payload.approved_snapshot_hash)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            profile = ProviderProfile.model_validate(snapshot["profile"])
            settings = load_provider_settings()
            key = resolve_interface_key(profile, settings)
            try:
                profile.require_ready(key)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if jobs.is_running():
                raise HTTPException(status_code=409, detail="已有任务正在运行，请等待当前任务完成。")
            experiment_id = register_run(
                video_store, payload.name, snapshot, payload.approved_snapshot_hash,
            )

            def operation(
                update: Callable[[float, str, str | None], None],
                should_cancel: Callable[[], bool],
            ) -> object:
                return execute_run(
                    video_store, experiment_id, snapshot, key, payload.approved_snapshot_hash,
                    progress=lambda value, message: update(value, message, "experiment"),
                    should_cancel=should_cancel,
                )

            try:
                job_id = jobs.submit(
                    "video_experiment",
                    video_id,
                    operation,
                    request={
                        "kind": "experiment",
                        "experiment_id": experiment_id,
                        "video_id": video_id,
                        "options": payload.model_dump(),
                    },
                )
            except Exception as exc:
                video_store.update_experiment(
                    experiment_id,
                    status="failed",
                    error_message=str(exc),
                )
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return {"experiment_id": experiment_id, "video_id": video_id, "job_id": job_id, "status": "queued"}

    @api.get("/api/experiments/{experiment_id}")
    def get_experiment(experiment_id: str) -> dict[str, object]:
        video_store = provider.get()
        row = video_store.get_experiment(experiment_id)
        if row is None:
            raise HTTPException(status_code=404, detail="实验不存在")
        payload = _row_to_dict(row)
        payload["report"] = video_store.get_experiment_results(experiment_id)
        payload["markers"] = payload["report"]["results"] if payload["report"] is not None else [
            _row_to_dict(marker)
            for marker in video_store.list_markers(int(row["video_id"]), str(row["analysis_mode"]))
        ]
        return payload

    @api.get("/api/experiments/{experiment_id}/markers")
    def get_experiment_markers(experiment_id: str) -> list[dict[str, object]]:
        video_store = provider.get()
        row = video_store.get_experiment(experiment_id)
        if row is None:
            raise HTTPException(status_code=404, detail="实验不存在")
        report = video_store.get_experiment_results(experiment_id)
        if report is not None:
            return report["results"]
        return [
            _row_to_dict(marker)
            for marker in video_store.list_markers(int(row["video_id"]), str(row["analysis_mode"]))
        ]

    @api.get("/api/experiments/{experiment_id}/calls")
    def get_experiment_calls(experiment_id: str) -> list[dict]:
        video_store = provider.get()
        if video_store.get_experiment(experiment_id) is None:
            raise HTTPException(status_code=404, detail="实验不存在")
        return video_store.list_experiment_calls(experiment_id)

    @api.get("/api/experiments/{experiment_id}/snapshot")
    def get_experiment_snapshot(experiment_id: str) -> dict:
        video_store = provider.get()
        row = video_store.get_experiment(experiment_id)
        if row is None:
            raise HTTPException(status_code=404, detail="实验不存在")
        snapshot = json.loads(row["options_json"])
        if "transcript_hash" not in snapshot:
            raise HTTPException(status_code=409, detail="旧实验没有完整输入快照")
        snapshot["transcript"] = video_store.get_transcript_snapshot(snapshot["transcript_hash"])
        return snapshot

    @api.get("/api/experiments/{experiment_id}/steps")
    def get_experiment_steps(experiment_id: str) -> list[dict]:
        video_store = provider.get()
        if video_store.get_experiment(experiment_id) is None:
            raise HTTPException(status_code=404, detail="实验不存在")
        return video_store.list_experiment_steps(experiment_id)

    @api.get("/api/videos/{video_id}/thumbnail")
    def get_video_thumbnail(video_id: int, background: BackgroundTasks):
        video = _video_or_404(provider.get(), video_id)
        path = Path(str(video["video_path"])).expanduser()
        try:
            cache = asr_storage.audio_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()) / "thumbnails"
            thumbnail = video_thumbnail(path, cache)
        except (OSError, ThumbnailUnavailable):
            raise HTTPException(status_code=404, detail="视频截图暂不可用")
        return FileResponse(thumbnail, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"}, background=background)

    @api.get("/api/videos/{video_id}/preview-frame")
    def get_video_preview_frame(
        video_id: int,
        time_ms: int = Query(ge=0, le=MAX_SQLITE_INTEGER),
        library_id: str = Query(min_length=1, max_length=128),
    ):
        if library_id != provider.library_id():
            raise HTTPException(status_code=409, detail="视频库连接已变化，请重新搜索")
        video = _video_or_404(provider.get(), video_id)
        path = Path(str(video["video_path"])).expanduser()
        target = min(time_ms, max(0, int(video["duration_ms"] or 0) - 1))
        try:
            cache = asr_storage.audio_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()) / "search-previews"
            frame = video_preview_frame(path, cache, target)
        except (OSError, ThumbnailUnavailable):
            raise HTTPException(status_code=404, detail="该时间点的视频画面暂不可用")
        return FileResponse(frame, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})

    @api.get("/api/videos/{video_id}/stream")
    def stream_video(video_id: int, request: Request):
        video_store = provider.get()
        video = _video_or_404(video_store, video_id)
        path = Path(str(video["video_path"])).expanduser()
        if not path.is_file():
            raise HTTPException(status_code=404, detail="视频源文件不存在")

        size = path.stat().st_size
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        common_headers = {"Accept-Ranges": "bytes"}
        range_header = request.headers.get("range")
        if not range_header:
            return FileResponse(path, media_type=media_type, headers=common_headers)

        byte_range = _parse_range(range_header, size)
        if byte_range is None:
            return JSONResponse(
                status_code=416,
                content={"detail": "请求的字节范围无效"},
                headers={**common_headers, "Content-Range": f"bytes */{size}"},
            )

        start, end = byte_range
        headers = {
            **common_headers,
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Content-Length": str(end - start + 1),
        }
        return StreamingResponse(
            _iter_file(path, start, end),
            status_code=206,
            media_type=media_type,
            headers=headers,
        )

    @api.patch("/api/markers/{marker_id}")
    def patch_marker(marker_id: int, payload: MarkerPatch) -> dict[str, object]:
        video_store = provider.get()
        _marker_or_404(video_store, marker_id)
        video_store.set_marker_review_status(marker_id, payload.resolved_status)
        return _row_to_dict(_marker_or_404(video_store, marker_id))

    @api.patch("/api/markers/{marker_id}/jump-time")
    def patch_marker_jump_time(marker_id: int, payload: MarkerJumpTimePatch) -> dict[str, object]:
        try:
            return _row_to_dict(provider.get().set_marker_jump_time(marker_id, payload.user_start_ms))
        except KeyError:
            raise HTTPException(status_code=404, detail="重点不存在")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api.patch("/api/markers/{marker_id}/importance")
    def patch_marker_importance(marker_id: int, payload: MarkerImportancePatch) -> dict[str, object]:
        try:
            return _row_to_dict(provider.get().set_marker_importance(marker_id, payload.importance))
        except KeyError:
            raise HTTPException(status_code=404, detail="重点不存在")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api.patch("/api/markers/{marker_id}/title")
    def patch_manual_question_title(marker_id: int, payload: ManualQuestionTitlePatch) -> dict[str, object]:
        try:
            return _row_to_dict(provider.get().rename_manual_question(marker_id, payload.title))
        except KeyError:
            raise HTTPException(status_code=404, detail="题目不存在")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api.patch("/api/markers/{marker_id}/question-emphasis")
    def patch_question_emphasis(marker_id: int, payload: QuestionEmphasisPatch) -> dict[str, object]:
        video_store = provider.get()
        try:
            row = video_store.set_question_emphasis(marker_id, payload.emphasized)
            return {**_row_to_dict(row),
                    "question_emphasized": video_store.question_emphasis_states(int(row["video_id"]))[marker_id]}
        except KeyError:
            raise HTTPException(status_code=404, detail="题目不存在")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    from api.course_tools import router as course_tools_router
    def mcp_batch_options(payload):
        from classcue.course_mcp.tools import BatchOptions
        values = {key: value for key, value in payload.items() if key in BatchOptions.model_fields}
        will_analyze = payload.get("analyze", False)
        will_transcribe = payload.get("transcribe", bool(values.get("asr_model_id") or values.get("force_retranscribe")))
        if will_analyze and "analysis_modes" not in values:
            modes = provider.get().get_recall_selection()["analysis_modes"]
            if not modes:
                raise ValueError("APP 当前未选择分析方案，请先选择或显式提供 analysis_modes")
            values["analysis_modes"] = modes
        options = VideoProcessPayload.model_validate(values).model_copy(
            update={"asr_model_id": (values.get("asr_model_id") or selected_model_id()) if will_transcribe else None},
        )
        if will_transcribe:
            get_model(options.asr_model_id)
        if will_analyze:
            options = freeze_processing_options(options)
        result = options.model_dump()
        if not will_analyze:
            result.update(analysis_modes=[], analysis_schemes={})
        if payload.get("import_only"):
            result["import_only"] = True
        return result

    def course_processing_status():
        model_id = selected_model_id()
        saved = status_cache.peek(asr_status_key(model_id))
        settings = load_provider_settings()
        return {
            "service_status": "running",
            "asr_observation": {
                "inspection_status": "cached" if saved else "unknown",
                "checked_at": saved["checked_at"] if saved else None,
                "data": {key: value for key, value in (saved["data"] if saved else {}).items()
                         if key in observation_fields and key not in {"gpu_name", "cache_size_display"}},
            },
            "ai_connection": {"model": settings.active_profile.model,
                              "profile_configured": bool(settings.active_profile.model and settings.active_profile.base_url),
                              "request_concurrency": settings.active_profile.request_concurrency,
                              "credential_checked": False},
        }

    def course_frame_reader(video_id, time_ms):
        video = _video_or_404(provider.get(), video_id)
        source = Path(str(video["video_path"])).expanduser()
        cache = asr_storage.audio_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()) / "search-previews"
        return lambda: video_preview_frame(source, cache, time_ms)

    batch_tools = {
        "slide_root": lambda: asr_storage.slide_directory(DIRECTORY_PROJECT_ROOT, provider.data_root()),
        "frame_reader": course_frame_reader,
        "processing_status": course_processing_status,
        "slides": run_course_slide_step,
        "slides_cached": course_slides_cached,
        "analysis_cached": course_analysis_cached,
        "slide_selection": slide_selection_snapshot,
        "moves_sources": lambda: asr_storage.delete_source_after_import(DIRECTORY_PROJECT_ROOT, provider.data_root()),
        "options": mcp_batch_options,
        "modes": lambda: [
            {"id": mode, "name": mode} for mode in
            ("high_recall", "medium_recall", "low_recall", "question_extraction", "strict_exam_intent")
        ] + [{"id": scheme["id"], "name": scheme["name"]}
             for scheme in provider.get().list_recall_schemes() if not scheme["archived"]],
        "start": start_mcp_batch,
        "retranscription_warning": lambda entries, options: selected_batch.replacement_warning(
            provider.get(), entries, options,
        )[0],
        "retry": lambda job_id, marker, confirmation, **extra: retry_batch_task(
            job_id, mcp_request=marker, asr_confirmation=confirmation, **extra),
        "resume": lambda job_id, marker, confirmation, **extra: resume_job_task(
            job_id, ResumePayload(**extra) if extra else None, mcp_request=marker, asr_confirmation=confirmation),
    }
    api.state.course_batch_tools = batch_tools
    api.include_router(course_tools_router(provider, jobs, ensure_file_changes_allowed, batch=batch_tools,
                                           setup=asr_setup))
    from api.retired_vectors import router as retired_vectors_router
    api.include_router(retired_vectors_router(
        DIRECTORY_PROJECT_ROOT, provider, jobs, ensure_file_changes_allowed, updating, recovery_needs_restart,
    ))
    from api.study_bundles import router as study_bundle_router
    api.include_router(study_bundle_router(provider, jobs._lock, share_block_reason))
    from api.desktop_links import router as desktop_links_router
    api.include_router(desktop_links_router(DIRECTORY_PROJECT_ROOT, provider, jobs))
    from classcue.desktop.frontend_host import mount_frontend
    mount_frontend(api, Path(__file__).resolve().parents[1])
    return api


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.getenv("CLASSROOM_API_HOST", "127.0.0.1"),
        port=int(os.getenv("CLASSROOM_API_PORT", "8765")),
    )
