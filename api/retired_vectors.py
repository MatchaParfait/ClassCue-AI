"""Report legacy files and allow opt-in removal of known derived indexes."""
import sqlite3
from time import monotonic
from threading import Lock
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from classcue.library_search import retired_vectors
from classcue.storage import directories

PLAN_AGE = 900


class Cleanup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: Literal["isolate", "restore", "release"]
    confirm: StrictBool


def router(project, provider, jobs, ensure_file_changes, updating, recovering):
    routes = APIRouter(prefix="/api/maintenance/retired-search")
    lock = Lock()
    pending = None

    def inspect(*, count):
        store = provider.get()
        root = directories.active_storage_root(project)
        with store.connect() as db:
            db.execute("BEGIN")
            index = retired_vectors.index_inventory(db, count=count)
        model = retired_vectors.model_inventory(root)
        other = retired_vectors.other_paths(root)
        return store, root, index, model, other

    @routes.get("")
    def status():
        _, _, index, model, other = inspect(count=False)
        return {"available": model["state"] != "absent" or index["state"] != "absent" or bool(other)}

    @routes.post("/preview")
    def preview():
        nonlocal pending
        try:
            store, root, index, model, other = inspect(count=True)
            identity = None
            if index["state"] == "owned":
                try:
                    identity = retired_vectors.database_identity(store.path)
                except (OSError, ValueError):
                    index = {"state": "skipped", "reason": "无法确认当前库的数据库文件，索引已保留。"}
            plan = uuid4().hex
            with lock:
                pending = (plan, monotonic(), provider.library_id(), store.path, root, index, identity)
            return {"plan_id": plan, "model": model, "index": {**index, "path": str(store.path)}, "skipped": other}
        except (ValueError, OSError, sqlite3.Error) as error:
            raise HTTPException(409, "未能检查旧课程检索缓存；没有修改文件，请稍后重试。") from error

    @routes.post("/clean")
    def clean(value: Cleanup):
        nonlocal pending
        if not value.confirm:
            raise HTTPException(422, "需要明确确认此清理操作。")
        if value.action != "release":
            raise HTTPException(409, "无法确认旧模型由这份 ClassCue 独占，旧模型和暂存文件只显示、不移动。")
        with lock, jobs._lock:
            if pending is None or pending[0] != value.plan_id or monotonic() - pending[1] > PLAN_AGE:
                raise HTTPException(409, "旧缓存检查结果已失效，请重新检查并确认。")
            _, _, library_id, database, root, index, identity = pending
            store = provider.get()
            if (updating.is_set() or recovering.is_set() or library_id != provider.library_id()
                    or database != store.path or directories.storage_root(project) != root):
                raise HTTPException(409, "库或存储位置正变化，请重启或切回对应库后重新检查。")
            if index["state"] != "owned" or identity is None:
                raise HTTPException(409, "当前库没有可移除的旧向量索引；旧模型与环境已保留。")
            ensure_file_changes()
            pending = None
            try:
                chunks = retired_vectors.remove_index(store, index, identity=identity)
            except (ValueError, OSError, sqlite3.Error):
                return {"released_bytes": 0, "removed_chunks": None,
                        "warning": "未能移除数据库派生索引，SQLite 没有提交变化。请重新检查后重试。"}
            return {"released_bytes": 0, "removed_chunks": chunks}

    return routes
