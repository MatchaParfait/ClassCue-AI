"""Persist course identities and resolve their bindings to video folders.

保存课程身份，并查询和恢复课程与视频库文件夹的绑定。
"""

from __future__ import annotations

from sqlite3 import Connection, Row
from uuid import uuid4


def initialize(db: Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS study_courses (
        id TEXT PRIMARY KEY, name TEXT NOT NULL,
        folder_id INTEGER UNIQUE REFERENCES video_folders(id) ON DELETE SET NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS study_course_folder_name
        AFTER UPDATE OF name ON video_folders
        BEGIN UPDATE study_courses SET name=NEW.name WHERE folder_id=NEW.id; END""")


def folders(db: Connection) -> list[dict]:
    return [dict(row) for row in db.execute("""SELECT f.id,f.name,f.parent_id,c.id course_id
        FROM video_folders f LEFT JOIN study_courses c ON c.folder_id=f.id
        ORDER BY f.library_order,f.id""")]


def folder_for_course(db: Connection, course_id: str) -> int | None:
    row = db.execute("SELECT folder_id FROM study_courses WHERE id=?", (course_id,)).fetchone()
    return row["folder_id"] if row else None


def nearest_course(db: Connection, folder_id: int | None) -> Row | None:
    return db.execute("""WITH RECURSIVE ancestors(id,parent_id,depth) AS (
        SELECT id,parent_id,0 FROM video_folders WHERE id=?
        UNION ALL SELECT f.id,f.parent_id,a.depth+1 FROM video_folders f JOIN ancestors a ON f.id=a.parent_id)
        SELECT c.id,c.name FROM ancestors a JOIN study_courses c ON c.folder_id=a.id ORDER BY a.depth LIMIT 1""",
                      (folder_id,)).fetchone()


def course_names_by_folder(db: Connection) -> dict[int, str]:
    return {row["folder_id"]: row["name"] for row in db.execute(
        "SELECT folder_id,name FROM study_courses WHERE folder_id IS NOT NULL")}


def create(db: Connection, *, folder_id: int | None = None, name: str = "") -> str:
    if folder_id is not None:
        existing = db.execute("SELECT id FROM study_courses WHERE folder_id=?", (folder_id,)).fetchone()
        if existing:
            return existing["id"]
        folder = db.execute("SELECT name FROM video_folders WHERE id=?", (folder_id,)).fetchone()
        if folder is None:
            raise KeyError("课程视频文件夹不存在")
        name = folder["name"]
    else:
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 240:
            raise ValueError("课程名称需要 1 至 240 个字符")
        name = name.strip()
        order = db.execute(
            "SELECT COALESCE(MAX(library_order),-1)+1 FROM video_folders WHERE parent_id IS NULL").fetchone()[0]
        folder_id = db.execute("INSERT INTO video_folders(name,library_order) VALUES(?,?)", (name, order)).lastrowid
    course_id = uuid4().hex
    db.execute("INSERT INTO study_courses(id,name,folder_id) VALUES(?,?,?)", (course_id, name, folder_id))
    return course_id


def bind(db: Connection, course_id: str, folder_id: int) -> None:
    if db.execute("SELECT 1 FROM study_courses WHERE id=?", (course_id,)).fetchone() is None:
        raise KeyError("课程资料夹不存在")
    folder = db.execute("SELECT name FROM video_folders WHERE id=?", (folder_id,)).fetchone()
    if folder is None:
        raise KeyError("视频文件夹不存在")
    owner = db.execute("SELECT id FROM study_courses WHERE folder_id=?", (folder_id,)).fetchone()
    if owner and owner["id"] != course_id:
        raise ValueError("此视频文件夹已绑定另一门课程")
    db.execute("UPDATE study_courses SET folder_id=?,name=? WHERE id=?", (folder_id, folder["name"], course_id))


def bindings_for_folders(db: Connection, folder_ids: list[int]) -> list[dict]:
    if not folder_ids:
        return []
    slots = ",".join("?" for _ in folder_ids)
    return [dict(row) for row in db.execute(
        f"SELECT id, folder_id FROM study_courses WHERE folder_id IN ({slots}) ORDER BY id", folder_ids)]


def restore_bindings(db: Connection, bindings: list[dict]) -> bool:
    """Restore unclaimed bindings and report whether any were skipped."""
    skipped = False
    for binding in bindings:
        result = db.execute(
            "UPDATE study_courses SET folder_id = ? WHERE id = ? AND folder_id IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM study_courses WHERE folder_id = ?)",
            (binding["folder_id"], binding["id"], binding["folder_id"]),
        )
        skipped = skipped or result.rowcount == 0
    return skipped
