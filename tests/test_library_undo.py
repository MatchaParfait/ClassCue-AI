import sqlite3

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from classcue.video_store import VideoStore


@pytest.fixture
def library(tmp_path):
    store = VideoStore(tmp_path / "project.db")
    folder = store.create_folder("Chapter")
    videos = []
    for index in range(3):
        path = tmp_path / f"lesson-{index}.mp4"
        path.write_bytes(f"synthetic-{index}".encode())
        videos.append(store.create_video(str(index), path.name, str(path), "", 1000))
    store.reorder_library(None, [("folder", folder), *(("video", video) for video in videos)])
    with TestClient(create_app(store)) as client:
        yield store, client, folder, videos, tmp_path / "trash"


def positions(store):
    with store.connect() as connection:
        return [
            tuple(row) for row in connection.execute(
                "SELECT 'folder', id, parent_id, library_order FROM video_folders "
                "UNION ALL SELECT 'video', id, library_folder_id, library_order FROM videos "
                "ORDER BY 1, 2"
            )
        ]


def undo(client, kind):
    assert client.get("/api/library/undo/latest").json()["kind"] == kind
    response = client.post("/api/library/undo")
    assert response.status_code == 200, response.text
    assert response.json()["kind"] == kind
    return response.json()


def test_folder_edits_share_history_and_restart_hides_old_entries(library):
    store, client, parent, videos, _ = library
    created = client.post("/api/folders", json={"name": "New folder"})
    assert created.status_code == 201, created.text
    folder = created.json()["id"]
    client.post(f"/api/videos/{videos[0]}/folder", json={"folder_id": parent}).raise_for_status()
    client.patch(f"/api/folders/{folder}", json={"name": "Renamed"}).raise_for_status()
    undo(client, "rename_folder")
    assert store.get_folder(folder)["name"] == "New folder"
    undo(client, "move_video")
    assert store.get_video(videos[0])["library_folder_id"] is None
    undo(client, "create_folder")
    assert store.get_folder(folder) is None
    redo(client, "create_folder")
    assert store.get_folder(folder)["name"] == "New folder"

    client.patch(f"/api/folders/{folder}", json={"name": "Another name"}).raise_for_status()
    undo(client, "rename_folder")
    assert client.get("/api/library/redo/latest").json()["kind"] == "rename_folder"


def test_reopening_application_hides_previous_shortcut_history(tmp_path):
    database = tmp_path / "project.db"
    store = VideoStore(database)
    with TestClient(create_app(store)) as client:
        created = client.post("/api/folders", json={"name": "Saved folder"})
        created.raise_for_status()
        folder = created.json()["id"]
        client.patch(f"/api/folders/{folder}", json={"name": "Another name"}).raise_for_status()
        undo(client, "rename_folder")
        assert client.get("/api/library/undo/latest").json()["kind"] == "create_folder"
        assert client.get("/api/library/redo/latest").json()["kind"] == "rename_folder"

    reopened = VideoStore(database)
    with TestClient(create_app(reopened)) as client:
        assert client.get("/api/library/undo/latest").json() is None
        assert client.get("/api/library/redo/latest").json() is None
        assert client.post("/api/library/undo").status_code == 409
        assert client.post("/api/library/redo").status_code == 409
        client.patch(f"/api/folders/{folder}", json={"name": "New session"}).raise_for_status()
        undo(client, "rename_folder")
    assert reopened.get_folder(folder)["name"] == "Saved folder"


def test_restoring_an_old_recycle_entry_does_not_hide_current_session_redo(library):
    store, client, _, videos, _ = library
    client.delete(f"/api/videos/{videos[0]}").raise_for_status()
    store.begin_library_edit_session()
    client.delete(f"/api/videos/{videos[1]}").raise_for_status()
    current = undo(client, "video")
    client.post("/api/recycle-bin/undo").raise_for_status()
    assert store.get_video(videos[0]) is not None
    assert client.get("/api/library/redo/latest").json()["operation_id"] == current["operation_id"]
    redo(client, "video")
    assert store.get_video(videos[0]) is not None
    assert store.get_video(videos[1]) is None


