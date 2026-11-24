"""Validate question materials and decode bounded, still evidence images.

校验题目材料及图片数量，解码符合大小限制的静态题图。
"""

from __future__ import annotations

import base64
import hashlib
import io
from dataclasses import dataclass, field
from typing import Annotated, Literal

from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field, model_validator


MAX_IMAGE_BYTES = 6 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
MAX_IMAGES = 4


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class QuestionMaterial(Strict):
    text: str = Field(default="", max_length=12000)
    slide_ids: list[Annotated[int, Field(strict=True, gt=0)]] = Field(default_factory=list, max_length=MAX_IMAGES)
    capture_ids: list[Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]] = Field(default_factory=list, max_length=MAX_IMAGES)
    prompt_style: Literal["structured", "light"] = "structured"

    @model_validator(mode="after")
    def unique_slides(self):
        if len(set(self.slide_ids)) != len(self.slide_ids):
            raise ValueError("不能重复选择同一个 PPT 时间实例")
        if len(set(self.capture_ids)) != len(self.capture_ids) or len(self.slide_ids) + len(self.capture_ids) > MAX_IMAGES:
            raise ValueError("截图与 PPT 合计最多选择 4 张，不能重复选择")
        return self


@dataclass(frozen=True)
class QuestionImage:
    source: str
    mime_type: str
    sha256: str
    width: int
    height: int
    data: bytes = field(repr=False)

    @classmethod
    def from_bytes(cls, source: str, data: bytes):
        if not data or len(data) > MAX_IMAGE_BYTES:
            raise ValueError("题图为空或超过 6 MB")
        try:
            with Image.open(io.BytesIO(data)) as image:
                formats = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
                mime = formats.get(image.format)
                width, height = image.size
                if not mime or getattr(image, "n_frames", 1) != 1:
                    raise ValueError("题图仅支持静态 JPEG、PNG 或 WebP")
                if width * height > MAX_IMAGE_PIXELS:
                    raise ValueError("题图超过 1600 万像素")
                image.verify()
            # Verify decodability as well as the container header before sending it.
            with Image.open(io.BytesIO(data)) as image:
                image.load()
        except (OSError, UnidentifiedImageError, Image.DecompressionBombError):
            raise ValueError("题图损坏或无法读取") from None
        return cls(source, mime, hashlib.sha256(data).hexdigest(), width, height, data)

    def content(self):
        return [
            {"type": "text", "text": "图片来源编号：" + self.source},
            {"type": "image_url", "image_url": {
                "url": f"data:{self.mime_type};base64," + base64.b64encode(self.data).decode("ascii"),
                "detail": "high",
            }},
        ]
