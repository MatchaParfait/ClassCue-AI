"""Read course identities and record changes to their video folder bindings.

查询课程身份，保存视频文件夹绑定及其撤销记录。
"""

from __future__ import annotations

from classcue import course_identity


def _course(db, course_id: str) -> dict:
    row = db.execute("SELECT * FROM study_courses WHERE id=?", (course_id,)).fetchone()
    if row is None:
        raise KeyError("课程不存在")
    return dict(row)


class CourseStore:
    def __init__(self, store):
        self.store = store

    def folders(self):
        with self.store.connect() as db:
            return course_identity.folders(db)

    def courses(self):
        with self.store.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM study_courses ORDER BY created_at,rowid")]

    def course(self, course_id):
        with self.store.connect() as db:
            return _course(db, course_id)

    def for_folder(self, folder_id):
        with self.store.connect() as db:
            row = course_identity.nearest_course(db, folder_id)
            return _course(db, row["id"]) if row else None

    def create(self, *, folder_id=None, name=""):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            course_id = course_identity.create(db, folder_id=folder_id, name=name)
            return _course(db, course_id)

    def bind(self, course_id, folder_id, *, record_undo=False):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            edits = self.store._library_edits
            before = edits.course_binding(db, course_id) if record_undo else None
            course_identity.bind(db, course_id, folder_id)
            if record_undo:
                after = edits.course_binding(db, course_id)
                if before != after:
                    edits.record_edit(db, "course_binding", {"id": course_id, "before": before, "after": after})
            return _course(db, course_id)
