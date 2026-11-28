# 视频库后端回归测试：覆盖入库、上传、改名、去重、文件保护及存储目录设置。
# 阅读顺序：library 准备隔离环境，test_ 开头的函数发起操作，assert 声明必须满足的结果。
#
# 覆盖边界：
# - SQLite、临时磁盘文件、API 路由及指定的线程/异步流程会真实执行。
# - TestClient 在当前 Python 进程内调用 API，不启动独立 HTTP 服务或浏览器。
# - .mp4 文件只有合成字节，视频时长被替换；这里不验证视频解码、播放或 ASR/AI 效果。
# - tests/conftest.py 默认替换 Windows Shell 回收动作；这里主要检查暂存、登记与撤销，
#   真实系统回收站传输由 tests/test_windows_recycle.py 单独覆盖。
# - monkeypatch 和 SQLite 触发器用于主动制造故障，检查源文件保护、清理及恢复规则。
# - parametrize 会让同一测试按不同参数分别执行；一个函数可以对应多个测试用例。

from pathlib import Path
from contextlib import contextmanager
from types import SimpleNamespace
import asyncio
import json
from threading import Event

from fastapi.testclient import TestClient
import pytest

import api.main as api_main
from classcue.core import TranscriptSegment
import classcue.video_import.managed_library as video_library
import classcue.video_processing.pipeline as video_pipeline
from classcue.video_import.managed_library import register_managed_video, video_filename
from classcue.video_store import VideoStore


# 每个使用 library 参数的测试都获得独立环境，避免复用个人视频库或其他测试的数据。
@pytest.fixture
def library(tmp_path, monkeypatch):
    # 固定时长为 1 秒，跳过真实媒体探测；monkeypatch 会在测试结束后恢复被替换的函数。
    monkeypatch.setattr(video_pipeline, "video_duration_ms", lambda _: 1000)
    monkeypatch.setattr(api_main, "DIRECTORY_PROJECT_ROOT", tmp_path / "application")
    # 数据库和来源文件都放在 pytest 提供的临时目录；扩展名不代表这是真实可播放视频。
    store = VideoStore(tmp_path / "workspace" / "project.db")
    source = tmp_path / "downloads" / "lesson.mp4"
    source.parent.mkdir()
    source.write_bytes(b"video fixture")
    root = tmp_path / "workspace" / "videos"
    application = api_main.create_app(store)
    client = TestClient(application)
    # yield 将环境交给测试函数；测试结束后继续执行下方的后台任务清理。
    yield store, source, root, client
    application.state.jobs.shutdown(wait=True)


# 直接调用生产入库函数的辅助入口；需要检查 HTTP 行为的用例则通过 client 请求 API。
def move(library, filename=None):
    store, source, root, _ = library
    return register_managed_video(store, source, root.parent / "temporary_audio", root, filename)


def test_import_clears_redo_only_on_real_change_and_does_not_enter_history(library):
    store, _, _, client = library
    video_id, _, _, _ = move(library)
    client.post("/api/folders", json={"name": "History"}).raise_for_status()
    client.post("/api/library/undo").raise_for_status()
    redo = client.get("/api/library/redo/latest").json()
    assert redo["kind"] == "create_folder"
    duplicate = client.post("/api/videos/upload", params={"filename": "duplicate.mp4"}, content=b"video fixture")
    assert duplicate.json()["video_id"] == video_id
    assert client.get("/api/library/redo/latest").json() == redo

    created = client.post("/api/videos/upload", params={"filename": "new.mp4"}, content=b"another video")
    created.raise_for_status()
    assert client.get("/api/library/redo/latest").json() is None
    assert client.get("/api/library/undo/latest").json() is None
    assert store.get_video(created.json()["video_id"]) is not None


def test_undo_managed_rename_preserves_conflicting_file_and_video_identity(library):
    store, _, _, client = library
    video_id, path, _, _ = move(library)
    client.patch(f"/api/videos/{video_id}/filename", json={"filename": "renamed.mp4"}).raise_for_status()
    renamed = path.with_name("renamed.mp4")
    path.write_bytes(b"unrelated file")
    latest = client.get("/api/library/undo/latest").json()
    assert latest["kind"] == "rename_video"
    assert client.post("/api/library/undo").status_code == 409
    assert client.get("/api/library/undo/latest").json() == latest
    assert path.read_bytes() == b"unrelated file"
    assert renamed.read_bytes() == b"video fixture"
    path.unlink()
    client.post("/api/library/undo").raise_for_status()
    assert store.get_video(video_id)["video_path"] == str(path)
    client.post("/api/library/redo").raise_for_status()
    assert store.get_video(video_id)["video_path"] == str(renamed)


# 移动入库：校验库内路径、文件内容和登记结果，并确认视频读取接口能返回入库后的字节。
def test_import_moves_verified_bytes_and_serves_library_file(library):
    store, source, root, client = library
    set_copy_mode(client, False)
    response = client.post("/api/videos/register", json={"path": str(source), "filename": "chapter"})
    assert response.status_code == 200
    video = response.json()["video"]
    destination = Path(video["video_path"])
    # 成功响应之外，还要确认文件确实归档到视频库，且移动成功后来源文件已经移除。
    assert destination.is_relative_to(root)
    assert destination.name == "chapter.mp4"
    assert destination.read_bytes() == b"video fixture"
    assert not source.exists()
    assert video["display_name"] == "chapter"
    assert video["source_folder"] == str(source.parent)
    assert video["storage_warning"] is None
    # 这里验证 API 的文件读取链路；合成字节不能证明浏览器可以解码播放。
    assert client.get(f'/api/videos/{video["id"]}/stream').content == b"video fixture"
    assert len(store.list_videos()) == 1


# 删除与撤销：检查库文件和数据库记录同步移除、同步恢复；系统回收动作由共享夹具替换。
def test_delete_moves_video_to_recycle_bin_and_undo_restores_it(library):
    store, source, root, client = library
    set_copy_mode(client, False)
    response = client.post("/api/videos/register", json={"path": str(source), "filename": "chapter"})
    video = response.json()["video"]
    managed = Path(video["video_path"])
    assert managed.exists()

    deleted = client.delete(f'/api/videos/{video["id"]}')
    assert deleted.status_code == 200
    assert deleted.json()["message"].startswith("已移入 Windows 回收站")
    assert not managed.exists()
    assert store.list_videos() == []
    assert source.exists() is False

    # 撤销必须恢复原内容和数据库路径，仅返回成功消息还不够。
    restored = client.post("/api/recycle-bin/undo")
    assert restored.status_code == 200
    assert restored.json()["videos"] == 1
    assert managed.exists()
    assert managed.read_bytes() == b"video fixture"
    assert store.get_video(video["id"])["video_path"] == str(managed.resolve())


