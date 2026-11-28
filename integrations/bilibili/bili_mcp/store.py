"""Independent SQLite cache and persistent platform pause; no classroom database."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

VERSION = "bilibili-mcp-v2"
MAX_REQUESTS_PER_HOUR = 120


def digest(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def data_directory() -> Path:
    custom = os.environ.get("BILIBILI_MCP_HOME")
    if custom:
        return Path(custom).expanduser().resolve()
    return Path.home() / ".codex" / "local-mcp" / "bilibili"


class BilibiliStore:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "state.sqlite3"
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS controls (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS cache "
                "(key TEXT PRIMARY KEY, value TEXT NOT NULL, saved_at REAL NOT NULL)"
            )
            db.execute("DELETE FROM cache WHERE saved_at < ?", (time.time() - 21600,))

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=15)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def control(self, key: str):
        with self.connect() as db:
            row = db.execute("SELECT value FROM controls WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def set_control(self, key: str, value) -> None:
        with self.connect() as db:
            if value is None:
                db.execute("DELETE FROM controls WHERE key=?", (key,))
            else:
                db.execute("INSERT OR REPLACE INTO controls VALUES (?,?)",
                           (key, json.dumps(value, ensure_ascii=False)))

    def cache_get(self, key: str):
        with self.connect() as db:
            row = db.execute("SELECT value,saved_at FROM cache WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row and time.time() - row[1] < 21600 else None

    def cache_put(self, key: str, value) -> None:
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)",
                       (key, json.dumps(value, ensure_ascii=False), time.time()))

    def before_request(self) -> None:
        from bili_mcp.client import BilibiliError

        # Reserve the next slot transactionally, including across MCP processes.
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM controls WHERE key='request_budget'").fetchone()
            state = json.loads(row[0]) if row else {}
            now = time.time()
            started = float(state.get("started", now))
            count = int(state.get("count", 0)) if now - started < 3600 else 0
            if count >= MAX_REQUESTS_PER_HOUR:
                raise BilibiliError(
                    "budget_exceeded",
                    f"一小时内平台请求已达 {MAX_REQUESTS_PER_HOUR} 次，请稍后再试",
                )
            slot = max(now, float(state.get("next", now)))
            if slot - now > 15:
                raise BilibiliError("rate_limited", "本机 B 站请求过密，请稍后再试")
            value = {"started": started if count else now, "count": count + 1, "next": slot + 1}
            db.execute("INSERT OR REPLACE INTO controls VALUES ('request_budget',?)",
                       (json.dumps(value),))
        if slot > now:
            time.sleep(slot - now)
