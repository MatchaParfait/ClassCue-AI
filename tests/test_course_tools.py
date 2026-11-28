"""Synthetic course-tool regression; no real services or user library."""

import json
from threading import Event
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

import api.main as api_main
from classcue.video_transcription import media as transcription_media
import classcue.course_mcp.tools as tools
from classcue.core import TranscriptSegment
from classcue.course_mcp.connection import connection_token
from classcue.course_identity import create as create_course_identity
from classcue.course_mcp.tools import CourseTools, SCHEMAS
from classcue.study_material_library.courses import StudyCourseStore
from classcue.video_store import VideoStore


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    monkeypatch.setattr(api_main, "DIRECTORY_PROJECT_ROOT", tmp_path / "app")
    store = VideoStore(tmp_path / "library" / "project.db")
    app = api_main.create_app(store)
    with TestClient(app) as client:
        service = CourseTools(app.state.jobs.provider, app.state.jobs, ensure_changes=lambda: None,
                              origin="http://127.0.0.1:9999")
        yield SimpleNamespace(store=store, client=client, app=app, service=service, root=tmp_path)


def video(f, name, folder=None, text=None):
    path = f.root / f"{name}.mp4"
    path.write_bytes(name.encode())
    identity = f.store.create_video(name, path.name, str(path), str(f.root / f"{name}.wav"), 120000)
    if folder is not None:
        f.store.set_video_folder(identity, folder)
    if text:
        f.store.mark_transcribed(identity, [TranscriptSegment(1, 10000, 20000, text)])
    return identity


def call(f, name, **args):
    return f.service.call(name, args)


def settle(f, identity):
    f.app.state.jobs.executor.submit(lambda: None).result(timeout=30)
    return call(f, "get_job", job_id=identity)


def fake_asr(monkeypatch, callback=None):
    monkeypatch.setattr(tools, "require_prepared_asr_model", lambda _: None)
    calls = []
    def run(path, *_args, **kwargs):
        calls.append((path.name, kwargs["asr_model_id"]))
        if callback:
            callback(kwargs)
        return [TranscriptSegment(1, 1000, 2000, "第三范式消除传递依赖")], 2000
    monkeypatch.setattr(transcription_media, "transcribe_video_audio", run)
    return calls


@pytest.mark.parametrize("port,scope", [(8765, "preferred"), (9999, "temporary")])
@pytest.mark.parametrize("tool,arguments,position", [
    ("list_videos", {}, 0),
    ("search_library", {"query": "synthetic-link"}, 10000),
    ("search_subtitles", {"query": "synthetic-link"}, 10000),
    ("read_transcript", {"start_seconds": 12.345, "end_seconds": 20}, 12345),
    ("open_video", {"start_seconds": 12.345}, 12345),
])
def test_course_results_link_directly_to_web_with_library_and_position(
    fixture, monkeypatch, tool, arguments, position, port, scope,
):
    f = fixture
    identity = video(f, "synthetic-lesson", text="synthetic-link")
    monkeypatch.setattr("classcue.course_mcp.connection.navigate_desktop",
                        lambda *_a, **_k: pytest.fail("Generating links must not open a window"))
    if tool in {"read_transcript", "open_video"}:
        arguments = {**arguments, "video_id": identity}
    result = f.client.post(
        f"http://127.0.0.1:{port}/api/course-tools/{tool}",
        json={"library_id": f.app.state.jobs.provider.library_id(), "arguments": arguments},
        headers={"Authorization": f"Bearer {connection_token()}"},
    )
    assert result.status_code == 200
    result = result.json()
    assert result["play_url_scope"] == scope
    item = result if "play_url" in result else result["items"][0]
    url = urlsplit(item["play_url"])
    assert url.scheme == "http" and url.netloc == f"127.0.0.1:{port}"
    assert url.path == f"/review/{identity}"
    assert parse_qs(url.query) == {
        "start_ms": [str(position)],
        "library_id": [f.app.state.jobs.provider.library_id()],
    }