# 上传入库：模拟上传请求，检查保留客户端来源、文件可读取，以及重复上传复用同一记录。
def test_upload_streams_browser_bytes_into_managed_library_without_deleting_original(library):
    store, source, root, client = library
    response = client.post("/api/videos/upload", params={"filename": "课堂 #1.MP4"}, content=source.read_bytes())
    assert response.status_code == 200, response.text
    video = response.json()["video"]
    destination = Path(video["video_path"])
    assert destination.is_relative_to(root)
    assert destination.name == "课堂 #1.MP4"
    assert destination.read_bytes() == source.read_bytes()
    assert not video["source_folder"]
    assert source.exists()
    assert response.json()["existed"] is False
    assert len(store.list_videos()) == 1
    assert client.get(f'/api/videos/{video["id"]}/stream').content == source.read_bytes()
    # 再次上传相同内容应返回 existed，而不是重复登记一个视频。
    again = client.post("/api/videos/upload", params={"filename": destination.name}, content=source.read_bytes())
    assert again.status_code == 200
    assert again.json()["existed"] is True
    assert len(store.list_videos()) == 1


# 先通过本机路径登记，再上传同一内容：保留原有来源目录信息。
def test_upload_preserves_known_original_folder_for_existing_video(library):
    _, source, _, client = library
    content = source.read_bytes()
    original_folder = str(source.parent)
    assert client.post("/api/videos/register", json={"path": str(source)}).status_code == 200
    response = client.post("/api/videos/upload", params={"filename": "lesson.mp4"}, content=content)
    assert response.status_code == 200, response.text
    assert response.json()["video"]["source_folder"] == original_folder


# 让暂存目录带有 alias/.. 路径别名，检查上传仍能正确归档同一份文件内容。
def test_upload_resolves_server_temporary_directory_alias(library, monkeypatch):
    _, source, _, client = library
    temporary_directory = api_main.TemporaryDirectory

    @contextmanager
    def aliased_directory(**kwargs):
        with temporary_directory(**kwargs) as directory:
            alias = Path(directory) / "alias"
            alias.mkdir()
            yield str(alias / "..")

    monkeypatch.setattr(api_main, "TemporaryDirectory", aliased_directory)
    response = client.post("/api/videos/upload", params={"filename": "lesson.mp4"},
                           content=source.read_bytes())
    assert response.status_code == 200, response.text
    assert Path(response.json()["video"]["video_path"]).read_bytes() == source.read_bytes()


# 非视频扩展名、路径穿越和 Windows 保留名分别执行；拒绝请求后不登记视频、不删除来源。
@pytest.mark.parametrize("filename", ["notes.txt", "../lesson.mp4", r"..\lesson.mp4", "NUL.mp4"])
def test_upload_rejects_unsupported_formats_and_unsafe_names(library, filename):
    store, source, _, client = library
    response = client.post("/api/videos/upload", params={"filename": filename}, content=b"bytes")
    assert response.status_code == 400
    assert store.list_videos() == []
    assert source.exists()


# 真正创建上传暂存目录后拒绝超限/空文件；两类入口都要清理磁盘且允许下一次正常导入。
@pytest.mark.parametrize("controlled", [False, True])
@pytest.mark.parametrize("content", [b"12345", b""], ids=["oversized", "empty"])
def test_upload_enforces_size_limit_and_cleans_up_temporary_file(library, monkeypatch, controlled, content):
    store, source, root, client = library
    created = []
    temporary_directory, mkdtemp = api_main.TemporaryDirectory, api_main.mkdtemp

    def directory(*args, **kwargs):
        result = temporary_directory(*args, **kwargs)
        created.append(Path(result.name))
        return result

    def make_directory(*args, **kwargs):
        result = mkdtemp(*args, **kwargs)
        created.append(Path(result))
        return result

    monkeypatch.setattr(api_main, "TemporaryDirectory", directory)
    monkeypatch.setattr(api_main, "mkdtemp", make_directory)
    maximum = api_main.MAX_VIDEO_BYTES
    monkeypatch.setattr(api_main, "MAX_VIDEO_BYTES", 4)
    params = {"filename": "invalid.mp4"}
    if controlled:
        params["operation_id"] = client.post("/api/videos/imports").json()["id"]
    response = client.post("/api/videos/upload", params=params, content=content)
    assert response.status_code == (413 if content and not controlled else 400)
    assert store.list_videos() == []
    assert created and all(not path.exists() for path in created)
    assert not list(root.glob("classroom-upload-*"))
    assert not list(root.rglob("*.part"))
    assert not list(root.rglob("*.mp4"))
    if controlled:
        status = client.get(f"/api/videos/imports/{params['operation_id']}").json()
        assert status["status"] == "failed"
        assert status["cleanup_errors"] == []
        assert status["remaining_bytes"] == 0
    monkeypatch.setattr(api_main, "MAX_VIDEO_BYTES", maximum)
    params = {"filename": "valid.mp4"}
    if controlled:
        params["operation_id"] = client.post("/api/videos/imports").json()["id"]
    assert client.post("/api/videos/upload", params=params, content=source.read_bytes()).status_code == 200
    assert len(store.list_videos()) == 1
    assert all(not path.exists() for path in created)


# 用替身故意让登记函数报错；API 必须返回错误，并清理曾接收上传内容的临时目录。
def test_upload_cleans_up_when_registration_fails(library, monkeypatch):
    _, _, _, client = library
    paths = []

    def fail(_store, source, *_args, **_kwargs):
        paths.append(Path(source))
        assert Path(source).read_bytes() == b"fixture"
        raise ValueError("fixture registration failure")

    monkeypatch.setattr(api_main, "register_managed_video", fail)
    response = client.post("/api/videos/upload", params={"filename": "lesson.mp4"}, content=b"fixture")
    assert response.status_code == 400
    assert "fixture registration failure" in response.json()["detail"]
    assert len(paths) == 1
    assert not paths[0].parent.exists()


