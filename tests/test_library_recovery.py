"""Crash recovery for synthetic library edits and recycled file bundles.

用合成媒体验证视频库编辑和回收文件包的中断恢复。
"""

import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from classcue.library_edit import recovery
from classcue.video_store import VideoStore


SCRIPT = r"""
import os
from pathlib import Path
import sys

from classcue.library_edit import recovery
from classcue.video_store import ClosingConnection, VideoStore

root, mode, phase, video, storage = sys.argv[1:]
root = Path(root)
store = VideoStore(root / 'project.db')
trash = root / 'videos' / '.recycle_bin'
files = store._library_edits.recovery


def recycle(bundle):
    target = root / 'shell' / bundle.name
    bundle.rename(target)
    if phase == 'shell_move':
        os._exit(71)
    return {'original': str(bundle), 'path': str(target)}


def restore(ticket):
    bundle = Path(ticket['original'])
    Path(ticket['path']).rename(bundle)
    if phase == 'shell_restore':
        os._exit(71)
    return bundle


recovery.recycle_directory = recycle if storage == 'shell' else lambda _: None
recovery.restore_directory = restore
if phase == 'planned':
    save = files.save_attempt

    def save_then_exit(record):
        save(record)
        os._exit(71)

    files.save_attempt = save_then_exit
elif phase == 'first_move' or phase == 'partial_copy':
    move = files._move_without_overwrite

    def move_then_exit(source, destination, record):
        assert files.journal_path().is_file()
        if phase == 'partial_copy':
            Path(destination).write_bytes(b'partial destination')
        else:
            move(source, destination, record)
        os._exit(71)

    files._move_without_overwrite = move_then_exit
elif phase in ('before_commit', 'after_commit'):
    class CrashConnection(ClosingConnection):
        def commit(self):
            if phase == 'before_commit':
                os._exit(71)
            super().commit()
            os._exit(71)

    import classcue.video_store as video_store
    video_store.ClosingConnection = CrashConnection

if mode == 'delete':
    store.trash_video(int(video), trash)
elif mode == 'redo':
    store.undo_latest_library_edit(trash, redo=True)
else:
    store.undo_latest_library_edit(trash)
raise AssertionError('test phase did not interrupt the operation')
"""


def crash(fixture, mode, phase, storage="local"):
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT, str(fixture.root), mode, phase, str(fixture.id), storage],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    assert result.returncode == 71, (result.stdout, result.stderr)
    assert fixture.journal.is_file()
    return json.loads(fixture.journal.read_text(encoding="utf-8"))


def prepare(tmp_path, monkeypatch, *, files=True, shell=False):
    media = tmp_path / "videos"
    media.mkdir()
    (tmp_path / "shell").mkdir()
    video, audio = media / "a.mp4", tmp_path / "a.wav"
    originals = {video: b"synthetic video", audio: b"synthetic audio"} if files else {}
    for path, content in originals.items():
        path.write_bytes(content)
    store = VideoStore(tmp_path / "project.db")

    def recycle(bundle):
        target = tmp_path / "shell" / bundle.name
        bundle.rename(target)
        return {"original": str(bundle), "path": str(target)}

    def restore(ticket):
        directory = Path(ticket["original"])
        Path(ticket.get("path") or tmp_path / "shell" / directory.name).rename(directory)
        return directory

    if shell:
        monkeypatch.setattr(recovery, "recycle_directory", recycle)
        monkeypatch.setattr(recovery, "restore_directory", restore)
    return SimpleNamespace(root=tmp_path, store=store, originals=originals, trash=media / ".recycle_bin",
                           journal=tmp_path / "video-library-recycle.json",
                           id=store.create_video("a", "a.mp4", str(video), str(audio), 1_000))


def setup_history(fixture, mode):
    if mode in {"redo", "undo"}:
        fixture.store.trash_video(fixture.id, fixture.trash)
    if mode == "redo":
        fixture.store.undo_latest_library_edit(fixture.trash)


def assert_state(fixture, *, active, undo, redo, shell=False):
    store = VideoStore(fixture.store.path)
    assert bool(store.get_video(fixture.id)) is active
    assert bool(store.latest_library_undo()) is undo
    assert bool(store.latest_library_redo()) is redo
    if active:
        assert all(path.read_bytes() == content for path, content in fixture.originals.items())
    else:
        assert all(not path.exists() for path in fixture.originals)
        roots = [fixture.trash, fixture.root / "shell"] if shell else [fixture.trash]
        assert sorted(path.read_bytes() for root in roots for path in root.rglob("*") if path.is_file()) == sorted(fixture.originals.values())