def test_folder_course_root_and_search_share_recursive_scope(fixture):
    f = fixture
    parent = f.store.create_folder("数据库")
    child = f.store.create_folder("第二章", parent)
    binding = StudyCourseStore(f.store).create(folder_id=parent)
    one = video(f, "第一课", parent, "第三范式")
    two = video(f, "第二课", child, "第三范式函数依赖")
    outside = video(f, "库外课", text="第三范式")
    courses = call(f, "list_courses", query="数据库")["items"]
    assert len(courses) == 2 and courses[0]["course_id"] == binding["id"]
    for scope in [binding["id"], f"folder:{parent}"]:
        listed = call(f, "list_videos", course_id=scope)
        found = call(f, "search_subtitles", course_id=scope, query="范式")
        assert {v["video_id"] for v in listed["items"]} == {one, two}
        assert {v["video_id"] for v in found["items"]} == {one, two}
        assert found["coverage"]["with_subtitles"] == 2
    root = call(f, "search_subtitles", course_id="root", query="范式")
    assert [i["video_id"] for i in root["items"]] == [outside]
    assert call(f, "search_subtitles", query="不存在")["total"] == 0
    assert call(f, "list_videos", subtitle_status="missing")["items"] == []


def test_course_identity_bootstraps_without_study_materials(tmp_path, monkeypatch):
    monkeypatch.setattr(api_main, "DIRECTORY_PROJECT_ROOT", tmp_path / "app")
    monkeypatch.setattr("classcue.study_material_library.store.initialize_study_materials", lambda _db: None)
    store = VideoStore(tmp_path / "library" / "project.db")
    parent = store.create_folder("旧课程名")
    child = store.create_folder("第二章", parent)
    with store.connect() as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name='study_documents'").fetchone() is None
        db.execute("BEGIN IMMEDIATE")
        course_id = create_course_identity(db, folder_id=parent)
    store.update_folder(parent, "新课程名")
    with store.connect() as db:
        assert db.execute("SELECT name FROM study_courses WHERE id=?", (course_id,)).fetchone()["name"] == "新课程名"

    app = api_main.create_app(store)
    with TestClient(app):
        service = CourseTools(app.state.jobs.provider, app.state.jobs, ensure_changes=lambda: None,
                              origin="http://127.0.0.1:9999")
        f = SimpleNamespace(store=store, service=service, root=tmp_path)
        lecture = video(f, "课程视频", child, "第三范式")
        courses = call(f, "list_courses", query="新课程名")["items"]
        assert [row["course_id"] for row in courses] == [course_id, f"folder:{child}"]
        assert [row["video_id"] for row in call(f, "list_videos", course_id=course_id)["items"]] == [lecture]
        results = call(f, "search_library", course_id=course_id, query="第三范式", sources=["subtitles"])
        assert [(row["video_id"], row["folder_path"]) for row in results["items"]] == [(lecture, "新课程名 / 第二章")]


def test_read_bounded_continuation_and_changed_subtitles(fixture):
    f = fixture
    identity = video(f, "长字幕")
    segments = [TranscriptSegment(i + 1, i * 100, (i + 1) * 100, "中" * 200) for i in range(200)]
    f.store.mark_transcribed(identity, segments)
    first = call(f, "read_transcript", video_id=identity, start_seconds=0, end_seconds=100,
                 limit=60, format="detailed")
    assert first["has_more"] and len(first["items"]) == 60
    second = call(f, "read_transcript", video_id=identity, start_seconds=0, end_seconds=100,
                  offset=first["next_offset"], transcript_version=first["transcript_version"], format="detailed")
    assert second["items"][0]["segment_id"] == 61
    f.store.mark_transcribed(identity, [TranscriptSegment(1, 0, 1000, "变化")])
    with pytest.raises(ValueError, match="字幕已变化"):
        call(f, "read_transcript", video_id=identity, start_seconds=0, end_seconds=100,
             offset=60, transcript_version=first["transcript_version"])