# 上传应在视频库同卷暂存、只计算一次哈希；禁止再次复制视频，完成后清理暂存目录。
def test_upload_stages_on_library_volume_and_publishes_without_copy(library, monkeypatch):
    store, source, root, client = library
    temporary_directory = api_main.TemporaryDirectory
    temporary_paths, hashes = [], []
    original_hash = store.file_hash

    @contextmanager
    def directory(**kwargs):
        assert Path(kwargs["dir"]) == root
        with temporary_directory(**kwargs) as temporary:
            temporary_paths.append(Path(temporary))
            yield temporary

    def file_hash(path):
        hashes.append(Path(path))
        return original_hash(path)

    def unexpected_copy(*_args, **_kwargs):
        raise AssertionError("same-volume upload must not copy the video again")

    monkeypatch.setattr(api_main, "TemporaryDirectory", directory)
    monkeypatch.setattr(store, "file_hash", file_hash)
    monkeypatch.setattr(video_library.shutil, "copyfileobj", unexpected_copy)
    response = client.post("/api/videos/upload", params={"filename": "camera.mp4"}, content=source.read_bytes())
    assert response.status_code == 200, response.text
    assert Path(response.json()["video"]["video_path"]).read_bytes() == source.read_bytes()
    assert len(hashes) == 1
    assert temporary_paths and all(not path.exists() for path in temporary_paths)


# 文件已进入归档流程但数据库登记失败：移除未登记副本和暂存目录，保留原始上传来源。
def test_consumed_upload_failure_removes_unregistered_file(library, monkeypatch):
    store, source, root, client = library

    def fail(*_args, **_kwargs):
        raise ValueError("synthetic registration failure")

    monkeypatch.setattr(store, "create_video", fail)
    response = client.post("/api/videos/upload", params={"filename": "camera.mp4"}, content=source.read_bytes())
    assert response.status_code == 400
    assert source.read_bytes() == b"video fixture"
    assert not list(root.rglob("*.mp4"))
    assert not list(root.glob("classroom-upload-*"))
    assert not store.list_videos()


# 视频已登记、后续副视角关联失败：保留已登记的有效库文件，清理上传暂存目录。
def test_consumed_upload_callback_failure_retains_registered_file(library, monkeypatch):
    store, source, root, client = library
    store.create_video("primary", "primary.mp4", str(source), "", 1000)

    def fail(*_args, **_kwargs):
        raise ValueError("synthetic association failure")

    monkeypatch.setattr(store, "set_secondary_view", fail)
    response = client.post("/api/videos/upload", params={"filename": "camera.mp4", "secondary_for": 1},
                           content=b"synthetic other camera")
    assert response.status_code == 400
    secondary = next(row for row in store.list_videos(include_secondary=True) if row["is_secondary"])
    assert Path(secondary["video_path"]).read_bytes() == b"synthetic other camera"
    assert not list(root.glob("classroom-upload-*"))


# 分别在创建暂存目录、登记视频两个阶段暂停工作线程，再取消等待中的异步请求。
@pytest.mark.parametrize("phase", ["temporary", "register"])
def test_task_cancel_waits_for_video_worker_and_cleans_temporary(library, monkeypatch, phase):
    from starlette.requests import Request

    store, _, root, client = library
    started, release = Event(), Event()
    temporary_directory = api_main.TemporaryDirectory
    original_register = api_main.register_managed_video
    paths = []

    def pause():
        started.set()
        assert release.wait(10)

    @contextmanager
    def temporary(**kwargs):
        with temporary_directory(**kwargs) as directory:
            paths.append(Path(directory))
            if phase == "temporary":
                pause()
            yield directory

    def register(*args, **kwargs):
        if phase == "register":
            pause()
            assert paths[0].is_dir()
        return original_register(*args, **kwargs)

    monkeypatch.setattr(api_main, "TemporaryDirectory", temporary)
    monkeypatch.setattr(api_main, "register_managed_video", register)
    endpoint = next(route.endpoint for route in client.app.routes
                    if getattr(route, "path", None) == "/api/videos/upload")

    async def receive():
        return {"type": "http.request", "body": b"synthetic recording", "more_body": False}

    async def exercise():
        task = asyncio.create_task(endpoint(Request({"type": "http", "method": "POST"}, receive),
                                            filename="camera.mp4", secondary_for=None))
        try:
            assert await asyncio.to_thread(started.wait, 10)
            # 取消不能提前关闭工作线程仍在使用的暂存目录；先等待线程安全结束。
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert paths[0].is_dir()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())
    assert paths and all(not path.exists() for path in paths)
    videos = store.list_videos()
    # 登记阶段已经开始时允许保留已成功入库的文件；取消不保证撤销服务端已完成的操作。
    assert len(videos) == (1 if phase == "register" else 0)
    if videos:
        assert Path(videos[0]["video_path"]).read_bytes() == b"synthetic recording"


