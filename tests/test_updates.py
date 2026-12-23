import base64
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
from threading import Event, RLock, Thread
import time
from types import SimpleNamespace
from uuid import uuid4
import zipfile
import sqlite3
import shutil
import subprocess

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from classcue.updates.install import apply, cleanup_completed_install, inventory, recover, stage
from classcue.updates.center import UpdateCenter, read_json, write_json
from classcue.updates.version import VERSION
from classcue.updates.security import (
    MARKER, asset_url, canonical, digest, managed_name, runtime_hash, sign,
    validate_feed, validate_inventory, verify,
)


@pytest.fixture
def distribution(tmp_path):
    root = tmp_path / "app"
    root.mkdir()
    key = Ed25519PrivateKey.generate()
    private = base64.b64encode(key.private_bytes_raw()).decode()
    public = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    cfg = {"repository": "owner/project", "public_key": public, "data_schema": 1}
    write_json(root / "release_config.json", cfg)
    files = {
        "pyproject.toml": f'[project]\nversion = "{VERSION}"\n',
        "uv.lock": f'[[package]]\nname = "classroom-video-study"\nversion = "{VERSION}"\nsource = {{virtual = "."}}\n',
        "scripts/desktop_launcher.vbs": "' launcher",
        "frontend/dist/index.html": "<h1>old</h1>",
        "main.py": "old code",
        "obsolete.py": "removed by update",
    }
    for name, value in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value, encoding="utf-8")
    old = {"schema": 1, "repository": cfg["repository"], "version": VERSION, "data_schema": 1,
           "files": {name: digest(root / name) for name in [*files, "release_config.json"]}}
    write_json(root / MARKER, sign(old, private))
    new_version = "99.0.0"
    new_files = {name: (root / name).read_bytes() for name in old["files"] if name != "obsolete.py"}
    new_files["main.py"] = b"new code"
    new_files["added.py"] = b"new module"
    new_files["pyproject.toml"] = f'[project]\nversion = "{new_version}"\n'.encode()
    new_files["uv.lock"] = files["uv.lock"].replace(VERSION, new_version).encode()
    import hashlib
    new = {**old, "version": new_version, "files": {name: hashlib.sha256(data).hexdigest() for name, data in new_files.items()}}
    directory = root / ".runtime/updates"
    directory.mkdir(parents=True)
    archive = directory / "package.zip"
    with zipfile.ZipFile(archive, "w") as package:
        for name, data in new_files.items():
            package.writestr(name, data)
        package.writestr(MARKER, canonical(sign(new, private)))
    now = datetime.now(timezone.utc)
    payload = {"schema": 1, "repository": cfg["repository"], "revision": 10,
               "issued_at": now.isoformat(), "expires_at": (now + timedelta(days=10)).isoformat(),
               "release": {"version": new_version, "asset": "update.zip", "url": asset_url(cfg["repository"], "v" + new_version, "update.zip"),
                           "size": archive.stat().st_size, "sha256": digest(archive),
                           "runtime_hash": runtime_hash(root / "uv.lock"), "data_schema": 1, "notes": "New release"},
               "announcements": [{"id": "notice-1", "title": "Notice", "body": "<script>is text</script>",
                                  "published_at": now.isoformat(), "level": "important"}]}
    feed = sign(payload, private)
    write_json(directory / "feed.json", feed)
    center = UpdateCenter(root)
    archive.rename(center.package_path(payload["release"]))
    center.state["download_sha256"] = payload["release"]["sha256"]
    center._save()
    return SimpleNamespace(root=root, directory=directory, center=center, cfg=cfg, old=old,
                           private=private, public=public, payload=payload, feed=feed, new=new)


def test_signed_update_and_announcements_are_read_without_network(distribution):
    d = distribution
    d.center.fetch_json = lambda *_: pytest.fail("GET must not connect")
    status = d.center.status()
    assert status["portable"] and status["ready"] and status["compatible"]
    assert status["release"]["version"] == "99.0.0"
    assert not status["announcements"][0]["read"]
    assert d.center.mark_read(["notice-1", "unknown"])["announcements"][0]["read"]
    assert UpdateCenter(d.root).status()["announcements"][0]["read"]
    d.center.preferences({"auto_check": False, "show_announcements": False})
    assert not UpdateCenter(d.root).status()["preferences"]["auto_check"]


