"""Exercise the desktop bridge against an actual loopback API; only the OS dialog/Explorer are mocked."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import os
import socket
import sys
from threading import Event, Thread
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
import uvicorn
from fastapi.testclient import TestClient

import api.main as main
from classcue.storage import app_storage, application_data_migration as migration, study_exports as ownership
from classcue.video_store import VideoStore

from classcue.desktop import runtime, windows, study_export, bundle_format
from classcue.device_exchange.share import decode_package
from scripts.desktop_app import NativeAPI
from tests.test_study_bundles import URL, add


@pytest.fixture
def launch(monkeypatch):
    monkeypatch.delenv("CLASSROOM_DATA_ROOT", raising=False)
    @contextmanager
    def open_host(project, store, folder, video):
        monkeypatch.setattr(main, "DIRECTORY_PROJECT_ROOT", project)
        app = main.create_app(store)
        client = TestClient(app)
        scope = {"library_id": client.get("/api/health").json()["library_id"], "folder_id": folder}
        services = runtime.Services(project)
        data = Path(store.path).parent
        posts = []
        async def observed(asgi_scope, receive, send):
            if asgi_scope["type"] == "http" and asgi_scope["method"] == "POST":
                posts.append(asgi_scope["path"])
            await app(asgi_scope, receive, send)
        server = uvicorn.Server(uvicorn.Config(observed, lifespan="off", log_level="error", access_log=False))
        with socket.create_server(("127.0.0.1", 0)) as listener:
            services.origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
            thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                deadline = monotonic() + 8
                while not server.started and monotonic() < deadline:
                    sleep(.01)
                assert server.started
                runtime.atomic_json(project / ".runtime/frontend_state.json", client.get("/api/health").json())
                lifecycle = SimpleNamespace(services=services, ready=True, starting=False, exiting=False)
                window = SimpleNamespace(get_current_url=Mock(return_value=services.origin + "/settings"),
                                         create_file_dialog=Mock(return_value=None))
                ui = SimpleNamespace(window=window, boot_origin="about:blank")
                monkeypatch.setitem(sys.modules, "webview", SimpleNamespace(FileDialog=SimpleNamespace(FOLDER=123)))
                explorer = Mock()
                monkeypatch.setattr(os, "startfile", explorer, raising=False)
                yield SimpleNamespace(api=NativeAPI(lifecycle, ui), lifecycle=lifecycle, ui=ui, explorer=explorer,
                                      default=data / "exports", project=project, client=client, scope=scope, store=store,
                                      posts=posts, video=video, data=data, folder=folder)
            finally:
                server.should_exit = True
                thread.join(8)
                client.close()
                app.state.jobs.shutdown(wait=True)
            assert not thread.is_alive()
    return open_host


def seed(project):
    root = app_storage.load_data_root(project=project)
    store = VideoStore(root / "project.db")
    folder = store.create_folder("课程")
    video = add(store, root, folder, "课程.mp4", b"classroom-fixture", ready=True)
    return store, folder, video


@pytest.fixture
def desktop(tmp_path, launch):
    project = tmp_path / "ClassCue"
    with launch(project, *seed(project)) as d:
        yield d


def pick(d, directory):
    d.ui.window.create_file_dialog.return_value = [str(directory)]
    return d.api.choose_study_export_directory()


def spec(d, kind, stem="课程", allow=False):
    result = {"kind": kind, "request_id": uuid4().hex, "filename_stem": stem, "library_id": d.scope["library_id"]}
    if kind == "single":
        plan = d.client.get(f"/api/videos/{d.video}/study-share/preview", params={"library_id": d.scope["library_id"]}).json()
        return {**result, "video_id": d.video, "snapshot_id": plan["snapshot_id"], "allow_omitting_questions": allow}
    plan = d.client.post(URL + "export/preview", json=d.scope).json()
    return {**result, "folder_id": d.scope["folder_id"], "plan_hash": plan["plan_hash"], "allow_partial": allow}


def test_picker_default_cancel_persistence_reset_and_actual_receipts(desktop, tmp_path):
    d = desktop
    default = {"directory": str(d.default), "is_default": True}
    assert d.api.get_study_export_directory() == default
    assert d.api.choose_study_export_directory() == {**default, "cancelled": True}
    d.ui.window.create_file_dialog.assert_called_with(123, directory=str(d.default.parent))
    assert not d.default.exists()
    dest = tmp_path / "筛选后的学习包"; dest.mkdir()
    custom = {"directory": str(dest), "is_default": False}
    windows.save_close_behavior(d.project, "background")
    assert pick(d, dest) == custom
    d.api = NativeAPI(d.lifecycle, d.ui)  # New window host; prefs are not cached in JS or Python.
    assert d.api.get_study_export_directory() == custom
    d.ui.window.create_file_dialog.return_value = None
    assert d.api.choose_study_export_directory() == {**custom, "cancelled": True}
    d.ui.window.create_file_dialog.reset_mock()
    single = d.api.save_study_export(spec(d, "single", "CON.附题"))
    bundle = d.api.save_study_export(spec(d, "folder", "..\\目录/专题:*?"))
    one, many = Path(single["path"]), Path(bundle["path"])
    assert one == dest / "_CON.附题.studyshare"
    assert many.parent == dest and many.suffix == ".studybundle" and "/" not in many.name
    assert decode_package(one.read_bytes()).subtitles[0].text == "这是公开教学示例"
    assert decode_package(bundle_format.read_file(many.read_bytes())[0].raw).markers[0].title == "重点"
    assert d.posts == [f"/api/videos/{d.video}/study-share", URL + "export/download"]
    assert d.api.reset_study_export_directory() == default
    assert windows.preferences(d.project)["close_behavior"] == "background"
    assert NativeAPI(d.lifecycle, d.ui).get_study_export_directory() == default
    for saved in single, bundle:
        assert saved["receipt"] != saved["path"] and str(dest) not in saved["receipt"]
        assert d.api.open_study_export_folder(saved["receipt"]) == {"ok": True}
        d.explorer.assert_called_with(str(dest), "explore")
    d.ui.window.create_file_dialog.assert_not_called()
    dest.rename(tmp_path / "已移动"); dest.mkdir()
    with pytest.raises((ValueError, RuntimeError)):
        d.api.open_study_export_folder(single["receipt"])
    assert d.explorer.call_count == 2


def test_no_clobber_even_on_concurrent_same_name_or_repeated_request(desktop):
    d = desktop
    d.default.mkdir()
    occupied = d.default / "第一讲.studyshare"
    occupied.write_bytes(b"personal")
    inputs = [spec(d, "single", "第一讲") for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        output = list(pool.map(d.api.save_study_export, inputs))
    files = sorted(Path(s["path"]).name for s in output)
    assert files == ["第一讲 (2).studyshare", "第一讲 (3).studyshare"]
    assert occupied.read_bytes() == b"personal"
    assert {p.name for p in d.default.iterdir()} == {occupied.name, *files}
    with pytest.raises(RuntimeError, match="不会重复保存"):
        d.api.save_study_export(inputs[0])
    assert d.api.cancel_study_export(inputs[0]["request_id"]) == {"cancelled": False}
    assert set(d.posts) == {f"/api/videos/{d.video}/study-share"} and len(d.posts) == 2


def test_stale_snapshots_and_missing_omission_consent_are_reported(desktop):
    d = desktop
    add(d.store, d.data, d.folder, "第二讲.mp4", b"ordinary-video-2", ready=True)
    old = [spec(d, k, allow=True) for k in ("single", "folder")]
    marker = d.store.list_markers(d.video)[0]["id"]
    assert d.client.put(f"/api/markers/{marker}/question", json={"text": "留在本机的附题"}).status_code == 200
    for item in old:
        with pytest.raises(RuntimeError, match="预检"):
            d.api.save_study_export(item)
    for kind in ("single", "folder"):
        with pytest.raises(RuntimeError, match="导出|同意|确认|选择"):
            d.api.save_study_export(spec(d, kind))
    assert not d.default.exists()
    saved = [Path(d.api.save_study_export(spec(d, kind, allow=True))["path"]) for kind in ("single", "folder")]
    assert len(decode_package(saved[0].read_bytes()).markers) == 1
    assert [row.status for row in bundle_format.read_file(saved[1].read_bytes())] == ["omitted", "available"]
    assert all("留在本机的附题" not in p.read_text(encoding="utf-8") for p in saved)


def test_cancel_before_registration_and_while_the_real_folder_scan_runs(desktop, monkeypatch):
    d = desktop
    early = spec(d, "single")
    assert d.api.cancel_study_export(early["request_id"])["cancelled"]
    assert d.api.cancel_study_export(early["request_id"])["cancelled"]
    with pytest.raises(RuntimeError, match="取消"):
        d.api.save_study_export(early)
    item = spec(d, "folder")
    entered, release = Event(), Event()
    original = d.store.file_hash
    def slow(path):
        entered.set()
        assert release.wait(8)
        return original(path)
    monkeypatch.setattr(d.store, "file_hash", slow)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(d.api.save_study_export, item)
        try:
            assert entered.wait(5)
            assert not d.default.exists()
            assert d.api.cancel_study_export(item["request_id"]) == {"cancelled": True}
            assert URL + "cancel" in d.posts
        finally:
            release.set()
        with pytest.raises(RuntimeError, match="取消"):
            future.result(8)
    assert d.api.cancel_study_export(item["request_id"]) == {"cancelled": True}
    assert not d.default.exists()


def test_committing_wins_late_cancel_with_one_complete_file(desktop, monkeypatch):
    d, entered, release = desktop, Event(), Event()
    original = study_export._publish
    def hold(*args):
        entered.set()
        assert release.wait(6)
        return original(*args)
    monkeypatch.setattr(study_export, "_publish", hold)
    item = spec(d, "single")
    with ThreadPoolExecutor(2) as pool:
        save = pool.submit(d.api.save_study_export, item)
        try:
            assert entered.wait(5)
            cancel = pool.submit(d.api.cancel_study_export, item["request_id"])
        finally:
            release.set()
        assert cancel.result(7) == {"cancelled": False}
        result = save.result(7)
    assert len(list(d.default.iterdir())) == 1 and decode_package(Path(result["path"]).read_bytes()).version == 1


def test_missing_unwritable_and_out_of_space_never_fall_back_or_leave_partial(desktop, tmp_path, monkeypatch):
    d = desktop
    custom = tmp_path / "external"; custom.mkdir()
    pick(d, custom)
    custom.rmdir()
    with pytest.raises(RuntimeError, match="不在原位置"):
        d.api.save_study_export(spec(d, "single"))
    assert not d.default.exists() and not custom.exists()
    custom.mkdir()
    previously = custom / "课程.studyshare"; previously.write_bytes(b"previous")
    other_part = custom / ".classcue-not-ours.part"; other_part.write_bytes(b"private")
    def full(_): raise OSError("disk full")
    monkeypatch.setattr(study_export.os, "fsync", full)
    with pytest.raises(RuntimeError, match="空间.*权限"):
        d.api.save_study_export(spec(d, "single"))
    assert set(custom.iterdir()) == {previously, other_part}
    assert previously.read_bytes() == b"previous" and other_part.read_bytes() == b"private"
    unwritable = tmp_path / "readonly"; unwritable.mkdir()
    def denied(*args, **kwargs): raise PermissionError("no write permission")
    monkeypatch.setattr(study_export, "TemporaryFile", denied)
    with pytest.raises(RuntimeError, match="写入权限"):
        pick(d, unwritable)
    assert d.api.get_study_export_directory()["directory"] == str(custom)


def test_disconnected_migrated_config_is_not_a_first_run_or_download_fallback(desktop, tmp_path):
    d = desktop
    mounted = tmp_path / "migrated"; (mounted / "config").mkdir(parents=True)
    locator = d.project / "data/asr_storage.json"; locator.parent.mkdir(exist_ok=True)
    locator.write_text(json.dumps({"application_data_root": str(mounted)}), encoding="utf-8")
    chosen = tmp_path / "personal"; chosen.mkdir()
    custom = pick(d, chosen)
    assert json.loads((mounted / "config/desktop_settings.json").read_bytes())["study_export_directory"] == str(chosen)
    item = spec(d, "single")
    unplugged = tmp_path / "off"; mounted.rename(unplugged)
    d.api = NativeAPI(d.lifecycle, d.ui)
    for method, args in ((d.api.get_study_export_directory, ()), (d.api.save_study_export, (item,)),
                         (d.api.reset_study_export_directory, ()), (d.api.choose_study_export_directory, ())):
        with pytest.raises(RuntimeError, match="已迁移的应用配置目录"):
            method(*args)
    assert not mounted.exists() and not d.default.exists() and not list(chosen.iterdir())
    assert not d.posts
    unplugged.rename(mounted)
    assert d.api.get_study_export_directory() == custom


def test_rejects_install_directory_invalid_handles_and_untrusted_pages(desktop, tmp_path):
    d = desktop
    with pytest.raises(ValueError, match="专用的 exports"):
        pick(d, d.project)
    assert d.api.get_study_export_directory()["is_default"]
    for bogus in (str(tmp_path), "file:///tmp", "https://example.invalid", None):
        with pytest.raises(ValueError, match="凭据"):
            d.api.open_study_export_folder(bogus)
    item = spec(d, "single")
    with pytest.raises(ValueError):
        d.api.save_study_export({**item, "destination": str(tmp_path)})
    with pytest.raises(RuntimeError, match="视频库"):
        d.api.save_study_export({**item, "library_id": "another"})
    for wrong in ("https://example.invalid/", "about:blank", "file:///other.html"):
        d.ui.window.get_current_url.return_value = wrong
        for method, args in ((d.api.get_study_export_directory, ()), (d.api.choose_study_export_directory, ()),
                             (d.api.reset_study_export_directory, ()), (d.api.save_study_export, (item,)),
                             (d.api.open_study_export_folder, ("x",)), (d.api.cancel_study_export, (item["request_id"],))):
            with pytest.raises(PermissionError):
                method(*args)
    d.explorer.assert_not_called()
    assert not d.default.exists()
    # Ordinary renderer/API clients have byte downloads only, not path-saving/picker/Explorer routes.
    routes = set(d.client.get("/openapi.json").json()["paths"])
    assert not any("study-export-directory" in p or "study-export-folder" in p or "save-study-export" in p for p in routes)
    payload = {"snapshot_id": item["snapshot_id"], "library_id": item["library_id"], "destination": str(tmp_path)}
    assert d.client.post(f"/api/videos/{d.video}/study-share", json=payload).status_code == 422


def test_filename_boundaries():
    for raw in ("AUX.any", "LPT².foo", "CONIN$", "NUL .abc", "COM1"):
        assert study_export._stem(raw).startswith("_")
    for raw in ("..", "\0", " . ", "相" * 150, "📷" * 150, r"../../secrets\A:stream", "\ud800name"):
        name = study_export._stem(raw)
        assert name and len(name.encode()) <= 201 and Path(name).name == name
        assert all(c not in name for c in r'\/:*?"<>|') and not name.endswith((" ", "."))


def test_never_unlink_a_replacement_at_the_old_temporary_name(tmp_path):
    with study_export._pinned(tmp_path) as fd:
        with study_export._staging(tmp_path, fd) as stage:
            stage.output.write(b"our partial")
            stage.output.close()
            path = tmp_path / stage.name
            path.rename(tmp_path / "held")
            path.write_bytes(b"not ours")
            with pytest.raises(RuntimeError, match="已变化"):
                study_export._publish(tmp_path, fd, stage.name, stage.identity, "课程", ".studyshare")
        assert path.read_bytes() == b"not ours"
    assert not (tmp_path / "课程.studyshare").exists()


def test_committed_receipt_survives_temp_cleanup_failure(desktop, monkeypatch):
    d = desktop
    fail_cleanup = Mock(side_effect=PermissionError("simulated drive disconnected at cleanup"))
    item = spec(d, "single")
    monkeypatch.setattr(study_export, "_discard_temp", fail_cleanup)
    saved = d.api.save_study_export(item)
    if os.name == "nt":
        fail_cleanup.assert_not_called()  # The successful rename already removed the old name.
    else:
        fail_cleanup.assert_called_once()  # A non-removable temp alias must not invalidate the final package.
    assert decode_package(Path(saved["path"]).read_bytes()).version == 1
    assert d.api.cancel_study_export(item["request_id"]) == {"cancelled": False}
    assert d.api.open_study_export_folder(saved["receipt"]) == {"ok": True}
    with pytest.raises(RuntimeError, match="不会重复保存"):
        d.api.save_study_export(item)
    assert list(d.default.glob("*.studyshare")) == [Path(saved["path"])]


def test_completed_file_survives_failure_releasing_directory_resources(desktop, monkeypatch):
    d = desktop
    original = study_export._pinned
    @contextmanager
    def unplug_at_release(directory):
        with original(directory) as fd:
            yield fd
        raise OSError("simulated late removable-drive error")
    with monkeypatch.context() as patch:
        patch.setattr(study_export, "_pinned", unplug_at_release)
        saved = d.api.save_study_export(spec(d, "folder"))
    assert d.api.open_study_export_folder(saved["receipt"]) == {"ok": True}
    assert list(d.default.iterdir()) == [Path(saved["path"])]
    assert bundle_format.read_file(Path(saved["path"]).read_bytes())[0].status == "available"


@pytest.mark.skipif(os.name != "nt", reason="Windows NT exclusive publication / directory-handle semantics")
def test_windows_active_library_default_to_native_unique_saves(desktop, tmp_path):
    d = desktop
    assert d.default == d.project / "data/library/exports"
    assert d.api.get_study_export_directory() == {"directory": str(d.default), "is_default": True}
    assert not d.default.exists()
    for leaf in ("课程.studyshare", "课程 (2).studyshare"):
        saved = d.api.save_study_export(spec(d, "single"))
        assert Path(saved["path"]) == d.default / leaf
        assert decode_package(Path(saved["path"]).read_bytes()).version == 1
    with study_export._pinned(d.default):
        with pytest.raises(OSError):
            d.default.rename(tmp_path / "moved")
    d.default.rename(tmp_path / "free")


def test_real_application_migration_keeps_old_files_and_explicit_preferences(tmp_path, launch):
    project = tmp_path / "ClassCue"
    store, folder, video = seed(project)
    chosen = tmp_path / "chosen"; chosen.mkdir()
    with launch(project, store, folder, video) as first:
        original = Path(first.api.save_study_export(spec(first, "single"))["path"])
        assert original.parent == project / "data/library/exports"
        old_bytes = original.read_bytes()
        assert pick(first, chosen)["is_default"] is False
    # Real stopped-server SQLite backup, configuration copy and atomic activation.
    dest, db = tmp_path / "relocated-data", Path(store.path)
    plan = migration.plan(project, db, str(dest))
    migration.schedule(project, db, str(dest), plan["plan_id"])
    new_root = migration.apply_pending(project, db)
    assert new_root == dest / "library" == app_storage.load_data_root(project=project)
    with launch(project, VideoStore(new_root / "project.db"), folder, video) as second:
        assert second.api.get_study_export_directory() == {"directory": str(chosen), "is_default": False}
        custom = Path(second.api.save_study_export(spec(second, "folder"))["path"])
        assert custom.parent == chosen
        assert second.api.reset_study_export_directory() == {"directory": str(new_root / "exports"), "is_default": True}
        assert not (new_root / "exports").exists()
        new = Path(second.api.save_study_export(spec(second, "single"))["path"])
        assert new == new_root / "exports/课程.studyshare"
        assert original.read_bytes() == old_bytes and list(original.parent.iterdir()) == [original]
        pending = spec(second, "single")
    dest.rename(tmp_path / "offline")
    with pytest.raises(RuntimeError, match="已迁移|数据目录"):
        second.api.save_study_export(pending)
    assert not dest.exists() and original.read_bytes() == old_bytes


def test_explicit_override_requires_live_db_and_never_creates_a_missing_mount(desktop, tmp_path, monkeypatch):
    d = desktop
    pending = spec(d, "single")
    missing = tmp_path / "offline-disk" / "library"
    monkeypatch.setenv("CLASSROOM_DATA_ROOT", str(missing))
    assert app_storage.load_data_root(project=d.project) == missing
    for method, args in ((d.api.get_study_export_directory, ()), (d.api.save_study_export, (pending,)),
                         (d.api.reset_study_export_directory, ())):
        with pytest.raises(RuntimeError, match="数据目录或数据库不在原位置"):
            method(*args)
    assert not missing.parent.exists() and not d.default.exists() and not d.posts
    other = tmp_path / "other"
    VideoStore(other / "project.db")
    monkeypatch.setenv("CLASSROOM_DATA_ROOT", str(other))
    with pytest.raises(RuntimeError, match="活动视频库不一致"):
        d.api.save_study_export(spec(d, "single"))
    assert not (other / "exports").exists() and not d.default.exists()


def test_only_default_mode_has_ownership_and_never_adopts_preexisting_files(desktop, tmp_path, monkeypatch):
    from hashlib import sha256
    d = desktop
    recorded = Mock(wraps=ownership.record_default_export)
    made = Mock(wraps=ownership.record_default_directory)
    monkeypatch.setattr(ownership, "record_default_export", recorded)
    monkeypatch.setattr(ownership, "record_default_directory", made)
    d.default.mkdir()
    foreign = d.default / "课程.studyshare"; foreign.write_bytes(b"mine")
    path = Path(d.api.save_study_export(spec(d, "single"))["path"])
    assert path.name == "课程 (2).studyshare"
    args, kw = recorded.call_args
    assert args == (d.project, path) and kw["sha256"] == sha256(path.read_bytes()).hexdigest()
    assert kw["size"] == path.stat().st_size and os.path.samestat(kw["file_stat"], path.stat())
    made.assert_not_called()
    recorded.reset_mock()
    assert pick(d, d.default) == {"directory": str(d.default), "is_default": False}
    explicit = Path(d.api.save_study_export(spec(d, "single"))["path"])
    assert explicit.name == "课程 (3).studyshare"
    personal = tmp_path / "personal"; personal.mkdir()
    pick(d, personal)
    assert Path(d.api.save_study_export(spec(d, "folder"))["path"]).parent == personal
    for excluded in (d.project, d.data):
        with pytest.raises(ValueError, match="专用的 exports"):
            pick(d, excluded)
    assert recorded.call_count == made.call_count == 0 and foreign.read_bytes() == b"mine"


def test_directory_created_once_and_ledger_failure_never_misreports_saved(desktop, monkeypatch):
    d = desktop
    made = Mock(wraps=ownership.record_default_directory)
    monkeypatch.setattr(ownership, "record_default_directory", made)
    monkeypatch.setattr(ownership, "record_default_export", Mock(side_effect=OSError("proof volume full")))
    saved = d.api.save_study_export(spec(d, "single"))
    assert d.api.open_study_export_folder(saved["receipt"]) == {"ok": True}
    assert decode_package(Path(saved["path"]).read_bytes()).version == 1
    assert d.api.save_study_export(spec(d, "folder"))["path"].endswith(".studybundle")
    assert made.call_count == 1 and made.call_args.args == (d.project, d.default)
    assert os.path.samestat(made.call_args.kwargs["directory_stat"], d.default.stat())


@pytest.mark.parametrize("change", ["active-library", "page"])
def test_drift_during_backend_generation_does_not_create_or_claim_a_new_directory(desktop, tmp_path, monkeypatch, change):
    d = desktop
    pending = spec(d, "single")
    other = tmp_path / "other"
    VideoStore(other / "project.db")
    package = study_export._package
    @contextmanager
    def changed(*args):
        with package(*args) as blocks:
            if change == "active-library":
                monkeypatch.setenv("CLASSROOM_DATA_ROOT", str(other))
            else:
                d.ui.window.get_current_url.return_value = "about:blank"
            yield blocks
    monkeypatch.setattr(study_export, "_package", changed)
    with pytest.raises((PermissionError, RuntimeError)):
        d.api.save_study_export(pending)
    assert not d.default.exists() and not (other / "exports").exists()
    assert not (d.project / ownership.LEDGER).exists()


def test_default_leaf_rejects_directory_links_and_does_not_write_through(desktop, tmp_path):
    import subprocess
    d = desktop
    elsewhere = tmp_path / "private"; elsewhere.mkdir()
    if os.name == "nt":
        subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(d.default), str(elsewhere)],
                       check=True, capture_output=True)
    else:
        d.default.symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(ValueError):
        d.api.save_study_export(spec(d, "single"))
    assert not list(elsewhere.iterdir()) and not (d.project / ownership.LEDGER).exists()