# 库内改名应直接改名而非复制：模拟零剩余空间，仍须成功，文件身份不变且只哈希一次。
def test_rename_needs_no_video_copy_space_and_hashes_only_once(library, monkeypatch):
    store, _, root, client = library
    video_id, path, _, _ = move(library)
    original_inode = path.stat().st_ino
    original_hash = store.file_hash
    hashes = []

    def file_hash(source):
        hashes.append(Path(source))
        return original_hash(source)

    def unexpected_copy(*_args, **_kwargs):
        raise AssertionError("rename must not copy")

    monkeypatch.setattr(store, "file_hash", file_hash)
    monkeypatch.setattr(video_library.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    monkeypatch.setattr(video_library.shutil, "copyfileobj", unexpected_copy)
    response = client.patch(f"/api/videos/{video_id}/filename", json={"filename": "renamed.mp4"})
    assert response.status_code == 200, response.text
    renamed = Path(response.json()["video_path"])
    assert renamed.read_bytes() == b"video fixture"
    assert not path.exists()
    assert renamed.stat().st_ino == original_inode
    assert hashes == [path]
    assert len(list(root.rglob("*.mp4"))) == 1


# 用真实 SQLite 触发器阻止文件名更新，检查磁盘改名失败补偿和数据库原记录都完整保留。
def test_rename_database_failure_restores_original_filename(library):
    store, _, root, client = library
    video_id, path, _, _ = move(library)
    before = dict(store.get_video(video_id))
    # 故障注入发生在数据库写入时，用来覆盖磁盘操作已开始、登记无法提交的情况。
    with store.connect() as connection:
        connection.execute("""CREATE TRIGGER reject_file_rename BEFORE UPDATE OF filename ON videos
                              BEGIN SELECT RAISE(ABORT, 'synthetic rename failure'); END""")
    response = client.patch(f"/api/videos/{video_id}/filename", json={"filename": "renamed.mp4"})
    assert response.status_code == 409
    assert "原视频已保留" in response.json()["detail"]
    assert path.read_bytes() == b"video fixture"
    assert dict(store.get_video(video_id)) == before
    assert [entry.name for entry in path.parent.iterdir()] == [path.name]


# 只改变文件名大小写时若数据库拒绝提交，磁盘和数据库都必须恢复原来的大小写。
def test_case_only_rename_database_failure_restores_original_spelling(library):
    store, _, _, client = library
    video_id, path, _, _ = move(library)
    with store.connect() as connection:
        connection.execute("""CREATE TRIGGER reject_case_rename BEFORE UPDATE OF filename ON videos
                              BEGIN SELECT RAISE(ABORT, 'synthetic case rename failure'); END""")
    response = client.patch(f"/api/videos/{video_id}/filename", json={"filename": path.name.upper()})
    assert response.status_code == 409
    assert [entry.name for entry in path.parent.iterdir()] == [path.name]
    assert Path(store.get_video(video_id)["video_path"]).name == path.name


# 手动构造改名日志及各中断阶段，同时覆盖普通改名和仅大小写变化；这里不真实终止进程。
@pytest.mark.parametrize("phase", ["before_move", "case_intermediate", "before_commit", "after_commit"])
@pytest.mark.parametrize("case_only", [False, True])
def test_rename_journal_recovers_interrupted_move_without_losing_recording(library, phase, case_only):
    store, _, _, _ = library
    video_id, source, _, _ = move(library)
    target = source.with_name(source.name.upper() if case_only else "renamed.mp4")
    intermediate = source.with_name(".rename-synthetic.tmp")
    video_library._save_rename_journal(store, {
        "video_id": video_id, "digest": store.get_video(video_id)["content_hash"],
        "source": str(source), "target": str(target), "intermediate": str(intermediate),
    })
    if phase == "case_intermediate":
        source.rename(intermediate)
    elif phase in {"before_commit", "after_commit"}:
        source.rename(intermediate)
        intermediate.rename(target)
        if phase == "after_commit":
            store.update_video_file(video_id, target)
    video_library.recover_managed_rename(store)
    # 数据库提交前恢复原名，提交后保留新名；无论停在哪个阶段都不能丢失文件内容。
    expected = target if phase == "after_commit" else source
    assert [entry.name for entry in source.parent.iterdir()] == [expected.name]
    assert Path(store.get_video(video_id)["video_path"]).read_bytes() == b"video fixture"
    assert not video_library._rename_journal(store).exists()
    video_library.recover_managed_rename(store)


# 恢复时目标名称已被另一份内容占用：保留两份文件和恢复日志，禁止覆盖冲突文件。
def test_rename_recovery_refuses_conflicting_recordings(library):
    store, _, _, _ = library
    video_id, source, _, _ = move(library)
    target = source.with_name("taken.mp4")
    target.write_bytes(b"unrelated recording")
    video_library._save_rename_journal(store, {
        "video_id": video_id, "digest": store.get_video(video_id)["content_hash"],
        "source": str(source), "target": str(target), "intermediate": str(source.with_name(".rename-synthetic.tmp")),
    })
    with pytest.raises(ValueError, match="名称冲突"):
        video_library.recover_managed_rename(store)
    assert source.read_bytes() == b"video fixture"
    assert target.read_bytes() == b"unrelated recording"
    assert video_library._rename_journal(store).exists()


# 构造磁盘已改名但数据库未提交的状态，验证进入 API 启动生命周期时会自动恢复原名。
def test_api_startup_recovers_uncommitted_managed_rename(library):
    store, _, _, _ = library
    video_id, source, _, _ = move(library)
    target = source.with_name("interrupted.mp4")
    video_library._save_rename_journal(store, {
        "video_id": video_id, "digest": store.get_video(video_id)["content_hash"],
        "source": str(source), "target": str(target), "intermediate": str(source.with_name(".rename-synthetic.tmp")),
    })
    source.rename(target)
    with TestClient(api_main.create_app(store)) as client:
        assert source.read_bytes() == b"video fixture"
        assert not target.exists()
        assert not video_library._rename_journal(store).exists()
        assert client.get(f"/api/videos/{video_id}/stream").content == b"video fixture"


# 模拟已完成改名的日志暂时无法删除；后续重导入或删除后，旧日志不能重放并破坏新状态。
@pytest.mark.parametrize("next_operation", ["reimport", "delete"])
def test_completed_journal_cleanup_failure_cannot_replay_later_file_changes(library, monkeypatch, next_operation):
    store, _, root, client = library
    video_id, _, _, _ = move(library)
    unlink = Path.unlink
    journal = video_library._rename_journal(store)

    def fail_journal_unlink(path, *args, **kwargs):
        if path == journal:
            raise PermissionError("synthetic journal scanner lock")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail_journal_unlink)
        renamed = video_library.rename_managed_video(store, video_id, "renamed.mp4", root)
    assert json.loads(journal.read_text(encoding="utf-8")) == {"completed": True}
    if next_operation == "reimport":
        _, final, _, _ = register_managed_video(store, renamed, root.parent / "audio", root, "again.mp4")
    else:
        assert client.delete(f"/api/videos/{video_id}").status_code == 200
        final = None
    with TestClient(api_main.create_app(store)) as restarted:
        assert restarted.get("/api/health").status_code == 200
        assert not journal.exists()
        if final:
            assert final.read_bytes() == b"video fixture"
            assert store.get_video(video_id)["video_path"] == str(final)
        else:
            assert not store.list_videos()


# 恢复日志冲突或损坏时，保留日志和全部文件，阻止继续改名，但健康检查和读取视频仍可用。
@pytest.mark.parametrize("invalid", ["conflict", "malformed"])
def test_unrecoverable_rename_record_keeps_api_available_and_files_untouched(library, invalid):
    store, _, _, _ = library
    video_id, source, _, _ = move(library)
    target = source.with_name("taken.mp4")
    target.write_bytes(b"unrelated recording")
    journal = video_library._rename_journal(store)
    if invalid == "malformed":
        journal.write_text("{", encoding="utf-8")
    else:
        video_library._save_rename_journal(store, {
            "video_id": video_id, "digest": store.get_video(video_id)["content_hash"],
            "source": str(source), "target": str(target),
            "intermediate": str(source.with_name(".rename-synthetic.tmp")),
        })
    before = journal.read_bytes()
    with TestClient(api_main.create_app(store)) as restarted:
        assert restarted.get("/api/health").status_code == 200
        assert restarted.get(f"/api/videos/{video_id}/stream").content == b"video fixture"
        assert restarted.patch(f"/api/videos/{video_id}/filename",
                               json={"filename": "different.mp4"}).status_code == 400
    assert source.read_bytes() == b"video fixture"
    assert target.read_bytes() == b"unrelated recording"
    assert journal.read_bytes() == before


# 改名遇到已有不同内容的目标文件：拒绝操作，保留原视频、目标文件和原数据库记录。
def test_rename_conflict_preserves_existing_target(library):
    store, _, _, client = library
    video_id, path, _, _ = move(library)
    target = path.with_name("taken.mp4")
    target.write_bytes(b"other recording")
    before = dict(store.get_video(video_id))
    response = client.patch(f"/api/videos/{video_id}/filename", json={"filename": target.name})
    assert response.status_code == 400
    assert path.read_bytes() == b"video fixture"
    assert target.read_bytes() == b"other recording"
    assert dict(store.get_video(video_id)) == before