@pytest.mark.parametrize("persistent", [False, True])
def test_atomic_state_write_retries_only_bounded_windows_sharing_failures(tmp_path, monkeypatch, persistent):
    from classcue.updates import center as app_updates
    path = tmp_path / "state.json"
    write_json(path, {"old": True})
    original, calls, delays = Path.replace, [], []
    def replace(source, target):
        calls.append(target)
        if persistent or len(calls) < 3:
            error = PermissionError("fixture sharing violation")
            error.winerror = 32
            raise error
        return original(source, target)
    monkeypatch.setattr(Path, "replace", replace)
    monkeypatch.setattr(app_updates.time, "sleep", delays.append)
    if persistent:
        with pytest.raises(PermissionError):
            write_json(path, {"new": True})
        assert read_json(path) == {"old": True}
        assert len(calls) == 8 and sum(delays) < 4
    else:
        write_json(path, {"new": True})
        assert read_json(path) == {"new": True}
        assert len(calls) == 3
    assert not list(tmp_path.glob("*.tmp"))


def test_atomic_state_does_not_hide_other_permission_errors(tmp_path, monkeypatch):
    def denied(*_args):
        raise PermissionError("fixture persistent ACL error")
    monkeypatch.setattr(Path, "replace", denied)
    with pytest.raises(PermissionError):
        write_json(tmp_path / "state.json", {"new": True})
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("failure", ["state_write", "worker_start"])
def test_update_check_can_retry_after_startup_failure(distribution, monkeypatch, failure):
    from api.updates import router
    from classcue.updates import center as app_updates

    d = distribution
    center = d.center
    state_file = d.directory / "state.json"
    previous_attempt = center.clock() - 2 * 86400
    center.state["last_attempt"] = previous_attempt
    center._save()
    original_save = center._save
    expected_feed = (d.directory / "feed.json").read_bytes()
    fetched, finish_fetch = Event(), Event()
    workers = []
    requests = []
    fail = True

    def save():
        nonlocal fail
        if failure == "state_write" and fail:
            fail = False
            raise PermissionError("synthetic state write failure")
        original_save()

    class CheckThread(Thread):
        def start(self):
            nonlocal fail
            if failure == "worker_start" and fail:
                fail = False
                raise RuntimeError("synthetic thread startup failure")
            super().start()
            workers.append(self)

    def fetch(url):
        requests.append(url)
        fetched.set()
        assert finish_fetch.wait(5)
        return d.feed

    monkeypatch.setattr(center, "_save", save)
    monkeypatch.setattr(center, "fetch_json", fetch)
    monkeypatch.setattr(app_updates, "Thread", CheckThread)
    app = FastAPI()
    jobs = SimpleNamespace(is_running=lambda: False)
    provider = SimpleNamespace(get=lambda: SimpleNamespace(list_paused_jobs=lambda: []))
    app.include_router(router(center, jobs, provider, Event(), Event()))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        try:
            initial = client.post("/api/updates/check")
            assert initial.status_code == 409
            idle = client.get("/api/updates").json()
            assert not idle["checking"] and idle["error"] and idle["announcements"]
            assert not idle["last_checked"]
            assert center.state["last_attempt"] == read_json(state_file)["last_attempt"] == previous_attempt
            assert (d.directory / "feed.json").read_bytes() == expected_feed
            for worker in workers:
                worker.join(2)
                assert not worker.is_alive()
            assert not requests

            assert client.post("/api/updates/check").json()["checking"]
            assert fetched.wait(2)
            assert client.post("/api/updates/check").json()["checking"]
            assert center.start_check(automatic=True)["checking"]
            assert len(requests) == 1
        finally:
            finish_fetch.set()
            for worker in workers:
                worker.join(5)
                assert not worker.is_alive()
        done = client.get("/api/updates").json()
        assert not done["checking"] and not done["error"] and done["last_checked"]
        assert center.state["last_attempt"] == read_json(state_file)["last_attempt"] > previous_attempt