@pytest.mark.parametrize("mode", ["delete", "redo", "undo"])
@pytest.mark.parametrize("phase", ["planned", "first_move", "before_commit", "after_commit"])
def test_process_exit_restores_the_correct_side_of_the_commit(tmp_path, monkeypatch, mode, phase):
    fixture = prepare(tmp_path, monkeypatch)
    setup_history(fixture, mode)
    journal = crash(fixture, mode, phase)
    assert journal["attempt_id"] != journal["operation_id"]
    assert all(item["sha256"] and item["size"] for item in journal["files"])
    store = VideoStore(fixture.store.path)
    store.recover_pending_recycle()
    store.recover_pending_recycle()
    assert not fixture.journal.exists()
    committed = phase == "after_commit"
    active = committed == (mode == "undo")
    assert_state(fixture, active=active, undo=not active,
                 redo=(mode == "redo" and not committed) or (mode == "undo" and committed))


@pytest.mark.parametrize("mode,phase", [("delete", "shell_move"), ("redo", "shell_move"), ("undo", "shell_restore")])
def test_process_exit_during_shell_handoff_recovers_bytes(tmp_path, monkeypatch, mode, phase):
    fixture = prepare(tmp_path, monkeypatch, shell=True)
    setup_history(fixture, mode)
    journal = crash(fixture, mode, phase, storage="shell")
    assert bool(journal.get("shell_pending")) == (mode == "undo")
    assert ("windows_recycle" in journal) == (mode == "undo")
    store = VideoStore(fixture.store.path)
    store.recover_pending_recycle()
    assert not fixture.journal.exists()
    assert_state(fixture, active=mode != "undo", undo=mode == "undo", redo=mode == "redo", shell=True)
    if mode == "undo":
        store.undo_latest_library_edit(fixture.trash)
        assert_state(fixture, active=True, undo=False, redo=True, shell=True)


@pytest.mark.parametrize("phase", ["before_commit", "after_commit"])
def test_database_only_redo_reuses_history_but_has_a_new_commit_identity(tmp_path, monkeypatch, phase):
    fixture = prepare(tmp_path, monkeypatch, files=False)
    setup_history(fixture, "redo")
    history_id = fixture.store.latest_library_redo()["operation_id"]
    journal = crash(fixture, "redo", phase)
    assert journal["files"] == []
    assert journal["operation_id"] == history_id
    store = VideoStore(fixture.store.path)
    store.recover_pending_recycle()
    assert not fixture.journal.exists()
    committed = phase == "after_commit"
    assert_state(fixture, active=not committed, undo=committed, redo=not committed)


@pytest.mark.parametrize("mode", ["delete", "undo"])
def test_recovery_keeps_both_copies_until_partial_copy_conflict_is_removed(tmp_path, monkeypatch, mode):
    fixture = prepare(tmp_path, monkeypatch)
    setup_history(fixture, mode)
    journal = crash(fixture, mode, "partial_copy")
    item = journal["files"][0]
    original, staging = Path(item["original"]), Path(item["trash"])
    source, destination = (staging, original) if mode == "undo" else (original, staging)
    good = source.read_bytes()
    store = VideoStore(fixture.store.path)
    for _ in range(2):
        with pytest.raises(OSError, match="原件和恢复记录已保留"):
            store.recover_pending_recycle()
        assert source.read_bytes() == good
        assert destination.read_bytes() == b"partial destination"
        assert fixture.journal.is_file()
    destination.unlink()
    store.recover_pending_recycle()
    assert not fixture.journal.exists()
    assert_state(fixture, active=mode == "delete", undo=mode == "undo", redo=False)


def test_interrupted_undo_keeps_files_left_in_place_by_legacy_partial_undo(tmp_path, monkeypatch):
    fixture = prepare(tmp_path, monkeypatch)
    setup_history(fixture, "undo")
    with fixture.store.connect() as connection:
        payload = json.loads(connection.execute("SELECT payload_json FROM recycle_bin").fetchone()[0])
    video, audio = payload["files"]
    shutil.move(video["trash"], video["original"])
    journal = crash(fixture, "undo", "first_move")
    assert journal["files"][0]["already_restored"]
    store = VideoStore(fixture.store.path)
    store.recover_pending_recycle()
    assert Path(video["original"]).read_bytes() == b"synthetic video"
    assert Path(audio["trash"]).read_bytes() == b"synthetic audio"
    assert store.get_video(fixture.id) is None
    assert store.latest_library_undo()
    store.undo_latest_library_edit(fixture.trash)
    assert_state(fixture, active=True, undo=False, redo=True)