def test_read_full_hour_transcript_in_one_call_and_keep_range_boundaries(fixture):
    f = fixture
    identity = f.store.create_video("full-hour", "full-hour.mp4", str(f.root / "full-hour.mp4"),
                                    "unused.wav", 3600000)
    segments = [TranscriptSegment(i + 1, i * 3550, (i + 1) * 3550,
                                  f"课堂原文{i}") for i in range(1014)]
    f.store.mark_transcribed(identity, segments)
    result = call(f, "read_transcript", video_id=identity)
    assert result["total"] == result["returned_count"] == 1014
    assert not result["has_more"] and result["next_offset"] is None
    assert result["columns"] == ["start_seconds", "end_seconds", "text"]
    assert [item[2] for item in result["items"]] == [s.text for s in segments]
    assert len(json.dumps(result, ensure_ascii=False).encode("utf-16-le")) // 2 <= 32000
    part = call(f, "read_transcript", video_id=identity, start_seconds=1, end_seconds=4)
    assert [item[2] for item in part["items"]] == [s.text for s in segments[:2]]
    assert part["items"][0][0] == 0 and part["items"][-1][1] == 7
    tail = call(f, "read_transcript", video_id=identity, start_seconds=3599)
    assert [item[2] for item in tail["items"]] == [segments[-1].text]


def test_compact_rounds_seconds_but_keeps_original_filtering_text_and_detailed_identity(fixture):
    f = fixture
    identity = video(f, "原始精度")
    segments = [TranscriptSegment(11, 1499, 1501, " 原文\n\"\\ "),
                TranscriptSegment(23, 2001, 2400, "短句")]
    f.store.mark_transcribed(identity, segments)
    compact = call(f, "read_transcript", video_id=identity)
    assert compact["items"] == [[1, 2, segments[0].text], [2, 2, "短句"]]
    detailed = call(f, "read_transcript", video_id=identity, format="detailed")
    assert detailed["items"] == [
        {"segment_id": s.id, "start_seconds": s.start_ms / 1000,
         "end_seconds": s.end_ms / 1000, "text": s.text} for s in segments]
    assert detailed["transcript_version"] == compact["transcript_version"]
    assert "columns" not in detailed and detailed["format"] == "detailed"
    # Rounded ranges are display values; the exact intersection still selects the short original sentence.
    part = call(f, "read_transcript", video_id=identity, start_seconds=2.1, end_seconds=2.2)
    assert part["items"] == [[2, 2, "短句"]]
    assert [(s.id, s.start_ms, s.end_ms, s.text) for s in f.store.get_segments(identity)] == [
        (s.id, s.start_ms, s.end_ms, s.text) for s in segments]


def test_transcript_character_budget_has_complete_json_and_lossless_continuation(fixture):
    f = fixture
    identity = video(f, "字符预算")
    texts = [f"原文{i} " + '"\\\n\U0001f600' * 12 for i in range(40)]
    f.store.mark_transcribed(identity, [
        TranscriptSegment(i + 1, i * 1000, (i + 1) * 1000, text) for i, text in enumerate(texts)])
    collected, args = [], {"video_id": identity, "max_chars": 1000}
    while True:
        result = call(f, "read_transcript", **args)
        assert len(json.dumps(result, ensure_ascii=False).encode("utf-16-le")) // 2 <= 1000
        assert result["returned_count"] == len(result["items"]) > 0
        collected.extend(result["items"])
        if not result["has_more"]:
            break
        assert result["next_offset"] == len(collected) < result["total"]
        args.update(offset=result["next_offset"], transcript_version=result["transcript_version"])
    assert [item[2] for item in collected] == texts


def test_compact_last_subsecond_sentence_still_has_a_valid_video_seek_time(fixture):
    f = fixture
    identity = video(f, "末尾短句")
    f.store.mark_transcribed(identity, [TranscriptSegment(1, 119600, 119900, "结束")])
    result = call(f, "read_transcript", video_id=identity)
    assert result["items"] == [[119, 120, "结束"]]
    assert call(f, "open_video", video_id=identity, start_seconds=result["items"][0][0])["navigation"] == "requested"