def test_undo_create_does_not_remove_new_folder_contents(library):
    store, client, _, videos, _ = library
    response = client.post("/api/folders", json={"name": "New folder"})
    folder = response.json()["id"]
    store.set_video_folder(videos[0], folder)
    latest = client.get("/api/library/undo/latest").json()
    assert client.post("/api/library/undo").status_code == 409
    assert client.get("/api/library/undo/latest").json() == latest
    assert store.get_video(videos[0])["library_folder_id"] == folder


def test_retry_of_an_old_undo_does_not_undo_a_newer_edit(library):
    store, client, folder, _, _ = library
    created = client.post("/api/folders", json={"name": "New folder"})
    created.raise_for_status()
    old = client.get("/api/library/undo/latest").json()
    client.patch(f"/api/folders/{folder}", json={"name": "New name"}).raise_for_status()
    result = client.post("/api/library/undo", json={"operation_id": old["operation_id"]})
    assert result.status_code == 409
    assert store.get_folder(folder)["name"] == "New name"
    assert store.get_folder(created.json()["id"]) is not None


def test_mixed_move_order_and_delete_undo_in_persisted_reverse_order(library):
    store, client, folder, videos, _ = library
    original = positions(store)
    assert client.post(f"/api/videos/{videos[0]}/folder", json={"folder_id": folder}).status_code == 200
    moved = positions(store)
    assert client.post("/api/library/reorder", json={
        "parent_id": None,
        "ordered_items": [{"type": "video", "id": videos[2]}, {"type": "video", "id": videos[1]},
                          {"type": "folder", "id": folder}],
    }).status_code == 200
    reordered = positions(store)
    assert client.delete(f"/api/videos/{videos[2]}").status_code == 200
    assert VideoStore(store.path).latest_library_undo()["kind"] == "video"
    undo(client, "video")
    assert positions(store) == reordered
    undo(client, "reorder")
    assert positions(store) == moved
    result = undo(client, "move_video")
    assert result["parent_id"] is None
    assert positions(store) == original
    assert client.get("/api/library/undo/latest").json() is None
    assert client.post("/api/library/undo").status_code == 409


def test_folder_subtree_move_restores_parent_and_original_position(library):
    store, client, folder, videos, _ = library
    destination = store.create_folder("Destination")
    child = store.create_folder("Child", folder)
    leaf = store.create_folder("Leaf", child)
    store.set_video_folder(videos[0], leaf)
    original = positions(store)
    assert client.post(f"/api/folders/{child}/parent", json={"parent_id": destination}).status_code == 200
    result = undo(client, "move_folder")
    assert result["parent_id"] == folder
    assert positions(store) == original
    assert store.get_video(videos[0])["library_folder_id"] == leaf


def test_failed_and_noop_moves_do_not_consume_history(library):
    store, client, folder, videos, _ = library
    assert client.post(f"/api/videos/{videos[0]}/folder", json={"folder_id": None}).status_code == 200
    assert client.post(f"/api/folders/{folder}/parent", json={"parent_id": None}).status_code == 200
    assert client.get("/api/library/undo/latest").json() is None
    assert client.post(f"/api/videos/{videos[0]}/folder", json={"folder_id": folder}).status_code == 200
    latest = store.latest_library_undo()
    before = positions(store)
    assert client.post(f"/api/folders/{folder}/parent", json={"parent_id": folder}).status_code == 400
    assert client.post("/api/library/reorder", json={
        "ordered_items": [{"type": "video", "id": videos[0]}],
    }).status_code == 400
    assert store.latest_library_undo() == latest
    assert positions(store) == before
    undo(client, "move_video")


