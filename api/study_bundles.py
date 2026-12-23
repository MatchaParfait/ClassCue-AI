"""Desktop-only file exchange. A preview is read-only; each confirmed row is one transaction."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from secrets import token_urlsafe
from threading import RLock, Timer
from time import monotonic
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from api.study_bundle_scans import ScanLane
from classcue.desktop import bundle_format as fmt, bundle_inventory as inventory, study_bundle as bundle
from classcue.device_exchange.share import ShareError


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    library_id: str = Field(min_length=1, max_length=100)
    folder_id: int = Field(gt=0)


ScanId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{12,80}$")]


class ScanScope(Scope):
    scan_id: ScanId | None = None


class Cancel(Scope):
    scan_id: ScanId


class Export(ScanScope):
    plan_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    allow_partial: bool = False


class Handle(Scope):
    token: str = Field(min_length=1, max_length=100)
    bundle_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class Page(Handle):
    kind: Literal["unpaired", "invalid_registration"]
    offset: int = Field(ge=0, le=2**31 - 1)


class Import(Handle):
    entry_id: str = Field(pattern=r"^v[1-9][0-9]{0,4}$")
    package_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    video_id: int = Field(gt=0)


@dataclass
class Snapshot:
    scope: Scope
    digest: str
    claims: dict[str, bundle.Claim]
    known_hashes: frozenset[str]
    size: int
    deadline: float
    timer: Timer


class Previews:
    """Bounded in-memory handles: no persistence or server-side media uploads."""
    MAX_COUNT = 3
    MAX_BYTES = 96 * 1024 * 1024
    TTL = 15 * 60

    def __init__(self):
        self.lock = RLock()
        self.entries = OrderedDict()

    def discard(self, key):
        with self.lock:
            entry = self.entries.pop(key, None)
            if entry:
                entry.timer.cancel()

    def add(self, scope, digest, claims, known_hashes):
        size = sum(len(c.item.raw) for c in claims.values())
        if size > self.MAX_BYTES:
            raise ShareError("预览空间不足，请拆分文件夹", 413)
        with self.lock:
            while self.entries and (len(self.entries) >= self.MAX_COUNT or
                                    sum(v.size for v in self.entries.values()) + size > self.MAX_BYTES):
                self.discard(next(iter(self.entries)))
            key = token_urlsafe(24)
            timer = Timer(self.TTL, self.discard, args=(key,))
            timer.daemon = True
            self.entries[key] = Snapshot(scope, digest, claims, known_hashes, size, monotonic() + self.TTL, timer)
            timer.start()
            return key

    def get(self, request):
        with self.lock:
            entry = self.entries.get(request.token)
            if entry is None or entry.deadline <= monotonic():
                self.discard(request.token)
                raise ShareError("预览已过期，请使用同一学习包重新扫描；已导入项不会重复", 409)
            if (entry.scope.library_id != request.library_id or entry.scope.folder_id != request.folder_id
                    or entry.digest != request.bundle_hash):
                raise ShareError("视频库、文件夹或学习包与预览不一致，请重新扫描", 409)
            return entry

    def claim(self, request):
        claim = self.get(request).claims.get(request.entry_id)
        if not claim or claim.item.package_hash != request.package_hash or claim.video_id != request.video_id:
            raise ShareError("条目或匹配的视频与预览不一致，请重新扫描", 409)
        return claim


def router(provider, operation_lock, blocked):
    routes = APIRouter(prefix="/api/study-bundles")
    plans = Previews()
    lane = ScanLane()

    def store_for(library_id):
        if library_id != provider.library_id():
            raise ShareError("当前视频库已切换，请重新打开文件夹学习包", 409)
        return provider.get()

    @routes.post("/cancel")
    def cancel(body: Cancel):
        store_for(body.library_id)
        return {"stopping": lane.cancel(body, body.scan_id)}

    @routes.post("/export/preview")
    async def export_preview(request: Request, body: ScanScope):
        def run(check, _data):
            plan_hash, rows = bundle.export_plan(store_for(body.library_id), body.folder_id, blocked, check=check)
            store_for(body.library_id)
            return {"library_id": body.library_id, "folder_id": body.folder_id, "plan_hash": plan_hash,
                    "entries": [r.display() for r in rows]}
        return await lane.run(request, body, body.scan_id, run)

    @routes.post("/export/download")
    async def download(request: Request, body: Export):
        def run(check, _data):
            store = store_for(body.library_id)
            actual, rows = bundle.export_plan(store, body.folder_id, blocked, include_data=True, check=check)
            store_for(body.library_id)
            if actual != body.plan_hash:
                raise ShareError("文件夹或学习结果已变化，请重新预检并确认", 409)
            if not any(row.status == "available" for row in rows):
                raise ShareError("没有可导出的学习结果", 409)
            if any(row.status == "omitted" for row in rows) and not body.allow_partial:
                raise ShareError("含不可导出项，须明确选择「仅导出可用项」", 409)
            return Response(fmt.build_file(rows, check=check), media_type="application/octet-stream",
                            headers={"Cache-Control": "no-store", "Content-Disposition": 'attachment; filename="course.studybundle"'})
        return await lane.run(request, body, body.scan_id, run)

    @routes.post("/preview")
    async def preview(request: Request, library_id: str = Query(min_length=1, max_length=100),
                      folder_id: int = Query(gt=0), scan_id: ScanId | None = None):
        scope = Scope(library_id=library_id, folder_id=folder_id)

        def run(check, data):
            store = store_for(library_id)
            digest = fmt.digest(data)
            items = fmt.read_file(data, check=check)
            claims, rows = bundle.inspect(store, folder_id, items, blocked, check=check)
            # Only validated inner packages (including validated duplicate identities) contribute.
            known = frozenset(item.video_hash for item in items if item.video_hash)
            local = inventory.pages(store, folder_id, known, {"unpaired": 0, "invalid_registration": 0})
            local["unverifiable_package_entries"] = sum(not item.video_hash for item in items)
            store_for(library_id)
            check()
            return {**scope.model_dump(), "bundle_hash": digest, "token": plans.add(scope, digest, claims, known),
                    "entries": rows, "receiver": local}
        return await lane.run(request, scope, scan_id, run, upload=True)

    @routes.post("/receiver-page")
    def receiver_page(body: Page):
        plan = plans.get(body)
        return inventory.pages(store_for(body.library_id), body.folder_id, plan.known_hashes, {body.kind: body.offset})[body.kind]

    @routes.post("/import")
    def commit(body: Import):
        claim = plans.claim(body)
        # One video at a time, never hold the shared job lock while scanning an entire course.
        with operation_lock:
            return bundle.apply_one(store_for(body.library_id), body.folder_id, claim, blocked)

    return routes
