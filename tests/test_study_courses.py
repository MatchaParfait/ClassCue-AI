"""Course identities and folder history after retirement of the study materials page.

验证学习资料退役后仍可查询和恢复课程身份与视频文件夹绑定。
"""

from fastapi.testclient import TestClient
import pytest

from api.main import create_app
from classcue.course_identity.service import CourseStore
from classcue.video_store import VideoStore


@pytest.fixture
def courses(tmp_path):
    return CourseStore(VideoStore(tmp_path / "library" / "project.db"))


def test_course_binding_undo_preserves_course_identity_and_later_bindings(courses):
    store = courses.store
    original = store.create_folder("Original")
    destination = store.create_folder("Destination")
    course = courses.create(folder_id=original)
    with TestClient(create_app(store)) as client:
        endpoint = f"/api/study-courses/{course['id']}/folder"
        client.put(endpoint, json={"folder_id": destination}).raise_for_status()
        assert courses.course(course["id"])["folder_id"] == destination
        client.post("/api/library/undo").raise_for_status()
        assert courses.course(course["id"])["folder_id"] == original
        client.post("/api/library/redo").raise_for_status()

        other = courses.create(folder_id=original)
        head = client.get("/api/library/undo/latest").json()
        blocked = client.post("/api/library/undo")
        assert blocked.status_code == 409
        assert client.get("/api/library/undo/latest").json() == head
        assert courses.course(course["id"])["folder_id"] == destination
        assert courses.course(other["id"])["folder_id"] == original


def test_course_identity_binds_folder_and_survives_rename_delete_restart(courses):
    course = courses.create(name="数据库原理")
    assert courses.create(folder_id=course["folder_id"])["id"] == course["id"]
    child = courses.store.create_folder("第一周", course["folder_id"])
    assert courses.for_folder(child)["id"] == course["id"]
    courses.store.update_folder(course["folder_id"], "数据库系统")
    assert courses.course(course["id"])["name"] == "数据库系统"
    with courses.store.connect() as db:
        db.execute("DELETE FROM video_folders WHERE id=?", (course["folder_id"],))
    restarted = CourseStore(VideoStore(courses.store.path))
    assert restarted.course(course["id"])["folder_id"] is None
    assert restarted.course(course["id"])["name"] == "数据库系统"
    target = courses.store.create_folder("重建课程")
    assert restarted.bind(course["id"], target)["id"] == course["id"]


def test_nested_courses_have_one_nearest_owner_and_different_ids_even_same_name(courses):
    outer = courses.create(name="课程")
    sub = courses.store.create_folder("课程", outer["folder_id"])
    inner = courses.create(folder_id=sub)
    assert outer["id"] != inner["id"]
    assert courses.for_folder(sub) == inner
    with pytest.raises(ValueError, match="已绑定"):
        courses.bind(outer["id"], sub)


def test_course_api_operates_without_the_retired_materials_schema(courses):
    with TestClient(create_app(courses.store)) as client:
        assert client.post("/api/study-courses", json={}).status_code == 400
        response = client.post("/api/study-courses", json={"name": "数据库"})
        assert response.status_code == 201
        course = response.json()
        assert set(course) == {"id", "name", "folder_id", "created_at"}
        assert client.get(f"/api/study-courses/for-folder/{course['folder_id']}").json() == course
        assert client.get("/api/study-courses").json() == [course]
        assert client.get("/api/study-courses/folders").json()[0]["course_id"] == course["id"]
        api_paths = client.get("/openapi.json").json()["paths"]
        assert all(not path.startswith(("/api/study-documents", "/api/study-questions", "/api/course-questions"))
                   and not path.endswith("/video-questions") for path in api_paths)
    with courses.store.connect() as db:
        tables = {row["name"] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "study_courses" in tables
    assert not tables.intersection({
        "study_documents", "study_document_blocks", "study_questions", "study_question_regions", "course_questions",
    })