def test_missing_parent_keeps_history_for_retry(library):
    store, client, folder, videos, _ = library
    store.set_video_folder(videos[0], folder)
    with store.connect() as connection:
        original_folder = dict(connection.execute("SELECT * FROM video_folders WHERE id = ?", (folder,)).fetchone())
    assert client.post(f"/api/videos/{videos[0]}/folder", json={"folder_id": None}).status_code == 200
    store.delete_folder(folder)
    before = positions(store)
    latest = store.latest_library_undo()
    response = client.post("/api/library/undo")
    assert response.status_code == 409
    assert "原文件夹已不存在" in response.json()["detail"]
    assert positions(store) == before
    assert store.latest_library_undo() == latest
    with store.connect() as connection:
        store._library_edits._insert_rows(connection, "video_folders", [original_folder])
    undo(client, "move_video")
    assert store.get_video(videos[0])["library_folder_id"] == folder


def test_new_untracked_position_is_not_overwritten(library):
    store, client, folder, videos, _ = library
    assert client.post(f"/api/videos/{videos[0]}/folder", json={"folder_id": folder}).status_code == 200
    store.set_video_folder(videos[0], None)
    before = positions(store)
    latest = store.latest_library_undo()
    assert client.post("/api/library/undo").status_code == 409
    assert positions(store) == before
    assert store.latest_library_undo() == latest


def test_undo_rejects_new_ancestry_cycle_without_losing_record(library):
    store, client, folder, _, _ = library
    child = store.create_folder("Child", folder)
    assert client.post(f"/api/folders/{child}/parent", json={"parent_id": None}).status_code == 200
    store.set_folder_parent(folder, child)
    before = positions(store)
    latest = store.latest_library_undo()
    assert client.post("/api/library/undo").status_code == 409
    assert positions(store) == before
    assert store.latest_library_undo() == latest