def test_background_scheduler_retries_after_check_registration_failure(distribution, monkeypatch):
    from classcue.updates import center as app_updates

    d = distribution
    center = d.center
    original_save = center._save
    waits, workers = [], []
    fail = True

    def save():
        nonlocal fail
        if fail:
            fail = False
            raise PermissionError("synthetic state write failure")
        original_save()

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            center.stop_event.set()
        return center.stop_event.is_set()

    class UpdateThread(Thread):
        def start(self):
            super().start()
            if self.name == "release-check":
                workers.append(self)

    monkeypatch.setattr(center, "_save", save)
    monkeypatch.setattr(center.stop_event, "wait", wait)
    monkeypatch.setattr(center, "fetch_json", lambda _: d.feed)
    monkeypatch.setattr(app_updates, "Thread", UpdateThread)
    center.start_background()
    center.thread.join(5)
    assert not center.thread.is_alive()
    for worker in workers:
        worker.join(5)
        assert not worker.is_alive()
    assert waits == [12, 3600, 3600]
    assert center.status()["last_checked"]
    assert not center.status()["checking"]


def test_tampered_expired_and_replayed_feeds_are_not_accepted(distribution):
    d = distribution
    d.feed["payload"]["announcements"][0]["title"] = "tampered"
    with pytest.raises(ValueError):
        verify(d.feed, d.public)
    for changes in [
        {"repository": "attacker/repo"}, {"revision": 0},
        {"expires_at": "2000-01-01T00:00:00Z"}, {"issued_at": "2099-01-01T00:00:00Z"},
    ]:
        payload = {**d.payload, **changes}
        with pytest.raises(ValueError):
            validate_feed(payload, d.cfg["repository"], now=time.time(), minimum_revision=10)


@pytest.mark.parametrize("name", [
    "../secret.py", "/absolute.py", "C:/a.py", "api/../../data/x.py", "api\\x.py",
    ".runtime/secret.py", "models/x.py", "api/NUL.py", "api/x.py:evil", "api/x. /a.py",
    "api/CON", "frontend/src/x.ts", "api//x.py", "api/./x.py",
    "integrations/unrelated/index.mjs", "integrations/dsh-desktop/test/bridge.test.mjs",
    "integrations/dsh-desktop/connection.json", "integrations/dsh-desktop/state.json",
    "integrations/dsh-desktop/.runtime/connection.json",
])
def test_reserved_and_traversal_paths_are_rejected(name):
    with pytest.raises(ValueError):
        managed_name(name)


def test_inventory_case_collisions_are_rejected(distribution):
    value = distribution.old
    value["files"]["MAIN.py"] = value["files"]["main.py"]
    with pytest.raises(ValueError):
        validate_inventory(value)


def test_source_installs_and_edited_programs_cannot_update(distribution):
    d = distribution
    (d.root / ".git").mkdir()
    assert not d.center.status()["portable"]
    with pytest.raises(ValueError):
        d.center.reserve_install()
    (d.root / ".git").rmdir()
    (d.root / "main.py").write_text("local modifications")
    with pytest.raises(ValueError, match="main.py"):
        stage(d.root, d.center.reserve_install())


def test_update_transaction_preserves_data_and_removes_only_managed_files(distribution):
    d = distribution
    write_json(d.root / "data/settings.json", {"private": "user data"})
    (d.root / "models").mkdir()
    (d.root / "models/model.bin").write_bytes(b"weights")
    (d.root / "local_notes.py").write_text("untracked")
    plan = d.center.reserve_install()
    staged, old, new = stage(d.root, plan)
    apply(d.root, plan, staged, old, new)
    assert (d.root / "main.py").read_text() == "new code"
    assert not (d.root / "obsolete.py").exists()
    assert (d.root / "added.py").is_file()
    assert (d.root / "local_notes.py").read_text() == "untracked"
    assert read_json(d.root / "data/settings.json") == {"private": "user data"}
    assert (d.root / "models/model.bin").read_bytes() == b"weights"
    assert inventory(d.root, d.public)["version"] == "99.0.0"
    assert read_json(d.directory / "transaction.json")["status"] == "installed"
    assert (d.directory / "backups" / plan["id"] / "main.py").read_text() == "old code"
    completion = read_json(d.directory / "backups" / plan["id"] / "backup-state.json")
    assert completion["status"] == "complete" and completion["id"] == plan["id"]
    assert completion["database_backed_up"] is False

    archive = d.directory / f"{plan['version']}-{plan['release']['sha256']}.zip"
    helper = d.directory / "helper" / plan["id"]
    helper.mkdir(parents=True)
    (helper / "worker.py").write_text("synthetic helper")
    unrelated = d.directory / "staging" / "another-update"
    unrelated.mkdir()
    cleanup_completed_install(d.center, plan["version"])
    assert all(path.exists() for path in (archive, staged, helper))
    transaction = d.directory / "transaction.json"
    write_json(transaction, {**read_json(transaction), "status": "completed"})
    cleanup_completed_install(d.center, plan["previous_version"])
    assert all(path.exists() for path in (archive, staged, helper))
    completed = read_json(transaction)
    legacy = {key: value for key, value in completed.items() if key != "archive_sha256"}
    write_json(transaction, legacy)
    cleanup_completed_install(d.center, plan["version"])
    assert all(path.exists() for path in (archive, staged, helper))
    write_json(transaction, completed)
    assert d.center.state["download_sha256"] == plan["release"]["sha256"]
    cleanup_completed_install(d.center, plan["version"])
    assert not any(path.exists() for path in (archive, staged, helper))
    assert read_json(transaction)["artifacts_cleaned"]
    assert "download_sha256" not in d.center.state
    assert "download_sha256" not in read_json(d.directory / "state.json")
    assert unrelated.is_dir()
    assert (d.directory / "backups" / plan["id"] / "main.py").read_text() == "old code"