def test_large_transcript_continues_only_at_serialized_budget_without_losing_text(fixture, monkeypatch):
    f = fixture
    identity = video(f, "字节边界")
    segments = [TranscriptSegment(i + 1, i * 1000, (i + 1) * 1000,
                                  '原文"\\\n' * 8) for i in range(15)]
    f.store.mark_transcribed(identity, segments)
    monkeypatch.setattr(tools, "READ_PAGE_BYTES", 700)
    collected, args = [], {"video_id": identity}
    while True:
        result = call(f, "read_transcript", **args)
        assert len(json.dumps(result["items"], ensure_ascii=False).encode("utf-8")) <= 700
        collected.extend(result["items"])
        if not result["has_more"]:
            break
        assert result["items"] and result["next_offset"] == len(collected)
        args.update(offset=result["next_offset"], transcript_version=result["transcript_version"])
    assert [item[2] for item in collected] == [s.text for s in segments]
    monkeypatch.setattr(tools, "READ_PAGE_BYTES", 10)
    with pytest.raises(ValueError, match="单条资料"):
        call(f, "read_transcript", video_id=identity)


def test_read_missing_subtitles_does_not_start_processing(fixture):
    result = call(fixture, "read_transcript", video_id=video(fixture, "尚无字幕"))
    assert not result["has_subtitles"] and result["items"] == [] and result["total"] == 0
    assert not result["has_more"] and fixture.store.list_active_jobs() == []


def test_root_search_keeps_match_in_long_snippet_and_paginates(fixture):
    f = fixture
    for index in range(3):
        video(f, f"根课{index}", text="前" * 2000 + "规范化" + "后" * 500)
    first = call(f, "search_subtitles", course_id="root", query="规范化", limit=2)
    assert first["total"] == 3 and len(first["items"]) == 2 and first["has_more"]
    assert all("规范化" in hit["text"] and len(hit["text"]) <= 202 for hit in first["items"])
    last = call(f, "search_subtitles", course_id="root", query="规范化", limit=2,
                offset=first["next_offset"])
    assert len(last["items"]) == 1 and not last["has_more"]


def test_resource_exhaustion_reason_is_not_lost_as_user_cancellation(fixture, monkeypatch):
    f = fixture
    identity = video(f, "资源不足")
    def fail(_):
        raise tools.ResourcePaused("synthetic CUDA OOM")
    fake_asr(monkeypatch, fail)
    result = call(f, "start_transcription", video_ids=[identity])
    job = settle(f, result["job_id"])
    assert job["status"] == "interrupted"
    assert "synthetic CUDA OOM" in job["error_message"]
    assert "释放资源" in job["message"] and job["summary"]["pending"] == 1


def test_transcribe_skips_saved_and_never_calls_analysis(fixture, monkeypatch):
    f = fixture
    one, two = video(f, "已转写", text="原文"), video(f, "待转写")
    calls = fake_asr(monkeypatch)
    monkeypatch.setattr(api_main, "create_judge", lambda *_a, **_k: pytest.fail("No AI"))
    result = call(f, "start_transcription", video_ids=[one, two])
    job = settle(f, result["job_id"])
    assert job["status"] == "completed"
    assert job["summary"] == {"completed": 1, "skipped": 1, "failed": 0, "pending": 0}
    assert len(calls) == 1 and f.store.get_segments(one)[0].text == "原文"
    assert f.store.list_markers(two) == []
    assert call(f, "start_transcription", video_ids=[one, two])["job_id"] is None


@pytest.mark.parametrize("cancel_during_release", [False, True])
def test_cancelled_resource_handoff_never_initializes_asr(fixture, monkeypatch, cancel_during_release):
    from classcue.slides import runtime as slides

    f = fixture
    identity = video(f, "cancelled-handoff")
    original_status = f.store.get_video(identity)["status"]
    cancelled = Event()
    released = []
    calls = fake_asr(monkeypatch)
    if not cancel_during_release:
        cancelled.set()

    def release(_job_type):
        released.append(True)
        cancelled.set()

    monkeypatch.setattr(slides, "release_idle_worker", release)
    with pytest.raises(tools.ProcessingCancelled):
        f.service._transcribe_video(identity, {"model_id": "whisper-turbo"},
                                    cancelled.is_set, lambda *_: None)
    assert released == ([True] if cancel_during_release else [])
    assert calls == [] and not f.store.has_transcript(identity)
    assert f.store.get_video(identity)["status"] == original_status


