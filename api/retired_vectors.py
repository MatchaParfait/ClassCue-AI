"""Local-only, opt-in cleanup after the vector search upgrade."""
import sqlite3
from time import monotonic
from threading import Lock
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from filelock import Timeout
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

    def inspect(*, verify):
        store = provider.get()
        root = directories.active_storage_root(project)
        with store.connect() as db:
            db.execute("BEGIN")
            index = retired_vectors.index_inventory(db, count=verify)
        model, files = retired_vectors.model_inventory(root, verify=verify)
        other = retired_vectors.other_paths(root)
        return store, root, index, model, files, other

    @routes.get("")
    def status():
        _, _, index, model, _, other = inspect(verify=False)
        return {"available": model["state"] != "absent" or index["state"] != "absent" or bool(other)}

    @routes.post("/preview")
    def preview():
        nonlocal pending
        try:
            store, root, index, model, files, other = inspect(verify=True)
            plan = uuid4().hex
            with lock:
                pending = (plan, monotonic(), provider.library_id(), store.path, root, index, model, files,
                           retired_vectors.database_identity(store.path) if index["state"] == "owned" else None)
            return {"plan_id": plan, "model": model, "index": {**index, "path": str(store.path)}, "skipped": other}
        except (ValueError, OSError, sqlite3.Error) as error:
            raise HTTPException(409, "未能检查旧课程检索缓存；没有修改文件，请稍后重试。") from error

    @routes.post("/clean")
    def clean(value: Cleanup):
        nonlocal pending
        if not value.confirm:
            raise HTTPException(422, "需要明确确认此清理操作。")
        with lock, jobs._lock:
            if pending is None or pending[0] != value.plan_id or monotonic() - pending[1] > PLAN_AGE:
                raise HTTPException(409, "旧缓存检查结果已失效，请重新检查并确认。")
            _, _, library_id, database, root, index, model, files, db_identity = pending
            store = provider.get()
            if (updating.is_set() or recovering.is_set() or library_id != provider.library_id()
                    or database != store.path or directories.storage_root(project) != root):
                raise HTTPException(409, "库或存储位置正变化，请重启或切回对应库后重新检查。")
            ensure_file_changes()
            state = model["state"]
            if ((value.action == "isolate" and state != "owned")
                    or (value.action == "restore" and not model.get("can_restore"))
                    or (value.action == "release" and not files and index["state"] != "owned")):
                raise HTTPException(409, "没有符合条件的旧资源可执行此操作，请先检查。")
            pending = None
            try:
                released = retired_vectors.act_on_model(root, model, files, value.action)
            except Timeout as error:
                raise HTTPException(409, "旧检索模型仍在使用，请关闭旧版本后重新检查。") from error
            except (ValueError, OSError) as error:
                raise HTTPException(409, "文件位置、内容或权限已变化。清理已停止；请重新检查剩余文件。") from error
            try:
                chunks = retired_vectors.remove_index(store, index, identity=db_identity) if (
                    value.action == "release" and index["state"] == "owned"
                ) else None
            except (ValueError, OSError, sqlite3.Error):
                # File cleanup can succeed independently; never imply DB success.
                return {"released_bytes": released, "removed_chunks": None,
                        "warning": "未能移除数据库派生索引，SQLite 没有提交变化。请重新检查后重试。"}
            return {"released_bytes": released, "removed_chunks": chunks}

    return routes