def test_sqlite_snapshot_is_consistent_and_never_restored_over_user_data(distribution):
    d = distribution
    database = d.root / "data/project.db"
    database.parent.mkdir()
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE lessons(title TEXT)")
        connection.execute("INSERT INTO lessons VALUES ('user lesson')")
    plan = d.center.reserve_install()
    plan["database_path"] = str(database)
    staged, old, new = stage(d.root, plan)
    apply(d.root, plan, staged, old, new)
    snapshot = d.directory / "backups" / plan["id"] / "library-backup.sqlite3"
    assert read_json(snapshot.parent / "backup-state.json")["database_backed_up"] is True
    with sqlite3.connect(snapshot) as connection:
        assert connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT title FROM lessons").fetchone()[0] == "user lesson"
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT title FROM lessons").fetchone()[0] == "user lesson"


def test_busy_database_is_not_touched_by_installer(distribution):
    from classcue.storage.database_lease import DatabaseLease, DatabaseBusyError
    d = distribution
    database = d.root / "data/project.db"
    plan = d.center.reserve_install()
    plan["database_path"] = str(database)
    staged, old, new = stage(d.root, plan)
    owner = DatabaseLease()
    owner.acquire(database)
    try:
        with pytest.raises(DatabaseBusyError):
            apply(d.root, plan, staged, old, new)
        assert digest(d.root / "main.py") == old["files"]["main.py"]
        assert not (d.directory / "backups" / plan["id"] / "backup-state.json").exists()
    finally:
        owner.release()


def test_failed_replacement_rolls_back_all_touched_program_files(distribution, monkeypatch):
    import classcue.updates.install as installer
    d = distribution
    plan = d.center.reserve_install()
    staged, old, new = stage(d.root, plan)
    original = installer.replace_file
    failed = False

    def fail_once(source, target):
        nonlocal failed
        if target == d.root / "main.py" and not failed:
            failed = True
            raise OSError("simulated disk failure")
        original(source, target)
    monkeypatch.setattr(installer, "replace_file", fail_once)
    with pytest.raises(OSError):
        apply(d.root, plan, staged, old, new)
    for name, checksum in old["files"].items():
        assert digest(d.root / name) == checksum
    assert not (d.root / "added.py").exists()
    assert read_json(d.directory / "transaction.json")["status"] == "rolled_back"


def test_interrupted_replacement_is_recoverable(distribution, monkeypatch):
    import classcue.updates.install as installer
    d = distribution
    plan = d.center.reserve_install()
    staged, old, new = stage(d.root, plan)
    original = installer.replace_file
    def power_loss(source, target):
        if target == d.root / "main.py":
            raise KeyboardInterrupt()
        original(source, target)
    monkeypatch.setattr(installer, "replace_file", power_loss)
    with pytest.raises(KeyboardInterrupt):
        apply(d.root, plan, staged, old, new)
    assert read_json(d.directory / "transaction.json")["status"] == "replacing"
    monkeypatch.setattr(installer, "replace_file", original)
    recover(d.root)
    assert read_json(d.directory / "transaction.json")["status"] == "rolled_back"
    assert digest(d.root / "main.py") == old["files"]["main.py"]


