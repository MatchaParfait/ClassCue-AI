"""Persist USB pairing and outgoing course transfer jobs.

保存 USB 配对与课程发送任务。
"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import time

from classcue.storage.sqlite_connection import ClosingConnection


class TransferStore:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "journal.sqlite"
        with self.connect() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS peers (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, public_key TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS pairs (
                    id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, body TEXT NOT NULL, updated REAL NOT NULL);
            """)

    def connect(self):
        connection = sqlite3.connect(self.path, factory=ClosingConnection, timeout=30)
        connection.row_factory = sqlite3.Row
        return connection

    def peers(self):
        with self.connect() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM peers ORDER BY name")]

    def peer(self, identity):
        return next((row for row in self.peers() if row["id"] == identity), None)

    def trust(self, identity, name, key):
        with self.connect() as connection:
            existing = connection.execute("SELECT public_key FROM peers WHERE id=?", (identity,)).fetchone()
            if existing and existing[0] != key:
                raise ValueError("配对设备公钥已改变")
            connection.execute("INSERT OR REPLACE INTO peers VALUES(?,?,?)", (identity, name, key))

    def pair(self, identity):
        with self.connect() as connection:
            row = connection.execute("SELECT body FROM pairs WHERE id=?", (identity,)).fetchone()
            return json.loads(row[0]) if row else None

    def pairs(self):
        with self.connect() as connection:
            return [json.loads(row[0]) for row in connection.execute("SELECT body FROM pairs")]

    def save_pair(self, value):
        with self.connect() as connection:
            connection.execute("INSERT OR REPLACE INTO pairs VALUES(?,?)", (value["id"], json.dumps(value)))

    def send_tasks(self):
        with self.connect() as connection:
            return [json.loads(row[0]) for row in connection.execute(
                "SELECT body FROM tasks WHERE json_extract(body, '$.direction')='send' ORDER BY updated DESC"
            )]

    def send_task(self, identity):
        with self.connect() as connection:
            row = connection.execute("SELECT body FROM tasks WHERE id=? AND json_extract(body, '$.direction')='send'", (identity,)).fetchone()
            if not row:
                raise ValueError("传输任务不存在")
            return json.loads(row[0])

    def save(self, task):
        task["updated"] = time.time()
        with self.connect() as connection:
            connection.execute("INSERT OR REPLACE INTO tasks VALUES(?,?,?)",
                               (task["id"], json.dumps(task, ensure_ascii=False), task["updated"]))
