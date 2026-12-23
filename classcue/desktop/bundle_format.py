"""Data-only desktop folder format. Labels are never filesystem paths."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass

from classcue.device_exchange import share

MAX_FILE = 96 * 1024 * 1024
MAX_DECODED = 64 * 1024 * 1024
MAX_ITEMS = 256
FORMAT = {"format": "classcue-folder-study-bundle", "version": 1}
INNER = {"inner_format": "classroom-study-share", "inner_version": 1}
ID = re.compile(r"v[1-9][0-9]{0,4}")
OMITTED = {
    "question": "含题目或题目提取记录；v1 不能完整分享题目，已跳过整条视频",
    "mode": "含未完成或不支持的分析记录，不能完整导出此视频",
    "busy": "视频或视频库正被任务占用，请结束任务后重试",
    "changed": "原片无法读取、已变更或视频已移出此文件夹，请重新登记并预检",
    "not_ready": "未完成字幕和考点处理，请完成后再导出",
    "invalid": "字幕、考点或视频属性不符合单包 v1 格式",
    "size": "此视频的学习资料超过单包大小限制",
    "video_limits": "原片超出内包 v1 支持的大小或时长范围（非空，最多 1 GiB、60 分钟）",
    "total": "所有内包合计超过 64 MiB，请拆分文件夹后导出",
}


def encoded(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True,
                      allow_nan=False).encode("utf-8")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def label(value: str) -> str:
    # Folder and video names can be user-edited; do not serialize a local path as a label.
    name = re.split(r"[/\\]", str(value))[-1]
    name = re.sub(r"[\ud800-\udfff]", "_", name)
    name = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "_", name).strip(" .")[:160]
    return name or "未命名"


@dataclass(frozen=True)
class Item:
    entry_id: str
    group: tuple[str, ...]
    name: str
    status: str
    reason: str = ""
    code: str = ""
    raw: bytes = b""
    video_hash: str = ""
    package_hash: str = ""
    inner_version: int | None = 1

    def display(self):
        return {"entry_id": self.entry_id, "group": self.group, "name": self.name,
                "status": self.status, "reason": self.reason,
                "inner_version": None if self.status == "omitted" else self.inner_version}

    def wire(self):
        entry = {"id": self.entry_id, "group": self.group, "name": self.name}
        if self.status == "omitted":
            return {**entry, "omitted": self.code, "reason": self.reason}
        return {**entry, **INNER, "video_sha256": self.video_hash, "package_sha256": self.package_hash,
                "studyshare": base64.b64encode(self.raw).decode("ascii")}


def unchecked():
    """Default for synchronous local callers outside the cancellable HTTP workflow."""


def build_file(items: list[Item], *, check=unchecked) -> bytes:
    rows = []
    for item in items:
        check()
        rows.append(item.wire())
    check()
    data = encoded({**FORMAT, "entries": rows})
    if len(data) > MAX_FILE:
        raise share.ShareError("文件夹学习包超过 96 MiB，请拆分文件夹", 413)
    return data


def read_file(data: bytes, *, check=unchecked) -> list[Item]:
    check()
    if len(data) > MAX_FILE:
        raise share.ShareError("文件夹学习包超过 96 MiB", 413)
    try:
        root = json.loads(data)
    except (ValueError, RecursionError, UnicodeError) as exc:
        raise share.ShareError("文件夹学习包无法读取，请选择 .studybundle 文件") from exc
    if (not isinstance(root, dict) or set(root) != {*FORMAT, "entries"}
            or any(type(root[k]) is not type(v) or root[k] != v for k, v in FORMAT.items())):
        raise share.ShareError("文件夹学习包容器格式或版本不支持")
    rows = root["entries"]
    if not isinstance(rows, list) or not rows:
        raise share.ShareError("学习包缺少清单条目")
    if len(rows) > MAX_ITEMS:
        raise share.ShareError("学习包最多包含 256 条视频", 413)
    output, seen, byte_count = [], set(), 0
    for index, row in enumerate(rows, 1):
        check()
        fallback = Item(f"invalid-{index}", (), f"第 {index} 条", "invalid", "清单条目格式无效")
        if not isinstance(row, dict):
            output.append(fallback)
            continue
        item_id, group, name = row.get("id"), row.get("group"), row.get("name")
        if not isinstance(item_id, str) or not ID.fullmatch(item_id):
            output.append(fallback)
            continue
        if item_id in seen:
            raise share.ShareError("清单含重复条目标识，请重新导出学习包")
        seen.add(item_id)
        if not isinstance(name, str) or label(name) != name or not isinstance(group, list) or len(group) > 32 or not all(
                isinstance(part, str) and label(part) == part for part in group):
            output.append(fallback)
            continue
        meta = (item_id, tuple(group), name)
        if set(row) == {"id", "group", "name", "omitted", "reason"} and isinstance(row["omitted"], str):
            # Only use our known reasons, never echo arbitrary sender strings as local diagnostics.
            code = row["omitted"]
            if code in OMITTED and row["reason"] == OMITTED[code]:
                output.append(Item(*meta, "omitted", OMITTED[code], code))
                continue
        version = row.get("inner_version")
        if type(version) is int and (row.get("inner_format") != INNER["inner_format"] or version != 1):
            output.append(Item(*meta, "unsupported", "此条目的内包格式或版本尚不支持", inner_version=version))
            continue
        raw64 = row.get("studyshare")
        try:
            if (set(row) != {"id", "group", "name", *INNER, "video_sha256", "package_sha256", "studyshare"}
                    or type(version) is not int or version != 1 or row["inner_format"] != INNER["inner_format"]):
                raise ValueError
            if (not isinstance(raw64, str) or len(raw64) % 4
                    or len(raw64) > 4 * ((share.MAX_SHARE_BYTES + 2) // 3)):
                raise ValueError
            padding = 2 if raw64.endswith("==") else int(raw64.endswith("="))
            decoded_size = len(raw64) // 4 * 3 - padding
            if not 0 < decoded_size <= share.MAX_SHARE_BYTES:
                raise ValueError
            if byte_count + decoded_size > MAX_DECODED:
                raise OverflowError
            raw = base64.b64decode(raw64, validate=True)
            byte_count += len(raw)
            if len(raw) != decoded_size or digest(raw) != row["package_sha256"]:
                raise ValueError
            pkg = share.decode_package(raw)
            if pkg.video.sha256 != row["video_sha256"] or pkg.video.name != name:
                raise ValueError
            output.append(Item(*meta, "available", raw=raw, video_hash=pkg.video.sha256,
                               package_hash=share.package_digest(pkg)))
        except OverflowError:
            raise share.ShareError("学习包的内包合计超过 64 MiB", 413) from None
        except (ValueError, binascii.Error, RecursionError):
            output.append(Item(*meta, "invalid", "内包格式不受支持、校验不符或内容损坏"))
    # A regular database has one video per content hash. Do not import ambiguously ordered duplicates.
    hashes = Counter(item.video_hash for item in output if item.raw)
    repeats = {h for h, count in hashes.items() if count > 1}
    return [Item(i.entry_id, i.group, i.name, "duplicate", "同一视频在清单内重复，不能选择一份学习结果",
                 video_hash=i.video_hash)
            if i.video_hash in repeats else i for i in output]