def test_unknown_file_collision_and_download_tampering_are_rejected(distribution):
    d = distribution
    (d.root / "added.py").write_text("user file")
    with pytest.raises(ValueError, match="冲突"):
        stage(d.root, d.center.reserve_install())
    (d.root / "added.py").unlink()
    package = d.center.package_path(d.payload["release"])
    package.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="校验"):
        stage(d.root, d.center.reserve_install())


@pytest.mark.parametrize("entry", ["../escaped.py", "api/NUL.py", "api\\evil.py", "MAIN.py"])
def test_even_signed_zip_with_unexpected_or_unsafe_entries_is_rejected(distribution, entry):
    d = distribution
    release = d.payload["release"]
    archive = d.center.package_path(release)
    with zipfile.ZipFile(archive, "a") as package:
        package.writestr(entry, b"evil")
    release.update(size=archive.stat().st_size, sha256=digest(archive))
    archive.rename(d.center.package_path(release))
    write_json(d.directory / "feed.json", sign(d.payload, d.private))
    d.center.state["download_sha256"] = release["sha256"]
    with pytest.raises(ValueError):
        stage(d.root, d.center.reserve_install())
    assert not (d.root.parent / "escaped.py").exists()


def test_dependencies_are_compared_without_project_version_only(distribution):
    d = distribution
    original = runtime_hash(d.root / "uv.lock")
    value = (d.root / "uv.lock").read_text()
    (d.root / "uv.lock").write_text(value.replace(VERSION, "5.4.3"))
    assert runtime_hash(d.root / "uv.lock") == original
    (d.root / "uv.lock").write_text(value + '\n[[package]]\nname="changed-dependency"\nversion="1.0.0"\n')
    assert runtime_hash(d.root / "uv.lock") != original
    assert not d.center.status()["compatible"]


def test_native_reservation_blocks_tasks_and_rejects_web_or_cross_origin(distribution, monkeypatch):
    from api.updates import router
    d = distribution
    monkeypatch.setenv("CLASSROOM_UPDATE_TOKEN", "test-native-secret")
    busy = {"running": False, "paused": []}
    jobs = SimpleNamespace(_lock=RLock(), is_running=lambda: busy["running"])
    provider = SimpleNamespace(get=lambda: SimpleNamespace(list_paused_jobs=lambda: busy["paused"]),
                               database_path=lambda: d.root / "data/project.db")
    migrating, updating = Event(), Event()
    app = FastAPI()
    app.include_router(router(d.center, jobs, provider, migrating, updating))
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        assert client.get("/api/updates").status_code == 200
        assert client.post("/api/updates/check", headers={"Origin": "https://evil.example"}).status_code == 403
        assert client.post("/api/updates/check", headers={"Host": "evil.example"}).status_code == 403
        assert client.post("/api/updates/prepare-install").status_code == 403
        headers = {"Authorization": "Bearer test-native-secret"}
        assert client.post("/api/updates/prepare-install", headers={**headers, "Origin": "http://127.0.0.1:8765"}).status_code == 403
        busy["paused"] = [{}]
        assert client.post("/api/updates/prepare-install", headers=headers).status_code == 409
        busy["paused"] = []
        busy["running"] = True
        assert client.post("/api/updates/prepare-install", headers=headers).status_code == 409
        busy["running"] = False
        migrating.set()
        assert client.post("/api/updates/prepare-install", headers=headers).status_code == 409
        migrating.clear()
        assert client.post("/api/updates/prepare-install", headers=headers).status_code == 200
        assert updating.is_set()
        assert client.post("/api/updates/cancel-install", headers=headers).status_code == 200
        assert not updating.is_set()


