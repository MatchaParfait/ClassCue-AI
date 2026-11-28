"""Expose course identities and their video folder bindings.

提供课程身份和视频文件夹绑定接口。
"""

from __future__ import annotations

from functools import wraps

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from classcue.course_identity.service import CourseStore


class CoursePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folder_id: int | None = Field(default=None, strict=True, gt=0)
    name: str = Field(default="", max_length=240)


class CourseBindingPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    folder_id: int = Field(strict=True, gt=0)


def _boundary(method):
    @wraps(method)
    def wrapped(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except KeyError as error:
            raise HTTPException(404, error.args[0]) from None
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
    return wrapped


def router(provider):
    routes = APIRouter(prefix="/api/study-courses")

    @routes.get("")
    def list_courses():
        return CourseStore(provider.get()).courses()

    @routes.get("/folders")
    def course_folders():
        return CourseStore(provider.get()).folders()

    @routes.get("/for-folder/{folder_id}")
    def folder_course(folder_id: int):
        return CourseStore(provider.get()).for_folder(folder_id)

    @routes.post("", status_code=201)
    @_boundary
    def create_course(payload: CoursePayload):
        return CourseStore(provider.get()).create(**payload.model_dump())

    @routes.put("/{course_id}/folder")
    @_boundary
    def bind_course(course_id: str, payload: CourseBindingPayload):
        return CourseStore(provider.get()).bind(course_id, payload.folder_id, record_undo=True)

    return routes
