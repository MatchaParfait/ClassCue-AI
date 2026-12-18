"""Authenticated, library-bound entry point for the installed local MCP bridge."""

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from classcue.course_mcp.connection import authenticated, connection_token
from classcue.course_mcp.tools import CourseTools
from classcue.diagnostics import redact_text
from classcue.slides.read import InvalidSlideRange, SlideImageNotFound


class Call(BaseModel):
    model_config = ConfigDict(extra="forbid")
    library_id: str = Field(min_length=1, max_length=100)
    arguments: dict = Field(default_factory=dict)


def router(provider, jobs, ensure_changes, *, batch=None, setup=None):
    routes = APIRouter(prefix="/api/course-tools")
    token = connection_token()

    @routes.post("/{tool}")
    def call(tool: str, payload: Call, request: Request, authorization: str | None = Header(default=None)):
        if not authenticated(authorization, token):
            raise HTTPException(403, "ClassCue 插件连接未授权，请检查安装和连接设置")
        if payload.library_id != provider.library_id():
            raise HTTPException(409, "视频库身份已变化，请重新连接")
        if tool == "search_library" and "semantic_query" in payload.arguments:
            raise HTTPException(422, "向量检索已退役；请提取关键词后使用 query、queries 或 term_groups，可配合 phonetic_mode")
        if tool in {"get_semantic_status", "start_semantic_prepare", "start_semantic_setup", "start_semantic_index"}:
            raise HTTPException(410, "向量检索已退役；请重新连接最新版 ClassCue 插件")
        try:
            service = CourseTools(provider, jobs, ensure_changes=ensure_changes,
                                  origin=str(request.base_url), batch=batch, setup=setup)
            if tool in {"read_slide", "read_video_frame", "search_library", "preview_batch", "start_batch_processing"}:
                return service.call(tool, payload.arguments, expected_library_id=payload.library_id)
            if tool == "plan_setup":
                result = service.call(tool, payload.arguments, expected_library_id=payload.library_id)
                if payload.library_id != provider.library_id():
                    raise HTTPException(409, "视频库身份已变化，请重新连接")
                return result
            with jobs._lock:
                if payload.library_id != provider.library_id():
                    raise HTTPException(409, "视频库身份已变化，请重新连接")
                return service.call(tool, payload.arguments)
        except InvalidSlideRange as error:
            raise HTTPException(400, str(error)) from None
        except SlideImageNotFound as error:
            raise HTTPException(404, str(error)) from None
        except KeyError as error:
            raise HTTPException(404, str(error).strip("'")) from None
        except ValidationError as error:
            details = []
            for item in error.errors(include_input=False, include_url=False)[:5]:
                field = ".".join(str(part) for part in item["loc"]) or "arguments"
                details.append(f"{field}: {item['msg']}")
            raise HTTPException(422, "工具参数无效；" + "；".join(details)) from None
        except (ValueError, RuntimeError) as error:
            raise HTTPException(409, redact_text(error)) from None
    return routes