def test_headless_api_and_later_desktop_share_native_update_authorization(distribution, monkeypatch):
    from api.updates import router
    from classcue.desktop.runtime import Services

    d = distribution
    monkeypatch.delenv("CLASSROOM_UPDATE_TOKEN", raising=False)
    jobs = SimpleNamespace(_lock=RLock(), is_running=lambda: False)
    provider = SimpleNamespace(get=lambda: SimpleNamespace(list_paused_jobs=lambda: []),
                               database_path=lambda: d.root / "data/project.db")
    updating = Event()
    app = FastAPI()
    app.include_router(router(d.center, jobs, provider, Event(), updating))
    # Opening a window reuses the API; changing the parent environment cannot
    # replace authorization already held by that separate server process.
    services = Services(d.root)
    monkeypatch.setenv("CLASSROOM_UPDATE_TOKEN", "later-desktop-environment")
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        assert client.post("/api/updates/prepare-install").status_code == 403
        assert client.post("/api/updates/prepare-install", headers={
            "Authorization": f"Bearer {services.update_token}",
            "Origin": "http://127.0.0.1:8765",
        }).status_code == 403
        headers = {"Authorization": f"Bearer {services.update_token}"}
        assert client.post("/api/updates/prepare-install", headers=headers).status_code == 200
        assert updating.is_set()
        assert client.post("/api/updates/cancel-install", headers=headers).status_code == 200
        assert not updating.is_set()


def test_download_resumes_and_validates_signed_hash(distribution):
    d = distribution
    release = d.payload["release"]
    target = d.center.package_path(release)
    contents = target.read_bytes()
    target.unlink()
    target.with_suffix(".part").write_bytes(contents[:100])
    class Response(io.BytesIO):
        status = 206
        headers = {"Content-Range": f"bytes 100-{len(contents)-1}/{len(contents)}"}
    def download(url, *, headers):
        assert url == release["url"] and headers == {"Range": "bytes=100-"}
        return Response(contents[100:])
    d.center.download = download
    d.center._download(release)
    assert target.read_bytes() == contents
    assert d.center.status()["ready"]


def test_failed_network_check_keeps_valid_cache(distribution):
    d = distribution
    def offline(_url):
        raise OSError("offline")
    d.center.fetch_json = offline
    d.center._check()
    state = d.center.status()
    assert state["error"] and state["release"] and state["announcements"]


def test_announcement_schedule_expiry_and_version_filter(distribution):
    d = distribution
    notice = d.payload["announcements"][0]
    d.payload["announcements"] = [
        {**notice, "id": "future", "published_at": "2099-01-01T00:00:00Z"},
        {**notice, "id": "expired", "published_at": "2000-01-01T00:00:00Z", "expires_at": "2001-01-01T00:00:00Z"},
        {**notice, "id": "wrong-version", "min_version": "50.0.0"},
        notice,
    ]
    write_json(d.directory / "feed.json", sign(d.payload, d.private))
    assert [item["id"] for item in d.center.status()["announcements"]] == ["notice-1"]


def test_development_configuration_uses_public_release_repository():
    root = Path(__file__).resolve().parents[1]
    cfg = read_json(root / "release_config.json")
    assert cfg["repository"] == "MatchaParfait/ClassCue-AI"


def test_missing_or_damaged_configuration_disables_updates_without_breaking_local_api(tmp_path):
    center = UpdateCenter(tmp_path)
    assert not center.status()["configured"] and center.status()["error"]
    assert center.status()["repository"] == "MatchaParfait/ClassCue-AI"
    write_json(tmp_path / "release_config.json", [])
    damaged = UpdateCenter(tmp_path).status()
    assert not damaged["configured"]
    assert damaged["repository"] == "MatchaParfait/ClassCue-AI"


def test_native_install_rejects_unsaved_busy_and_foreign_pages():
    from classcue.desktop.runtime import Lifecycle
    from scripts.desktop_app import NativeAPI
    ui = SimpleNamespace(window=SimpleNamespace(get_current_url=lambda: "http://127.0.0.1:8765/"))
    services = SimpleNamespace(origin="http://127.0.0.1:8765")
    lifecycle = Lifecycle(services, ui)
    lifecycle.ready = True
    native = NativeAPI(lifecycle, ui)
    for field in ["unsaved_changes", "starting", "exiting"]:
        setattr(lifecycle, field, True)
        with pytest.raises(RuntimeError):
            native.install_update()
        setattr(lifecycle, field, False)
    ui.window.get_current_url = lambda: "https://evil.example"
    with pytest.raises(PermissionError):
        native.install_update()