def test_course_task_is_visible_with_entries_and_model_in_desktop_api(fixture, monkeypatch):
    f = fixture
    one, two = video(f, "已转写", text="原文"), video(f, "待转写")
    fake_asr(monkeypatch)
    job_id = call(f, "start_transcription", video_ids=[one, two])["job_id"]
    finished = settle(f, job_id)
    desktop = f.client.get(f"/api/jobs/{job_id}").json()
    recent = f.client.get("/api/jobs/recent").json()[0]
    assert desktop["model_id"] == finished["model_id"]
    assert desktop["job_type"] == recent["job_type"] == "course_transcribe"
    assert desktop["batch_summary"] == {
        "total": 2, "completed": 1, "skipped": 1, "failed": 0, "awaiting_ai": 0, "pending_asr": 0,
    }
    assert {entry["label"] for entry in desktop["batch_entries"]} == {"已转写", "待转写"}
    assert recent["batch_summary"] == desktop["batch_summary"]


def test_empty_transcription_is_failed_and_later_video_still_completes(fixture, monkeypatch):
    f = fixture
    silent, spoken = video(f, "无语音"), video(f, "有语音")
    fake_asr(monkeypatch)
    def run(path, *_args, **_kwargs):
        if path.stem == "无语音":
            return [], 0
        return [TranscriptSegment(1, 1000, 2000, "有效语音")], 2000
    monkeypatch.setattr(transcription_media, "transcribe_video_audio", run)
    job_id = call(f, "start_transcription", video_ids=[silent, spoken])["job_id"]
    job = settle(f, job_id)
    assert job["status"] == "failed"
    assert job["summary"] == {"completed": 1, "skipped": 0, "failed": 1, "pending": 0}
    assert job["failures"][0]["video_id"] == silent
    assert "未识别到可保存的字幕" in job["failures"][0]["error"]
    assert not f.store.has_transcript(silent)
    assert f.store.get_video(silent)["status"] == "failed"
    assert f.store.get_segments(spoken)[0].text == "有效语音"


@pytest.mark.parametrize("has_next_video", [False, True])
def test_stop_after_subtitles_are_saved_only_interrupts_remaining_videos(fixture, monkeypatch, has_next_video):
    f = fixture
    first = video(f, "先转写")
    other = video(f, "后转写") if has_next_video else None
    ids = [first, other] if other is not None else [first, video(f, "已有字幕", text="可复用")]
    entered, release = Event(), Event()
    calls = fake_asr(monkeypatch)

    def record_metrics(identity, _elapsed):
        assert f.store.has_transcript(identity)
        entered.set()
        assert release.wait(5)

    monkeypatch.setattr(f.store, "record_transcription_metrics", record_metrics)
    submitted = call(f, "start_transcription", video_ids=ids)
    try:
        assert entered.wait(5)
        call(f, "cancel_job", job_id=submitted["job_id"])
    finally:
        release.set()
    result = settle(f, submitted["job_id"])
    assert result["status"] == ("interrupted" if has_next_video else "completed")
    assert len(calls) == 1 and f.store.has_transcript(first)
    if other is not None:
        assert not f.store.has_transcript(other)