# 来源已预先校验但入库前发生变化：拒绝复用过期校验结果，并保留变化后的来源。
def test_verified_source_changed_before_import_is_rejected(library):
    store, source, root, _ = library
    verified = video_library.hash_video_source(store, source)
    source.write_bytes(b"synthetic changed source")
    with pytest.raises(ValueError, match="校验后发生变化"):
        register_managed_video(store, source, root.parent / "audio", root, _verified_source=verified)
    assert source.read_bytes() == b"synthetic changed source"
    assert not store.list_videos()


# 通过真实设置 API 切换复制/移动规则；enabled=True 表示入库后保留来源文件。
def set_copy_mode(client, enabled=True):
    data = client.get("/api/settings/directories").json()
    payload = {key: data[key] for key in ("asr_storage_root", "audio_cache_dir", "log_dir", "video_library_dir")}
    payload["delete_source_after_import"] = not enabled
    assert client.put("/api/settings/directories", json=payload).status_code == 200


# 复制入库要同时保留来源与库内副本；随后移除来源，库内读取仍应正常。
def test_copy_import_preserves_source_and_library_survives_source_cleanup(library):
    store, source, root, client = library
    set_copy_mode(client)
    response = client.post("/api/videos/register", json={"path": str(source), "filename": "copy"})
    assert response.status_code == 200
    video = response.json()["video"]
    path = Path(video["video_path"])
    assert path.is_relative_to(root)
    assert path.name == "copy.mp4"
    assert source.read_bytes() == path.read_bytes() == b"video fixture"
    assert video["storage_warning"] is None
    assert len(store.list_videos()) == 1
    source.unlink()
    assert client.get(f'/api/videos/{video["id"]}/stream').content == b"video fixture"


# 复制模式下改库内文件名：只替换库内旧路径，保留导入前的来源文件。
def test_rename_in_copy_mode_removes_old_library_filename_but_keeps_original(library):
    _, source, _, client = library
    set_copy_mode(client)
    video = client.post("/api/videos/register", json={"path": str(source)}).json()["video"]
    old_path = Path(video["video_path"])
    response = client.patch(f'/api/videos/{video["id"]}/filename', json={"filename": "renamed"})
    assert response.status_code == 200
    assert Path(response.json()["video_path"]).read_bytes() == b"video fixture"
    assert not old_path.exists()
    assert source.read_bytes() == b"video fixture"


# 从复制切回移动，仅后续入库移除其来源；此前复制导入的来源文件仍保留。
def test_reenabling_move_applies_to_next_import(library):
    _, source, _, client = library
    set_copy_mode(client)
    first = client.post("/api/videos/register", json={"path": str(source)}).json()["video"]
    set_copy_mode(client, enabled=False)
    other = source.with_name("second.mp4")
    other.write_bytes(b"second fixture")
    response = client.post("/api/videos/register", json={"path": str(other)})
    assert response.status_code == 200
    assert not other.exists()
    assert source.read_bytes() == Path(first["video_path"]).read_bytes() == b"video fixture"


# 文件改名只改变文件定位和名称；原字幕、考点跳转调整、文件夹归属及处理状态都要保留。
def test_rename_keeps_transcript_markers_folder_and_adjusted_time(library):
    store, source, root, client = library
    video_id, path, _, _ = move(library)
    store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "exam")])
    folder_id = store.create_folder("chapter")
    store.set_video_folder(video_id, folder_id)
    marker_id = store.add_marker(video_id, 500, 900, "exam", "", "", "", .9, "high_recall")
    store.set_marker_jump_time(marker_id, 100)
    response = client.patch(f"/api/videos/{video_id}/filename", json={"filename": "renamed.mp4"})
    assert response.status_code == 200
    renamed = Path(response.json()["video_path"])
    assert renamed.name == "renamed.mp4"
    assert renamed.read_bytes() == b"video fixture"
    assert not path.exists()
    assert not source.exists()
    assert len(store.get_segments(video_id)) == 1
    assert store.list_markers(video_id)[0]["user_start_ms"] == 100
    assert store.get_video(video_id)["library_folder_id"] == folder_id
    assert store.get_video(video_id)["status"] == "transcribed"
    assert response.json()["display_name"] == "renamed"
    assert response.json()["source_folder"] == str(source.parent)
    assert renamed.is_relative_to(root)


# 再次登记库内同一文件应返回原视频 ID，不移动文件、不增加数据库记录。
def test_reregister_managed_file_is_idempotent(library):
    store, _, _, client = library
    video_id, path, _, _ = move(library)
    response = client.post("/api/videos/register", json={"path": str(path)})
    assert response.status_code == 200
    assert response.json()["existed"]
    assert response.json()["video_id"] == video_id
    assert path.read_bytes() == b"video fixture"
    assert len(store.list_videos()) == 1


# 同名但内容不同的两份视频可以分别入库；独立存储路径不能互相覆盖，原文件名可相同。
def test_different_videos_with_same_filename_do_not_overwrite(library):
    store, source, root, _ = library
    first_id, first, _, _ = move(library)
    source.write_bytes(b"different video")
    second_id, second, _, _ = move(library)
    assert first_id != second_id
    assert first != second
    assert first.name == second.name == "lesson.mp4"
    assert first.read_bytes() == b"video fixture"
    assert second.read_bytes() == b"different video"
    assert len(store.list_videos()) == 2


# 从来源目录重复导入相同内容：复用原视频和库内路径，并保留本次重复来源。
def test_identical_reimport_reuses_record(library):
    store, source, _, _ = library
    video_id, path, _, _ = move(library)
    source.write_bytes(b"video fixture")
    second_id, second, existed, _ = move(library)
    assert second_id == video_id and existed
    assert path == second
    assert len(store.list_videos()) == 1
    assert source.read_bytes() == b"video fixture"


# 逐项检查空名、越界路径、保留名、非法字符和变更媒体扩展名；拒绝时保留来源且不登记。
@pytest.mark.parametrize("name", ["", "../escape", r"..\escape", "CON", "AUX.mp4", "a:b", "movie.mov"])
def test_invalid_names_preserve_source(library, name):
    store, source, _, client = library
    response = client.post("/api/videos/register", json={"path": str(source), "filename": name})
    assert response.status_code in (400, 422)
    assert source.read_bytes() == b"video fixture"
    assert store.list_videos() == []