def test_detached_helper_preflights_then_waits_for_native_host_before_replacing(distribution):
    from classcue.updates.install import prepare_helper, spawn_helper
    from filelock import FileLock
    d = distribution
    source_root = Path(__file__).resolve().parents[1]
    package = d.root / "classcue"
    package.mkdir()
    for name in ["__init__.py", "paths.py", "updates/__init__.py", "updates/install.py", "updates/center.py",
                 "updates/version.py", "updates/security.py", "storage/__init__.py", "storage/database_lease.py"]:
        target = package / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_root / "classcue" / name, target)
    shutil.copy2(source_root / "scripts/app_update_worker.py", d.root / "scripts/app_update_worker.py")
    plan = d.center.reserve_install()
    helper = prepare_helper(d.root, plan)
    # The production worker runs unchanged; replace only its final GUI launch.
    installer = helper / "classcue" / "updates/install.py"
    installer.write_text(installer.read_text(encoding="utf-8") +
                         "\n\ndef launch(root):\n    write_json(updates_dir(root) / 'qa-launched.json', {'ok': True})\n",
                         encoding="utf-8")
    process = None
    try:
        with FileLock(str(d.root / ".runtime/desktop_instance.lock"), timeout=0):
            process = spawn_helper(d.root, plan, helper)
            deadline = time.monotonic() + 15
            while read_json(d.directory / "helper-ready.json", {}).get("id") != plan["id"]:
                assert process.poll() is None
                assert time.monotonic() < deadline
                time.sleep(.05)
            assert (d.root / "main.py").read_text() == "old code"
        assert process.wait(timeout=20) == 0
        assert (d.root / "main.py").read_text() == "new code"
        assert read_json(d.directory / "qa-launched.json") == {"ok": True}
        assert read_json(d.directory / "transaction.json")["status"] == "installed"
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=10)


def test_publisher_includes_only_tracked_program_files_and_prebuilt_frontend(distribution, monkeypatch):
    from scripts.release import build, verify_package
    d = distribution
    monkeypatch.setenv("RELEASE_SIGNING_KEY", d.private)
    required = ["classcue/updates/center.py", "classcue/updates/install.py", "classcue/updates/version.py", "classcue/updates/security.py",
                "api/updates.py", "scripts/app_update_worker.py"]
    for name in required:
        target = d.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# fixture source", encoding="utf-8")
    subprocess.run(["git", "init", str(d.root)], check=True, capture_output=True)
    manifest_files = [name for name in d.old["files"] if not name.startswith("frontend/dist/")]
    manifest_files += required
    (d.root / "release_manifest.toml").write_text(
        "schema = 1\nfiles = " + json.dumps(manifest_files), encoding="utf-8",
    )
    excluded = [
        "Agent.md", "docs/internal-notes.md", "docs/screenshots/review.webp",
        "scripts/benchmark_private.py", "scripts/build_desktop_icon.py", "scripts/release.py",
        "tests/fixture.py", "experiments/private-run/report.md", "internal_helper.py",
    ]
    for name in excluded:
        target = d.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("PRIVATE_DEVELOPMENT_ONLY", encoding="utf-8")
    subprocess.run(["git", "add", "--", *d.old["files"], *required, *excluded, "release_manifest.toml"],
                   cwd=d.root, check=True, capture_output=True)
    (d.root / "credentials.py").write_text("PRIVATE_UNTRACKED_VALUE")
    write_json(d.root / "data/settings.json", {"private": "USER_DATA"})
    uninstaller = d.directory / "Uninstall.exe"
    uninstaller.write_bytes(b"MZfixture")
    package = build(d.root, d.directory / "dist", uninstaller=uninstaller)
    payload = verify_package(d.root, package)
    assert "frontend/dist/index.html" in payload["files"]
    with zipfile.ZipFile(package) as archive:
        assert "credentials.py" not in archive.namelist()
        assert not any(name.startswith((".runtime/", "data/", ".git/")) for name in archive.namelist())
        assert MARKER in archive.namelist()
        assert not set(excluded) & set(archive.namelist())
        assert "release_manifest.toml" not in archive.namelist()