def test_duplicate_start_cancel_and_file_lock(fixture, monkeypatch):
    f = fixture
    one, two = video(f, "甲"), video(f, "乙")
    entered, release = Event(), Event()
    def block(kwargs):
        entered.set()
        release.wait(10)
        if kwargs["should_stop"]():
            from classcue.video_processing.control import ProcessingCancelled
            raise ProcessingCancelled("stop")
    fake_asr(monkeypatch, block)
    try:
        first = call(f, "start_transcription", video_ids=[one, two])
        assert entered.wait(5)
        again = call(f, "start_transcription", video_ids=[two, one])
        assert again["job_id"] == first["job_id"] and again["reused"]
        assert f.client.patch(f"/api/videos/{two}/filename", json={"filename": "changed.mp4"}).status_code == 409
        call(f, "cancel_job", job_id=first["job_id"])
    finally:
        release.set()
    assert settle(f, first["job_id"])["status"] == "interrupted"
    assert not f.store.has_transcript(one)


def test_selection_frozen_and_failure_is_visible(fixture, monkeypatch):
    f = fixture
    import classcue.video_transcription.models as models
    monkeypatch.setattr(models, "SETTINGS_PATH", f.root / "selection.json")
    models.SETTINGS_PATH.write_text('{"model_id":"dolphin-small-cn","dolphin_device":"cpu"}')
    one, two = video(f, "甲"), video(f, "乙")
    devices = []
    def callback(_):
        devices.append(models.selected_dolphin_device())
        models.SETTINGS_PATH.write_text('{"model_id":"whisper-turbo","dolphin_device":"gpu"}')
    fake_asr(monkeypatch, callback)
    job = settle(f, call(f, "start_transcription", video_ids=[one, two])["job_id"])
    assert devices == ["cpu", "cpu"] and job["model_id"] == "dolphin-small-cn"
    assert models.selected_model_id() == "whisper-turbo"


def test_rejects_missing_media_unready_model_unknown_scope_and_other_jobs(fixture, monkeypatch):
    f = fixture
    identity = video(f, "目标")
    with pytest.raises(KeyError):
        call(f, "list_videos", course_id="folder:999")
    monkeypatch.setattr(tools, "require_prepared_asr_model", lambda _: (_ for _ in ()).throw(RuntimeError("未就绪")))
    with pytest.raises(RuntimeError, match="未就绪"):
        call(f, "start_transcription", video_ids=[identity])
    assert f.store.list_active_jobs() == []
    from pathlib import Path
    Path(f.store.get_video(identity)["video_path"]).unlink()
    with pytest.raises(ValueError, match="文件"):
        call(f, "start_transcription", video_ids=[identity])
    f.store.create_job("other", "video_process", identity)
    with pytest.raises(KeyError):
        call(f, "cancel_job", job_id="other")


def test_mcp_requires_confirmation_for_the_reported_model_and_device(fixture, monkeypatch):
    from classcue.video_transcription import models as asr_models, transcriber

    f = fixture
    identity = video(f, "缺少运行环境")
    settings = f.root / "selection.json"
    monkeypatch.setattr(asr_models, "SETTINGS_PATH", settings)
    settings.write_text('{"model_id":"dolphin-small-cn","dolphin_device":"gpu"}')
    monkeypatch.setattr(transcriber, "model_is_downloaded", lambda _: False)
    monkeypatch.setattr(transcriber, "dolphin_runtime_is_ready", lambda **_: False)
    preparations = []

    def transcribe(*_args, **_kwargs):
        if asr_models.asr_preparation_allowed():
            preparations.append(asr_models.selected_dolphin_device())
        return [TranscriptSegment(1, 0, 1000, "合成字幕")], 1000

    monkeypatch.setattr(transcription_media, "transcribe_video_audio", transcribe)
    with pytest.raises(transcriber.ASRPreparationRequired, match="运行环境.*GPU.*dolphin-small-cn:gpu"):
        call(f, "start_transcription", video_ids=[identity])
    assert not f.store.list_active_jobs() and not preparations

    settings.write_text('{"model_id":"dolphin-small-cn","dolphin_device":"cpu"}')
    with pytest.raises(transcriber.ASRPreparationRequired, match="设备已改变"):
        call(f, "start_transcription", video_ids=[identity], asr_preparation_confirmation="dolphin-small-cn:gpu")
    assert not preparations

    job = call(f, "start_transcription", video_ids=[identity], asr_preparation_confirmation="dolphin-small-cn:cpu")
    assert settle(f, job["job_id"])["status"] == "completed"
    assert preparations == ["cpu"]