# 模拟视频库没有剩余空间：开始复制前拒绝入库，保留原文件且不新增记录。
def test_no_free_space_preserves_source(library, monkeypatch):
    store, source, _, _ = library
    monkeypatch.setattr(video_library.shutil, "disk_usage", lambda _: SimpleNamespace(free=0))
    with pytest.raises(ValueError, match="空间不足"):
        move(library)
    assert source.read_bytes() == b"video fixture"
    assert not store.list_videos()


# 故意把副本写成损坏字节，检查完整性校验会拒绝登记并清理副本及 .part 文件。
def test_failed_verification_preserves_source_and_removes_partial(library, monkeypatch):
    store, source, root, _ = library
    monkeypatch.setattr(video_library.shutil, "copyfileobj", lambda _source, output, **_kwargs: output.write(b"broken"))
    with pytest.raises(ValueError, match="校验失败"):
        move(library)
    assert source.read_bytes() == b"video fixture"
    assert not list(root.rglob("*.part"))
    assert not list(root.rglob("*.mp4"))
    assert not store.list_videos()


# 在来源哈希计算后立刻改写来源，检查文件身份变化会阻止继续复制和登记。
def test_source_changing_during_hash_is_rejected_before_copy(library, monkeypatch):
    store, source, root, _ = library
    original_hash = store.file_hash

    def mutate(path):
        digest = original_hash(path)
        source.write_bytes(b"source changed during hash")
        return digest

    monkeypatch.setattr(store, "file_hash", mutate)
    with pytest.raises(ValueError, match="读取期间发生变化"):
        move(library)
    assert source.read_bytes() == b"source changed during hash"
    assert not list(root.rglob("*.mp4"))
    assert not store.list_videos()


# 副本哈希返回前修改 .part 文件，检查校验期间变化同样会被拒绝，并清理未登记副本。
def test_copy_changing_during_verification_is_rejected(library, monkeypatch):
    store, source, root, _ = library
    original_hash = store.file_hash

    def mutate(path):
        digest = original_hash(path)
        if Path(path).suffix == ".part":
            Path(path).write_bytes(b"copy changed after hash")
        return digest

    monkeypatch.setattr(store, "file_hash", mutate)
    with pytest.raises(ValueError, match="副本在校验期间发生变化"):
        move(library)
    assert source.read_bytes() == b"video fixture"
    assert not list(root.rglob("*.mp4"))
    assert not list(root.rglob("*.part"))
    assert not store.list_videos()


# 副本通过初次校验后、正式登记前再被改写：登记入口仍须重新核对文件身份。
def test_copy_changing_before_registration_is_rejected(library, monkeypatch):
    store, source, root, _ = library
    original_register = video_pipeline.register_local_video

    def mutate(store, path, *args, **kwargs):
        Path(path).write_bytes(b"copy changed before registration")
        return original_register(store, path, *args, **kwargs)

    monkeypatch.setattr(video_pipeline, "register_local_video", mutate)
    with pytest.raises(ValueError, match="校验后发生变化"):
        move(library)
    assert source.read_bytes() == b"video fixture"
    assert not list(root.rglob("*.mp4"))
    assert not store.list_videos()


# 库内文件属性未变化时复用已有身份；把哈希函数替换成报错函数，确认此路径不会重读视频。
def test_reimport_of_unchanged_managed_file_does_not_hash(library, monkeypatch):
    store, _, _, _ = library
    video_id, path, _, _ = move(library)

    def unexpected_hash(_path):
        raise AssertionError("unchanged managed file should use its saved identity")

    monkeypatch.setattr(store, "file_hash", unexpected_hash)
    result = register_managed_video(store, path, path.parent / "audio", path.parent.parent)
    assert result[:3] == (video_id, path, True)


# 模拟数据库创建记录失败：保留来源文件，并移除尚未成功登记的库内副本。
def test_failed_db_registration_preserves_source(library, monkeypatch):
    store, source, root, _ = library
    def denied(*_args, **_kwargs):
        raise PermissionError("DB denied")
    monkeypatch.setattr(store, "create_video", denied)
    with pytest.raises(PermissionError, match="DB denied"):
        move(library)
    assert source.read_bytes() == b"video fixture"
    assert not list(root.rglob("*.mp4"))


# 库内副本和登记已成功，但来源文件被占用无法删除：保留两份内容并返回明确警告。
def test_failed_source_deletion_retains_valid_library_and_returns_warning(library, monkeypatch):
    _, source, _, client = library
    set_copy_mode(client, False)
    unlink = Path.unlink
    def denied(path, *args, **kwargs):
        if path == source:
            raise PermissionError("File in use")
        return unlink(path, *args, **kwargs)
    monkeypatch.setattr(Path, "unlink", denied)
    response = client.post("/api/videos/register", json={"path": str(source)})
    assert response.status_code == 200
    video = response.json()["video"]
    assert "无法删除" in video["storage_warning"]
    assert source.read_bytes() == Path(video["video_path"]).read_bytes()


# 在登记更新后改写来源，模拟删除前的竞争；保留新来源，不把它当作旧内容删除。
def test_changed_source_is_not_deleted(library, monkeypatch):
    store, source, _, _ = library
    update = store.update_video_file
    def mutate(*args, **kwargs):
        update(*args, **kwargs)
        source.write_bytes(b"new source")
    monkeypatch.setattr(store, "update_video_file", mutate)
    _, path, _, warning = move(library)
    assert path.read_bytes() == b"video fixture"
    assert source.read_bytes() == b"new source"
    assert "发生变化" in warning


# 即使目标目录按来源哈希命名，已有目标内容不同也必须报错，不能仅凭目录名信任它。
def test_collision_does_not_overwrite_or_delete_source(library):
    store, source, root, _ = library
    target = root / store.file_hash(source) / source.name
    target.parent.mkdir(parents=True)
    target.write_bytes(b"do not overwrite")
    with pytest.raises(ValueError, match="未覆盖"):
        move(library)
    assert target.read_bytes() == b"do not overwrite"
    assert source.read_bytes() == b"video fixture"


# 直接写入运行/资源暂停任务状态，检查导入、上传及该任务视频改名都会被拒绝。
@pytest.mark.parametrize("status", ["running", "resource_paused"])
def test_active_jobs_block_import_and_rename(library, status):
    store, source, _, client = library
    video_id, path, _, _ = move(library)
    source.write_bytes(b"another")
    store.create_job("busy", "video_process", video_id)
    store.update_job("busy", status=status)
    assert client.post("/api/videos/register", json={"path": str(source)}).status_code == 409
    assert client.post("/api/videos/upload", params={"filename": "lesson.mp4"}, content=b"fixture").status_code == 409
    assert client.patch(f"/api/videos/{video_id}/filename", json={"filename": "new"}).status_code == 409
    assert source.read_bytes() == b"another"
    assert path.exists()

