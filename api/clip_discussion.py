"""Expose clip sharing to the app and authorized local MCP reads.
为应用提供片段分享，为已连接的本机 MCP 提供读取入口。
"""

import os
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from api.course_tools import Call
from classcue.discussion.clip_preview import preview_clip
from classcue.course_mcp.connection import authenticated, connection_token
from classcue.discussion.clip_share import context_range, read_clip, save_clip
from classcue.discussion.shared import BridgeFailure


Positive = Annotated[int, Field(strict=True, gt=0, le=2**53 - 1)]
TimeMs = Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)]


class ClipRange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    video_id: Positive
    start_ms: TimeMs
    end_ms: Positive


class ClipShare(ClipRange):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    slide_ids: list[Positive] = Field(max_length=23)
    allow_context: bool = Field(default=True, strict=True)


class ClipRead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clip_id: str = Field(pattern=r"^clip_[a-f0-9]{32}$")
    start_ms: TimeMs | None = None
    end_ms: Positive | None = None
    cursor: str | None = Field(default=None, max_length=95)


def router(provider, lock, slide_root, *, desktop=None, token=None):
    routes = APIRouter(prefix="/api/clip-discussion", tags=["clip-discussion"])

    def use(operation):
        try:
            with lock:
                return operation()
        except BridgeFailure as error:
            status = 404 if error.code == "clip_not_found" else 409
            raise HTTPException(status, str(error), headers={"X-ClassCue-Clip-Error": error.code}) from None
        except KeyError:
            raise HTTPException(404, "视频不存在") from None

    def require_desktop():
        if not (desktop() if desktop else os.getenv("CLASSROOM_DESKTOP_MODE") == "1"):
            raise HTTPException(404, "此功能仅在桌面应用中启用")

    @routes.post("/preview")
    def preview(payload: ClipRange):
        require_desktop()

        def load():
            store = provider.get()
            value = preview_clip(store, **payload.model_dump())
            value.pop("subtitle_srt")
            duration = store.get_video(payload.video_id)["duration_ms"]
            value["context_ms"] = context_range(payload.start_ms, payload.end_ms, duration)
            return value
        return use(load)

    @routes.post("/share", status_code=201)
    def share(payload: ClipShare):
        require_desktop()
        return use(lambda: save_clip(provider.get(), provider.library_id(), **payload.model_dump()))

    @routes.post("/read")
    def read(payload: Call, authorization: str | None = Header(default=None)):
        if not authenticated(authorization, token or connection_token()):
            raise HTTPException(403, "ClassCue 本机 MCP 未获授权")
        try:
            args = ClipRead.model_validate(payload.arguments)
        except ValidationError:
            raise HTTPException(422, "片段工具参数无效，请核对片段 ID、范围或续读标记。") from None

        def load():
            if payload.library_id != provider.library_id():
                raise HTTPException(409, "视频库身份已变化，请重新连接")
            return read_clip(provider.get(), payload.library_id, slide_root(), **args.model_dump())
        return use(load)

    return routes