def test_successful_api_start_acknowledges_matching_portable_install(distribution, monkeypatch):
    import api.main as api_main
    d = distribution
    monkeypatch.setattr(api_main, "DIRECTORY_PROJECT_ROOT", d.root)
    monkeypatch.setattr(api_main, "load_data_root", lambda: d.root / "data")
    monkeypatch.setattr(UpdateCenter, "start_background", lambda self: None)
    write_json(d.directory / "transaction.json", {"status": "installed", "version": VERSION})
    with TestClient(api_main.create_app(), base_url="http://127.0.0.1:8765") as client:
        assert client.get("/api/health").json()["version"] == VERSION
        assert read_json(d.directory / "transaction.json")["status"] == "completed"


def test_uninstaller_zip_is_accepted_by_actual_v033_updater_and_retains_data(distribution, tmp_path):
    # Use the published implementation unchanged, isolated from current imports.
    import tarfile
    import hashlib
    import sys
    from scripts.release import UNINSTALL_ARTIFACT
    legacy = "c39bd54e3400af6d7a3a863097041c4c55a205ac"  # published v0.3.3 commit
    repo = Path(__file__).resolve().parents[1]
    material = subprocess.run(["git","archive",legacy,"classcue","pyproject.toml"],cwd=repo,capture_output=True)
    if material.returncode != 0 and __import__("os").environ.get("GITHUB_ACTIONS") == "true":
        subprocess.run(["git","fetch","--no-tags","--depth=1","origin",legacy],cwd=repo,check=True,timeout=60)
        material = subprocess.run(["git","archive",legacy,"classcue","pyproject.toml"],cwd=repo,capture_output=True)
    if material.returncode != 0:
        pytest.fail("Missing v0.3.3 archive: git fetch --depth=1 origin " + legacy)
    source = tmp_path / "legacy-src"
    with tarfile.open(fileobj=io.BytesIO(material.stdout)) as archive:
        archive.extractall(source, filter="data")
    d=distribution
    known = d.center.package_path(d.payload["release"])
    with zipfile.ZipFile(known) as archive:
        program={name:archive.read(name) for name in d.new["files"]}
    program[UNINSTALL_ARTIFACT]=b"MZ frozen uninstall fixture"
    for metadata in ("pyproject.toml","uv.lock"):
        old=d.root/metadata
        old.write_bytes(old.read_bytes().replace(VERSION.encode(),b"0.3.3"))
        d.old["files"][metadata]=digest(old)
    d.old["version"]="0.3.3"
    write_json(d.root/MARKER,sign(d.old,d.private))
    d.new["files"]={name:hashlib.sha256(data).hexdigest() for name,data in program.items()}
    course=d.root/"data/library/only-copy.mp4"
    course.parent.mkdir(parents=True)
    course.write_bytes(b"course must not be removed by automatic update")
    configuration=d.root/"data/settings.json"
    configuration.write_text("{}",encoding="utf-8")
    local_model=d.root/"models/private-model.bin"
    local_model.parent.mkdir()
    local_model.write_bytes(b"keep")
    database=course.parent/"project.db"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE proof(keep)")
    with zipfile.ZipFile(known,"w") as archive:
        for name,data in program.items():
            archive.writestr(name,data)
        archive.writestr(MARKER,canonical(sign(d.new,d.private)))
    release=d.payload["release"]
    release.update(size=known.stat().st_size,sha256=digest(known))
    known.rename(d.center.package_path(release))
    plan={"id":uuid4().hex,"release":release,"version":release["version"],"repository":d.cfg["repository"],
          "feed":sign(d.payload,d.private),"database_path":str(database)}
    subprocess.run([sys.executable,"-c",'''
import json
from pathlib import Path
import sys
from classcue.updates.install import stage, apply
from classcue.updates.security import managed_name
assert managed_name("scripts/Uninstall.exe") == "scripts/Uninstall.exe"
try:
    managed_name("Uninstall.exe")
except ValueError:
    pass
else:
    raise AssertionError("Legacy gate unexpectedly accepts a root binary")
root, plan = Path(sys.argv[1]), json.loads(sys.argv[2])
staged, old, new = stage(root, plan)
apply(root, plan, staged, old, new)
''',str(d.root),json.dumps(plan)],cwd=source,check=True,timeout=45)
    assert (d.root/UNINSTALL_ARTIFACT).read_bytes()==program[UNINSTALL_ARTIFACT]
    assert course.is_file() and configuration.is_file() and database.is_file() and local_model.is_file()