# 手动构造单视频、新批处理及旧批处理队列，检查改名锁只保护实际任务成员。
@pytest.mark.parametrize("status", ["queued", "running", "resource_paused"])
@pytest.mark.parametrize("kind", ["single", "batch", "legacy_batch"])
def test_only_task_members_are_locked_for_rename(library, status, kind):
    store, source, root, client = library
    first_id, first_path, _, _ = move(library)
    source.write_bytes(b"unrelated fixture")
    other_id, other_path, _, _ = move(library)
    store.mark_transcribed(other_id, [TranscriptSegment(1, 0, 1000, "saved subtitles")])
    folder = store.create_folder("chapter")
    store.set_video_folder(other_id, folder)
    marker = store.add_marker(other_id, 0, 900, "exam", "", "", "", .9, "medium_recall")
    store.set_marker_jump_time(marker, 300)
    job_type = "video_process" if kind == "single" else "batch_video_process"
    store.create_job("busy", job_type, first_id if kind == "single" else None)
    request = (
        {"kind": "single", "video_id": first_id} if kind == "single" else
        {"kind": "batch", "version": 2, "entries": [{"video_id": first_id, "status": "pending_asr"}]} if kind == "batch" else
        {"kind": "batch", "items": [[first_id, str(first_path)]]}
    )
    store.update_job("busy", status=status, request_json=json.dumps(request))
    videos = {row["id"]: row for row in client.get("/api/videos").json()}
    assert videos[first_id]["file_change_block_reason"]
    assert videos[other_id]["file_change_block_reason"] is None
    assert client.get(f"/api/videos/{first_id}").json()["file_change_block_reason"]
    assert client.patch(f"/api/videos/{first_id}/filename", json={"filename": "blocked"}).status_code == 409
    result = client.patch(f"/api/videos/{other_id}/filename", json={"filename": "allowed"})
    assert result.status_code == 200
    assert result.json()["file_change_block_reason"] is None
    assert Path(result.json()["video_path"]).read_bytes() == b"unrelated fixture"
    assert not other_path.exists()
    assert first_path.read_bytes() == b"video fixture"
    # 无关视频改名后学习数据仍保留，运行中任务的状态与请求快照也不能被改动。
    assert store.get_video(other_id)["library_folder_id"] == folder
    assert store.get_segments(other_id)[0].text == "saved subtitles"
    assert store.list_markers(other_id)[0]["user_start_ms"] == 300
    assert store.get_job("busy")["status"] == status
    assert json.loads(store.get_job("busy")["request_json"]) == request


# 这一例真正提交后台任务，用 Event 固定执行时序；确认无关视频改名不会停止当前任务。
def test_rename_does_not_interrupt_an_actual_running_job(library):
    store, source, _, client = library
    busy_id, busy_path, _, _ = move(library)
    source.write_bytes(b"unrelated video")
    free_id, _, _, _ = move(library)
    started, release = Event(), Event()

    def operation(update, should_cancel):
        started.set()
        assert release.wait(10)
        assert not should_cancel()
        assert busy_path.read_bytes() == b"video fixture"

    manager = client.app.state.jobs
    job_id = manager.submit("video_process", busy_id, operation)
    future = manager._futures[job_id]
    try:
        assert started.wait(5)
        assert client.patch(f"/api/videos/{free_id}/filename", json={"filename": "allowed"}).status_code == 200
        assert client.patch(f"/api/videos/{busy_id}/filename", json={"filename": "blocked"}).status_code == 409
        assert store.get_job(job_id)["status"] == "running"
    finally:
        # 无论断言是否成功都释放等待中的工作线程，避免遗留后台任务。
        release.set()
        future.result(timeout=10)
    assert store.get_job(job_id)["status"] == "completed"


# 已结束、中断或等待修复 AI 的旧队列不应继续占用文件；逐种状态检查改名权限恢复。
@pytest.mark.parametrize("status", ["completed", "failed", "interrupted", "awaiting_api"])
def test_finished_or_awaiting_api_queues_release_file_locks(library, status):
    store, _, _, client = library
    video_id, path, _, _ = move(library)
    store.create_job("old-batch", "batch_video_process")
    store.update_job("old-batch", status=status, request_json=json.dumps({
        "kind": "batch", "version": 2,
        "entries": [{"video_id": video_id, "status": "pending_ai"}],
    }))
    assert client.get("/api/videos").json()[0]["file_change_block_reason"] is None
    result = client.patch(f"/api/videos/{video_id}/filename", json={"filename": "allowed"})
    assert result.status_code == 200
    assert not path.exists()


# 资源暂停任务起初锁定视频；经取消 API 停止后，应立即解除改名保护。
def test_paused_task_can_be_stopped_to_release_its_video(library):
    store, _, _, client = library
    video_id, _, _, _ = move(library)
    store.create_job("paused", "video_process", video_id)
    store.update_job("paused", status="resource_paused")
    store.set_status(video_id, "resource_paused")
    assert client.patch(f"/api/videos/{video_id}/filename", json={"filename": "new"}).status_code == 409
    assert client.post("/api/jobs/paused/cancel").status_code == 200
    assert client.get("/api/videos").json()[0]["file_change_block_reason"] is None
    assert client.patch(f"/api/videos/{video_id}/filename", json={"filename": "new"}).status_code == 200


# 模型准备任务没有占用具体视频，不应把视频库中无关文件一起锁住。
@pytest.mark.parametrize("status", ["running", "resource_paused"])
def test_model_tasks_do_not_lock_unrelated_video_files(library, status):
    store, _, _, client = library
    video_id, _, _, _ = move(library)
    store.create_job("model", "asr_prepare")
    store.update_job("model", status=status, request_json='{"model_id":"whisper-turbo"}')
    assert client.patch(f"/api/videos/{video_id}/filename", json={"filename": "allowed"}).status_code == 200


# 待导入队列尚无 video_id 时，也要通过来源路径或内容哈希识别并保护已有库文件。
@pytest.mark.parametrize("entry_kind", ["source_path", "content_hash"])
def test_pending_import_of_an_existing_video_protects_its_file(library, entry_kind):
    store, _, _, client = library
    video_id, path, _, _ = move(library)
    entry = {"video_id": None, "status": "pending_import", entry_kind:
             str(path) if entry_kind == "source_path" else store.get_video(video_id)["content_hash"]}
    store.create_job("importing", "batch_video_process")
    store.update_job("importing", status="running", request_json=json.dumps({
        "kind": "batch", "version": 2, "entries": [entry],
    }))
    assert client.patch(f"/api/videos/{video_id}/filename", json={"filename": "blocked"}).status_code == 409
    assert path.exists()