def test_http_authorization_library_and_validation(fixture):
    f = fixture
    identity = video(f, "课", text="原文")
    payload = {"library_id": f.app.state.jobs.provider.library_id(), "arguments": {}}
    assert f.client.post("/api/course-tools/list_courses", json=payload).status_code == 403
    headers = {"Authorization": f"Bearer {connection_token()}"}
    assert f.client.post("/api/course-tools/list_courses", json=payload, headers=headers).status_code == 200
    invalid = {**payload, "library_id": "wrong"}
    assert f.client.post("/api/course-tools/list_courses", json=invalid, headers=headers).status_code == 409
    invalid_limit = f.client.post("/api/course-tools/search_subtitles",
                                 json={**payload, "arguments": {"query": "原文", "limit": 100}}, headers=headers)
    assert invalid_limit.status_code == 422
    assert "limit" in invalid_limit.json()["detail"] and "50" in invalid_limit.json()["detail"]
    for args in [{"video_ids": [True]}, {"video_ids": ["1"]}, {"course_id": "root", "video_ids": [identity]}]:
        response = f.client.post("/api/course-tools/start_transcription", json={**payload, "arguments": args},
                                 headers=headers)
        assert response.status_code == 422
    assert call(f, "open_video", video_id=identity, start_seconds=10)["navigation"] == "requested"


def test_interrupted_persistent_state_survives_reopen(fixture):
    f = fixture
    identity = video(f, "课")
    f.store.create_job("restart", tools.JOB_TYPE)
    f.store.update_job("restart", status="running", request_json=json.dumps({
        "entries": [{"video_id": identity, "status": "running", "error": ""}]}))
    f.store.set_status(identity, "processing")
    reopened = VideoStore(f.store.path)
    reopened.mark_jobs_interrupted()
    result = call(f, "get_job", job_id="restart")
    assert result["status"] == "interrupted" and result["current_video_id"] is None
    assert result["summary"]["pending"] == 1
    assert json.loads(reopened.get_job("restart")["request_json"])["entries"][0]["status"] == "pending"
    assert f.client.get("/api/jobs/restart").json()["batch_entries"][0]["status"] == "pending"
    assert f.store.get_video(identity)["status"] == "failed"


def test_legacy_terminal_job_does_not_show_video_as_still_running(fixture):
    f = fixture
    identity = video(f, "旧中断任务")
    f.store.create_job("old_restart", tools.JOB_TYPE)
    f.store.update_job("old_restart", status="interrupted", request_json=json.dumps({
        "entries": [{"video_id": identity, "status": "running", "error": ""}]}))
    assert call(f, "get_job", job_id="old_restart")["current_video_id"] is None
    assert f.client.get("/api/jobs/old_restart").json()["batch_entries"][0]["status"] == "pending"


@pytest.mark.parametrize("tool,args", [
    ("search_subtitles", {"query": "  "}),
    ("read_transcript", {"video_id": 1, "start_seconds": 10, "end_seconds": 5}),
    ("read_transcript", {"video_id": 1, "start_seconds": float("inf"), "end_seconds": 5}),
    ("read_transcript", {"video_id": 1, "start_seconds": 0, "end_seconds": 5, "offset": 1}),
    ("read_transcript", {"video_id": 1, "limit": 10001}),
    ("read_transcript", {"video_id": 1, "format": "unknown"}),
    ("read_transcript", {"video_id": 1, "max_chars": 999}),
    ("read_analysis", {}),
    ("read_analysis", {"video_id": 1, "video_ids": [1]}),
    ("read_analysis", {"course_id": "root", "video_ids": [1]}),
    ("read_analysis", {"video_ids": [True]}),
    ("list_courses", {"limit": True}),
])
def test_invalid_arguments(fixture, tool, args):
    with pytest.raises(ValueError):
        call(fixture, tool, **args)