def test_reorder_undo_is_atomic_and_retryable_on_database_failure(library):
    store, client, folder, videos, trash = library
    original = positions(store)
    store.reorder_library(None, [("video", videos[2])], record_undo=True)
    reordered = positions(store)
    latest = store.latest_library_undo()
    with store.connect() as connection:
        connection.execute(
            f"CREATE TRIGGER deny_undo BEFORE UPDATE OF library_order ON videos "
            f"WHEN OLD.id = {videos[1]} BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        store.undo_latest_library_edit(trash)
    assert positions(store) == reordered
    assert store.latest_library_undo() == latest
    with store.connect() as connection:
        connection.execute("DROP TRIGGER deny_undo")
    undo(client, "reorder")
    assert positions(store) == original


def test_legacy_recycle_records_migrate_before_new_layout_edits(library):
    store, _, folder, videos, trash = library
    recycled = store.trash_video(videos[0], trash)
    with store.connect() as connection:
        connection.execute("DROP TABLE library_undo_history")
    reopened = VideoStore(store.path)
    assert reopened.latest_library_undo()["operation_id"] == recycled["operation_id"]
    reopened.set_video_folder(videos[1], folder, record_undo=True)
    assert reopened.undo_latest_library_edit(trash)["kind"] == "move_video"
    assert reopened.undo_latest_library_edit(trash)["kind"] == "video"
    assert reopened.get_video(videos[0]) is not None
    assert VideoStore(store.path).latest_library_undo() is None


def test_direct_recycle_undo_updates_shared_history(library):
    store, _, folder, videos, trash = library
    store.set_video_folder(videos[0], folder, record_undo=True)
    store.trash_folder(folder, trash)
    assert store.undo_latest_recycle(trash)["kind"] == "folder"
    assert store.latest_library_undo()["kind"] == "move_video"
    store.undo_latest_library_edit(trash)
    assert store.get_video(videos[0])["library_folder_id"] is None


def test_new_siblings_are_kept_when_undoing_an_earlier_reorder(library):
    store, client, _, videos, _ = library
    original = positions(store)
    store.reorder_library(None, [("video", videos[2])], record_undo=True)
    added = store.create_folder("New folder")
    undo(client, "reorder")
    assert [row for row in positions(store) if row[:2] != ("folder", added)] == original
    assert store.get_folder(added) is not None


@pytest.mark.parametrize("kind", ["move", "reorder"])
def test_undo_preserves_the_visible_order_even_when_server_positions_are_tied(library, kind):
    store, client, folder, videos, _ = library
    with store.connect() as connection:
        connection.execute("UPDATE videos SET library_order = 0")
    original = positions(store)
    visible = [{"type": "video", "id": videos[1]}, {"type": "folder", "id": folder},
               {"type": "video", "id": videos[2]}, {"type": "video", "id": videos[0]}]
    if kind == "move":
        response = client.post(f"/api/videos/{videos[0]}/folder",
                               json={"folder_id": folder, "previous_order": visible})
    else:
        response = client.post("/api/library/reorder", json={
            "ordered_items": [{"type": "video", "id": videos[2]}], "previous_order": visible,
        })
    assert response.status_code == 200
    reopened = VideoStore(store.path)
    restored = reopened.undo_latest_library_edit(store.path.parent / "trash")
    assert restored["ordered_items"] == visible
    assert positions(store) == original


@pytest.mark.parametrize("previous,status", [
    ([{"type": "video", "id": 99999}], 400),
    ([{"type": "video", "id": 1}, {"type": "video", "id": 1}], 400),
    ([{"type": "unknown", "id": 1}], 422),
    ([{"type": "video", "id": "1"}], 422),
])
def test_invalid_previous_order_does_not_change_positions_or_history(library, previous, status):
    store, client, folder, videos, _ = library
    original = positions(store)
    response = client.post(f"/api/videos/{videos[0]}/folder",
                           json={"folder_id": folder, "previous_order": previous})
    assert response.status_code == status
    assert positions(store) == original
    assert store.latest_library_undo() is None


def test_visible_reorder_is_undoable_even_if_the_server_already_has_the_requested_positions(library):
    store, client, folder, videos, _ = library
    original = positions(store)
    visible = [{"type": "video", "id": video} for video in reversed(videos)] + [{"type": "folder", "id": folder}]
    saved = [{"type": "folder", "id": folder}] + [{"type": "video", "id": video} for video in videos]
    assert client.post("/api/library/reorder", json={"ordered_items": saved, "previous_order": visible}).status_code == 200
    assert positions(store) == original
    assert undo(client, "reorder")["ordered_items"] == visible
    assert positions(store) == original


def redo(client, kind):
    assert client.get("/api/library/redo/latest").json()["kind"] == kind
    response = client.post("/api/library/redo")
    assert response.status_code == 200, response.text
    assert response.json()["kind"] == kind
    return response.json()


def test_mixed_history_redoes_in_reverse_undo_order_and_survives_reopen(library):
    store, client, folder, videos, _ = library
    original = positions(store)
    client.post(f"/api/videos/{videos[0]}/folder", json={"folder_id": folder})
    moved = positions(store)
    client.post("/api/library/reorder", json={
        "ordered_items": [{"type": "video", "id": videos[2]}, {"type": "folder", "id": folder}],
    })
    ordered = positions(store)
    client.delete(f"/api/videos/{videos[2]}")
    deleted = positions(store)
    undo(client, "video")
    undo(client, "reorder")
    undo(client, "move_video")
    assert positions(store) == original
    assert VideoStore(store.path).latest_library_redo()["kind"] == "move_video"
    redo(client, "move_video")
    assert positions(store) == moved
    redo(client, "reorder")
    assert positions(store) == ordered
    redo(client, "video")
    assert positions(store) == deleted
    assert client.get("/api/library/redo/latest").json() is None
    assert client.post("/api/library/redo").status_code == 409
    undo(client, "video")
    assert positions(store) == ordered


def test_new_successful_edit_discards_redo_but_failed_and_noop_edits_do_not(library):
    store, client, folder, videos, _ = library
    client.post(f"/api/videos/{videos[0]}/folder", json={"folder_id": folder})
    undo(client, "move_video")
    latest = store.latest_library_redo()
    client.post(f"/api/videos/{videos[0]}/folder", json={"folder_id": None})
    assert client.post("/api/library/reorder", json={
        "ordered_items": [{"type": "video", "id": 99999}],
    }).status_code == 400
    assert store.latest_library_redo() == latest
    client.post(f"/api/videos/{videos[1]}/folder", json={"folder_id": folder})
    assert store.latest_library_redo() is None
    assert client.post("/api/library/redo").status_code == 409


def test_folder_delete_redo_rejects_new_descendants_and_preserves_retry(library):
    store, client, folder, videos, _ = library
    store.set_video_folder(videos[0], folder)
    client.delete(f"/api/folders/{folder}")
    undo(client, "folder")
    latest = store.latest_library_redo()
    child = store.create_folder("New child", folder)
    assert client.post("/api/library/redo").status_code == 409
    assert store.latest_library_redo() == latest
    assert store.get_video(videos[0]) is not None
    store.delete_folder(child)
    redo(client, "folder")
    assert store.get_folder(folder) is None
    undo(client, "folder")
    assert store.get_video(videos[0]) is not None


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("existing_course", [False, True])
def test_folder_delete_redo_protects_new_course_bindings_and_keeps_retry(library, nested, existing_course):
    from classcue.study_material_library.courses import StudyCourseStore

    store, client, folder, videos, _ = library
    child = store.create_folder("Child", folder)
    target = child if nested else folder
    store.set_video_folder(videos[0], child)
    courses = StudyCourseStore(store)
    course = courses.create(name="Existing course") if existing_course else None
    assert client.delete(f"/api/folders/{folder}").status_code == 200
    undo(client, "folder")
    latest = store.latest_library_redo()
    course = courses.bind(course["id"], target) if course else courses.create(folder_id=target)
    before = positions(store)
    response = client.post("/api/library/redo")
    assert response.status_code == 409
    assert "课程绑定已变化" in response.json()["detail"]
    assert courses.course(course["id"])["folder_id"] == target
    assert positions(store) == before
    assert store.latest_library_redo() == latest
    assert store.get_video(videos[0]) is not None

    destination = store.create_folder("Other course folder")
    courses.bind(course["id"], destination)
    redo(client, "folder")
    assert store.get_folder(folder) is None
    assert courses.course(course["id"])["folder_id"] == destination


def test_delete_redo_rejects_changed_metadata(library):
    store, client, _, videos, _ = library
    client.delete(f"/api/videos/{videos[0]}")
    undo(client, "video")
    store.set_status(videos[0], "transcribed")
    latest = store.latest_library_redo()
    assert client.post("/api/library/redo").status_code == 409
    assert store.latest_library_redo() == latest
    assert store.get_video(videos[0])["status"] == "transcribed"


def test_redo_layout_database_failure_is_atomic_and_retryable(library):
    store, client, folder, videos, trash = library
    store.set_video_folder(videos[0], folder, record_undo=True)
    undo(client, "move_video")
    original = positions(store)
    latest = store.latest_library_redo()
    with store.connect() as connection:
        connection.execute(
            "CREATE TRIGGER deny_redo BEFORE UPDATE OF library_order ON videos "
            "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        store.undo_latest_library_edit(trash, redo=True)
    assert positions(store) == original
    assert store.latest_library_redo() == latest
    with store.connect() as connection:
        connection.execute("DROP TRIGGER deny_redo")
    redo(client, "move_video")
    assert store.get_video(videos[0])["library_folder_id"] == folder


def test_delete_redo_keeps_files_and_history_on_failure_and_checks_changed_bytes(library):
    store, _, _, videos, trash = library
    video_id = videos[0]
    path = store.get_video(video_id)["video_path"]
    from pathlib import Path
    path = Path(path)
    original = path.read_bytes()
    store.trash_video(video_id, trash)
    store.undo_latest_library_edit(trash)
    latest = store.latest_library_redo()
    path.write_bytes(b"changed synthetic recording")
    with pytest.raises(ValueError, match="文件已被修改"):
        store.undo_latest_library_edit(trash, redo=True)
    assert store.latest_library_redo() == latest
    path.write_bytes(original)
    with store.connect() as connection:
        connection.execute(
            "CREATE TRIGGER deny_delete_redo BEFORE DELETE ON videos "
            "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        store.undo_latest_library_edit(trash, redo=True)
    assert path.read_bytes() == original
    assert store.get_video(video_id) is not None
    assert store.latest_library_redo() == latest
    with store.connect() as connection:
        connection.execute("DROP TRIGGER deny_delete_redo")
    store.undo_latest_library_edit(trash, redo=True)
    assert not path.exists()
    store.undo_latest_library_edit(trash)
    assert path.read_bytes() == original


def test_folder_undo_restores_nested_course_binding_unless_course_was_rebound(library):
    from classcue.study_material_library.courses import StudyCourseStore

    store, client, folder, videos, _ = library
    child = store.create_folder("Nested course", folder)
    newer = store.create_folder("Newer course")
    store.set_video_folder(videos[0], child)
    courses = StudyCourseStore(store)
    course = courses.create(folder_id=child)["id"]
    assert client.delete(f"/api/folders/{folder}").status_code == 200
    assert courses.course(course)["folder_id"] is None
    assert not undo(client, "folder").get("warnings")
    assert courses.course(course)["folder_id"] == child
    redo(client, "folder")
    courses.bind(course, newer)
    assert undo(client, "folder")["warnings"] == ["部分原课程绑定未恢复，已保留现有绑定"]
    assert courses.course(course)["folder_id"] == newer
    assert store.get_folder(child) is not None and store.get_video(videos[0]) is not None
    redo(client, "folder")
    assert courses.course(course)["folder_id"] == newer


@pytest.mark.parametrize("use_folder", [False, True])
def test_root_and_dedicated_secondary_recycle_together_and_stale_redo_keeps_new_reference(tmp_path, use_folder):
    store = VideoStore(tmp_path / "project.db")
    media = tmp_path / "videos"
    media.mkdir()
    trash = media / ".recycle_bin"
    primary_path, secondary_path = media / "primary.mp4", media / "secondary.mp4"
    primary_path.write_bytes(b"primary bytes")
    secondary_path.write_bytes(b"secondary bytes")
    primary = store.create_video("primary", primary_path.name, str(primary_path), "", 1000)
    secondary = store.create_video("secondary", secondary_path.name, str(secondary_path), "", 1000, secondary_only=True)
    outsider = store.create_video("outside", "outside.mp4", str(media / "outside.mp4"), "", 1000)
    folder = store.create_folder("Root")
    other_folder = store.create_folder("Outside tree")
    store.set_video_folder(primary, folder)
    store.set_video_folder(secondary, other_folder)
    store.set_secondary_view(primary, secondary, 1234)
    store.set_secondary_view_offset(primary, None, True)
    result = store.trash_folder(folder, trash) if use_folder else store.trash_video(primary, trash)
    assert result["videos"] == 2
    assert all(not path.exists() for path in (primary_path, secondary_path))
    assert store.get_video(primary) is None and store.get_video(secondary) is None
    store.undo_latest_library_edit(trash)
    assert primary_path.read_bytes() == b"primary bytes" and secondary_path.read_bytes() == b"secondary bytes"
    view = store.get_secondary_view(primary)
    assert (view["video_id"], view["offset_ms"], view["use_primary_audio"]) == (secondary, 1234, 1)
    store.undo_latest_library_edit(trash, redo=True)
    assert not secondary_path.exists()
    store.undo_latest_library_edit(trash)
    store.set_secondary_view(outsider, secondary)
    redo_entry = store.latest_library_redo()
    with pytest.raises(ValueError, match="副视角或文件夹归属已变化"):
        store.undo_latest_library_edit(trash, redo=True)
    assert store.latest_library_redo() == redo_entry
    assert store.get_secondary_view(outsider)["video_id"] == secondary
    assert secondary_path.read_bytes() == b"secondary bytes"


def test_folder_delete_never_recycles_a_secondary_shared_by_two_selected_videos(tmp_path):
    store = VideoStore(tmp_path / "project.db")
    media = tmp_path / "videos"
    media.mkdir()
    trash = media / ".recycle_bin"
    folder = store.create_folder("Folder")
    first = store.create_video("a", "a.mp4", str(media / "a.mp4"), "", 1000)
    second = store.create_video("b", "b.mp4", str(media / "b.mp4"), "", 1000)
    shared_path = media / "shared.mp4"
    shared_path.write_bytes(b"shared synthetic media")
    shared = store.create_video("c", shared_path.name, str(shared_path), "", 1000, secondary_only=True)
    for video in (first, second, shared):
        store.set_video_folder(video, folder)
    store.set_secondary_view(first, shared, 10)
    store.set_secondary_view(second, shared, 20)
    assert store.trash_folder(folder, trash)["videos"] == 2
    assert store.get_video(shared) is not None
    assert shared_path.read_bytes() == b"shared synthetic media"
    store.undo_latest_library_edit(trash)
    assert all(store.get_secondary_view(video)["video_id"] == shared for video in (first, second))
    assert store.undo_latest_library_edit(trash, redo=True)["videos"] == 2
    assert store.get_video(shared) is not None
    assert shared_path.read_bytes() == b"shared synthetic media"


def test_legacy_folder_redo_cannot_recycle_a_shared_secondary(tmp_path):
    import json

    store = VideoStore(tmp_path / "project.db")
    trash = tmp_path / ".recycle_bin"
    folder = store.create_folder("Folder")
    first = store.create_video("a", "a.mp4", str(tmp_path / "a.mp4"), "", 1000)
    second = store.create_video("b", "b.mp4", str(tmp_path / "b.mp4"), "", 1000)
    shared_path = tmp_path / "shared.mp4"
    shared_path.write_bytes(b"shared synthetic media")
    shared = store.create_video("c", shared_path.name, str(shared_path), "", 1000)
    for video in (first, second, shared):
        store.set_video_folder(video, folder)
    store.set_secondary_view(first, shared)
    store.set_secondary_view(second, shared)
    assert store.trash_folder(folder, trash)["videos"] == 3
    with store.connect() as connection:
        record = connection.execute("SELECT operation_id, payload_json FROM recycle_bin").fetchone()
        payload = json.loads(record["payload_json"])
        payload.pop("selection")
        next(row for row in payload["videos"] if row["id"] == shared)["is_secondary"] = 1
        connection.execute("UPDATE recycle_bin SET payload_json = ? WHERE operation_id = ?",
                           (json.dumps(payload), record["operation_id"]))
    store.undo_latest_library_edit(trash)
    redo_entry = store.latest_library_redo()
    with pytest.raises(ValueError, match="副视角仍被其他视频使用"):
        store.undo_latest_library_edit(trash, redo=True)
    assert store.latest_library_redo() == redo_entry
    assert shared_path.read_bytes() == b"shared synthetic media"
    assert all(store.get_secondary_view(video)["video_id"] == shared for video in (first, second))


@pytest.mark.parametrize("redo", [False, True])
@pytest.mark.parametrize("reference", ["video", "audio"])
def test_delete_or_redo_keeps_a_file_referenced_by_a_surviving_record(tmp_path, redo, reference):
    store = VideoStore(tmp_path / "project.db")
    trash = tmp_path / ".recycle_bin"
    path = tmp_path / "shared.mp4"
    path.write_bytes(b"shared managed file")
    first = store.create_video("a", path.name, str(path), "", 1000)
    if redo:
        store.trash_video(first, trash)
        store.undo_latest_library_edit(trash)
    video_path = path if reference == "video" else tmp_path / "other.mp4"
    audio_path = str(path) if reference == "audio" else ""
    survivor = store.create_video("b", "second.mp4", str(video_path), audio_path, 1000)
    histories = (store.latest_library_undo(), store.latest_library_redo())
    with pytest.raises(ValueError, match="其他视频仍使用文件"):
        if redo:
            store.undo_latest_library_edit(trash, redo=True)
        else:
            store.trash_video(first, trash)
    assert histories == (store.latest_library_undo(), store.latest_library_redo())
    assert store.get_video(first) is not None and store.get_video(survivor) is not None
    assert path.read_bytes() == b"shared managed file"