# 存储迁移采用全库文件保护；迁移标记存在时，视频改名仍须返回冲突。
def test_storage_migration_still_locks_all_file_changes(library):
    store, _, _, client = library
    video_id, _, _, _ = move(library)
    client.app.state.storage_migrating.set()
    try:
        assert client.get("/api/videos").json()[0]["file_change_block_reason"]
        assert client.patch(f"/api/videos/{video_id}/filename", json={"filename": "blocked"}).status_code == 409
    finally:
        client.app.state.storage_migrating.clear()


# 旧记录仅引用外部文件时，改名须先归档到库内，同时保留原字幕。
def test_renaming_legacy_reference_migrates_it_without_resetting_results(library):
    store, source, root, client = library
    video_id, _, _ = video_pipeline.register_local_video(store, source, root.parent / "temporary_audio")
    store.mark_transcribed(video_id, [TranscriptSegment(1, 0, 1000, "exam")])
    response = client.patch(f"/api/videos/{video_id}/filename", json={"filename": "new"})
    assert response.status_code == 200
    assert Path(response.json()["video_path"]).is_relative_to(root)
    assert not source.exists()
    assert store.get_segments(video_id)[0].text == "exam"


# 旧外部引用的文件内容已经改变时，拒绝按原视频身份改名，保留当前来源文件。
def test_changed_legacy_content_cannot_be_renamed_as_old_video(library):
    store, source, root, client = library
    video_id, _, _ = video_pipeline.register_local_video(store, source, root.parent / "temporary_audio")
    source.write_bytes(b"changed")
    response = client.patch(f"/api/videos/{video_id}/filename", json={"filename": "new"})
    assert response.status_code == 400
    assert "内容已变化" in response.json()["detail"]
    assert source.read_bytes() == b"changed"


# 通过设置 API 选择自定义视频目录；后续导入及重新创建应用都应继续使用该目录。
def test_custom_library_survives_reopening_as_an_application_setting(library, tmp_path):
    store, source, root, client = library
    custom = tmp_path / "durable-videos"
    directories = client.get("/api/settings/directories").json()
    response = client.put("/api/settings/directories", json={
        "library_id": directories["library_id"], "video_library_dir": str(custom),
        "asr_storage_root": directories["asr_storage_root"],
        "audio_cache_dir": directories["audio_cache_dir"], "log_dir": directories["log_dir"],
    })
    assert response.status_code == 200
    response = client.post("/api/videos/register", json={"path": str(source)})
    assert Path(response.json()["video"]["video_path"]).is_relative_to(custom)
    assert client.get("/api/settings/directories").json()["video_library_dir"] == str(custom)
    reopened = api_main.create_app(store)
    try:
        assert TestClient(reopened).get("/api/settings/directories").json()["video_library_dir"] == str(custom)
    finally:
        reopened.state.jobs.shutdown(wait=True)


# 合成目录混入非视频文件时拒绝整批导入；不移动来源文件，也不生成视频记录。
def test_batch_import_rejects_mixed_directory_without_moving_files(library, monkeypatch):
    store, source, root, client = library
    keep = source.parent / "notes.txt"
    keep.write_text("keep")
    monkeypatch.setattr(api_main, "require_selectable_model", lambda _: None)
    # 这里替换模型检查和任务提交；拒绝应发生在真正登记或执行批处理之前。
    monkeypatch.setattr(client.app.state.jobs, "submit", lambda *_args, **_kwargs: "fake-job")
    response = client.post("/api/batch/process", json={"folders": [str(source.parent)]})
    assert response.status_code == 400
    assert source.exists()
    assert keep.read_text() == "keep"
    assert not store.list_videos()


# 入库回执回调故意报错时保留来源；即使数据库已有有效副本，也不能提前删除来源。
def test_registration_receipt_failure_never_deletes_source(library):
    store, source, root, _ = library

    def fail(_video_id):
        raise OSError("receipt persistence failed")

    with pytest.raises(OSError, match="receipt persistence"):
        register_managed_video(store, source, root.parent / "audio", root, on_registered=fail)
    assert source.read_bytes() == b"video fixture"
    assert Path(store.list_videos()[0]["video_path"]).read_bytes() == b"video fixture"


# 音频缓存或日志目录与视频库重叠时拒绝设置，避免后续缓存维护影响持久视频。
@pytest.mark.parametrize("field", ["audio_cache_dir", "log_dir"])
def test_cache_directories_cannot_overlap_video_library(library, field):
    _, source, root, client = library
    values = client.get("/api/settings/directories").json()
    payload = {key: values[key] for key in ("asr_storage_root", "audio_cache_dir", "log_dir", "video_library_dir")}
    payload[field] = str(root)
    assert client.put("/api/settings/directories", json=payload).status_code == 400
    assert source.exists()


# 纯文件名规则测试：补充原扩展名并保留大小写，不把改名变成媒体格式转换。
def test_filename_keeps_extension_without_changing_media_format():
    assert video_filename("chapter", Path("lesson.MP4")) == "chapter.MP4"


# 仅大小写变化也要真实更新磁盘文件名，不能只更新数据库或凭大小写不敏感判断为无需操作。
def test_case_only_rename_changes_the_actual_disk_filename(library):
    _, _, _, client = library
    video_id, path, _, _ = move(library)
    response = client.patch(f"/api/videos/{video_id}/filename", json={"filename": "LESSON.mp4"})
    assert response.status_code == 200
    names = [entry.name for entry in path.parent.iterdir() if entry.suffix.lower() == ".mp4"]
    assert names == ["LESSON.mp4"]


# 更换视频目录时检查旧文件迁出、新路径与内容正确、API 可读，且新库仍禁止缓存目录重叠。
def test_changing_library_root_moves_managed_videos_and_protects_the_new_library(library, tmp_path):
    store, source, root, client = library
    video_id, old_path, _, _ = move(library)
    current = client.get("/api/settings/directories").json()
    payload = {key: current[key] for key in ("asr_storage_root", "audio_cache_dir", "log_dir", "video_library_dir")}
    payload["video_library_dir"] = str(tmp_path / "new-library")
    assert client.put("/api/settings/directories", json=payload).status_code == 200
    new_path = Path(store.get_video(video_id)["video_path"])
    assert new_path.is_relative_to(tmp_path / "new-library")
    assert not old_path.exists()
    assert new_path.read_bytes() == b"video fixture"
    payload["audio_cache_dir"] = str(tmp_path / "new-library")
    assert client.put("/api/settings/directories", json=payload).status_code == 400
    assert new_path.exists()
    assert client.get(f"/api/videos/{video_id}/stream").status_code == 200