def test_missing_shell_bundle_keeps_interrupted_undo_journal(tmp_path, monkeypatch):
    fixture = prepare(tmp_path, monkeypatch, shell=True)
    setup_history(fixture, "undo")
    pending = crash(fixture, "undo", "planned", storage="shell")
    ticket = pending["windows_recycle"]
    remote = Path(ticket["path"])
    lost_file = next(path for path in remote.rglob("*") if path.is_file())
    content = lost_file.read_bytes()
    lost_file.unlink()
    store = VideoStore(fixture.store.path)
    with pytest.raises(OSError, match="原件和恢复记录已保留"):
        store.recover_pending_recycle()
    assert fixture.journal.is_file()
    assert store.get_video(fixture.id) is None
    lost_file.write_bytes(content)
    store.recover_pending_recycle()
    assert not fixture.journal.exists()
    assert_state(fixture, active=False, undo=True, redo=False, shell=True)


def test_cross_volume_copy_will_not_replace_a_conflicting_file(tmp_path, monkeypatch):
    import errno

    fixture = prepare(tmp_path, monkeypatch)
    files = fixture.store._library_edits.recovery
    original, content = next(iter(fixture.originals.items()))
    destination = tmp_path / "destination"

    def conflicting_cross_volume_rename(source, target):
        Path(target).write_bytes(b"new file")
        raise OSError(errno.EXDEV, "synthetic cross-volume error")

    monkeypatch.setattr(type(original), "rename", conflicting_cross_volume_rename)
    with pytest.raises(FileExistsError):
        files.move(files.identity(original), original, destination)
    assert original.read_bytes() == content
    assert destination.read_bytes() == b"new file"


@pytest.mark.parametrize("action", ["unlink", "undo", "redo"])
def test_jobs_block_pending_file_recovery_before_database_only_api_edits(tmp_path, monkeypatch, action):
    from fastapi.testclient import TestClient
    from api.main import create_app

    fixture = prepare(tmp_path, monkeypatch)
    store = fixture.store
    primary = store.create_video("primary", "primary.mp4", str(tmp_path / "primary.mp4"), "", 1000)
    ordinary = store.create_video("ordinary", "ordinary.mp4", str(tmp_path / "ordinary.mp4"), "", 1000)
    store.set_secondary_view(primary, ordinary)
    folder = store.create_folder("Move target")
    with TestClient(create_app(store)) as client:
        store.set_video_folder(primary, folder, record_undo=True)
        if action == "redo":
            assert client.post("/api/library/undo").status_code == 200
        attempt = crash(fixture, "delete", "first_move")
        moved = attempt["files"][0]
        assert not Path(moved["original"]).exists()
        store.create_job("active-file-task", "video_process", primary)
        store.update_job("active-file-task", status="running")

        def edit():
            if action == "unlink":
                return client.delete(f"/api/videos/{primary}/secondary-view")
            return client.post(f"/api/library/{action}")

        response = edit()
        assert response.status_code == 409, response.text
        assert fixture.journal.is_file()
        assert Path(moved["trash"]).is_file() and not Path(moved["original"]).exists()
        assert store.get_secondary_view(primary)["video_id"] == ordinary
        store.update_job("active-file-task", status="completed")
        assert edit().status_code == 200
        assert Path(moved["original"]).is_file() and not fixture.journal.exists()
        if action == "undo":
            assert store.get_video(primary)["library_folder_id"] is None
        elif action == "redo":
            assert store.get_video(primary)["library_folder_id"] == folder
        else:
            assert store.get_secondary_view(primary) is None
        if action != "unlink":
            store.update_job("active-file-task", status="running")
            opposite = "redo" if action == "undo" else "undo"
            assert client.post(f"/api/library/{opposite}").status_code == 200
            assert client.delete(f"/api/videos/{primary}/secondary-view").status_code == 200


def test_interrupted_undo_cannot_remove_file_referenced_by_new_registration(tmp_path, monkeypatch):
    fixture = prepare(tmp_path, monkeypatch)
    setup_history(fixture, "undo")
    attempt = crash(fixture, "undo", "first_move")
    original = Path(attempt["files"][0]["original"])
    survivor = fixture.store.create_video("new", "new.mp4", str(original), "", 1000)
    with pytest.raises(ValueError, match="其他视频仍使用文件"):
        fixture.store.recover_pending_recycle()
    assert fixture.journal.is_file()
    assert original.read_bytes() == b"synthetic video"
    assert fixture.store.get_video(survivor) is not None
    assert fixture.store.get_video(fixture.id) is None
