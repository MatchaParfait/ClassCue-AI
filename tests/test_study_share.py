from copy import deepcopy
import json
import sqlite3

from fastapi.testclient import TestClient
import pytest

import api.main as api_main
from classcue.core import TranscriptSegment
import classcue.device_exchange.share as sharing
from classcue.video_store import VideoStore


def video(store, root, content=b"same video content", name="lesson.mp4"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return store.create_video(store.file_hash(path), name, str(path), "local-audio.wav", 10_000,
                              source_size=len(content), source_mtime_ns=path.stat().st_mtime_ns)


@pytest.fixture
def shared(tmp_path, monkeypatch):
    monkeypatch.setattr(api_main, "DIRECTORY_PROJECT_ROOT", tmp_path / "app")
    monkeypatch.setattr(api_main, "process_video_once", lambda *a, **kw: pytest.fail("No ASR or AI allowed"))
    source = VideoStore(tmp_path / "sender" / "db.sqlite")
    sid = video(source, tmp_path / "sender")
    source.mark_transcribed(sid, [
        TranscriptSegment(1, 0, 2000, "这里是考试重点", [
            {"word": "这里", "start": 0.0, "end": 0.8, "probability": 0.95},
        ]),
        TranscriptSegment(2, 2500, 5000, "这是第二句字幕"),
    ], "firered-aed")
    source.set_analysis_run(sid, "medium_recall", "completed", 2)
    source.set_analysis_run(sid, "low_recall", "completed", 0)
    mid = source.add_marker(sid, 0, 2000, "考试重点", "这是说明", "这里是考试重点", "重点", .9, "medium_recall")
    source.set_marker_importance(mid, "critical")
    source.set_marker_jump_time(mid, 1200)
    source.set_marker_review_status(mid, "mastered")
    excluded = source.add_marker(sid, 2500, 5000, "不分享的已移除考点", "", "第二句", "会考", .5, "medium_recall")
    source.set_marker_review_status(excluded, "excluded")
    scheme = source.save_recall_scheme({
        "name": "老师方案", "base_mode": "high_recall",
        "rules": [{"phrase": "秘密教师表达", "meaning": "emphasis"}],
        "notes": "私人提示词", "advanced_prompt": "do not share secret prompt",
    })
    source.set_analysis_run(sid, scheme["id"], "completed", 1)
    source.add_marker(sid, 2500, 5000, "自定义考点", "", "这是第二句字幕", "重点", 1., scheme["id"])
    source.set_status(sid, "review_ready")
    target = VideoStore(tmp_path / "receiver" / "db.sqlite")
    tid = video(target, tmp_path / "receiver", name="renamed.mp4")
    application = api_main.create_app(target)
    client = TestClient(application)
    yield source, sid, target, tid, client, application
    application.state.jobs.shutdown(wait=True)


def exported(shared):
    source, sid, *_ = shared
    return sharing.export_package(source, sid)


def preview(client, content):
    return client.post("/api/study-shares/preview", content=content)


def commit(client, content, plan):
    return client.post("/api/study-shares/import", content=content, params={
        key: plan[key] for key in ("package_hash", "video_id", "library_id")
    })


def test_cross_library_roundtrip_preserves_results_and_skips_processing(shared):
    source, sid, target, tid, client, _ = shared
    content = exported(shared)
    plan = preview(client, content).json()
    assert plan["can_import"] and not plan["already_imported"]
    assert plan["video_name"] == "renamed"
    assert plan["subtitle_count"] == 2 and plan["marker_count"] == 2
    before = dict(target.get_video(tid))
    result = commit(client, content, plan)
    assert result.status_code == 200, result.text
    assert result.json()["video"]["status"] == "review_ready"
    current = dict(target.get_video(tid))
    for key in ("id", "video_path", "audio_path", "display_name", "library_folder_id", "source_folder"):
        assert current[key] == before[key]
    assert target.get_segments(tid) == source.get_segments(sid)
    markers = target.list_markers(tid)
    assert len(markers) == 2
    assert markers[0]["importance"] == "critical" and markers[0]["user_start_ms"] == 1200
    assert all(m["review_status"] == "active" for m in markers)
    assert target.get_analysis_run(tid, "low_recall")["status"] == "completed"
    assert target.list_active_jobs() == []
    assert len(client.get(f"/api/videos/{tid}/subtitles").json()) == 2
    search = client.get("/api/library/search", params={"q": "考试"}).json()
    assert search["total"] == 1 and search["items"][0]["video_id"] == tid
    with target.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM processing_jobs").fetchone()[0] == 0
    assert commit(client, content, plan).status_code == 200
    assert len(target.list_markers(tid)) == 2
    assert len(target.list_recall_schemes()) == 1
    assert preview(client, content).json()["already_imported"]


def test_export_is_allowlisted_and_does_not_include_private_state(shared):
    content = exported(shared).decode("utf-8")
    for private in ("video_path", "source_folder", "audio_path", "api_key", "review_status",
                    "不分享的已移除考点", "秘密教师表达", "私人提示词", "secret prompt", "experiment_id"):
        assert private not in content
    assert json.loads(content)["markers"][0]["user_start_ms"] == 1200


def test_custom_modes_are_archived_independent_labels_not_overwritten_configuration(shared):
    _, _, target, tid, client, _ = shared
    own = target.save_recall_scheme({"name": "老师方案", "base_mode": "low_recall", "rules": [], "notes": "own"})
    original = deepcopy(target.get_recall_scheme(own["id"]))
    content = exported(shared)
    plan = preview(client, content).json()
    assert commit(client, content, plan).status_code == 200
    assert target.get_recall_scheme(own["id"]) == original
    run = next(r for r in client.get(f"/api/videos/{tid}/analysis-runs").json()
               if r["analysis_mode"].startswith("custom_"))
    assert run["scheme_name"] == "老师方案" and run["archived"]
    assert run["analysis_mode"] != own["id"]
    assert run["scheme_revision"] == run["latest_scheme_revision"]
    assert sharing.decode_package(sharing.export_package(target, tid)).markers


@pytest.mark.parametrize("kind", ["transcript", "marker", "run", "status"])
def test_existing_results_are_not_overwritten(shared, kind):
    _, _, target, tid, client, _ = shared
    if kind == "transcript":
        target.mark_transcribed(tid, [TranscriptSegment(5, 0, 1000, "我的字幕")])
    elif kind == "marker":
        target.add_marker(tid, 0, 1000, "我的考点", "", "", "重点", 1.)
    elif kind == "run":
        target.set_analysis_run(tid, "medium_recall", "completed", 0)
    else:
        target.set_status(tid, "review_ready")
    content = exported(shared)
    plan = preview(client, content).json()
    assert not plan["can_import"] and plan["block_reason"]
    assert commit(client, content, plan).status_code == 409
    assert len(target.list_recall_schemes()) == 0


def test_rechecks_existing_results_file_bytes_library_and_package_after_preview(shared):
    _, _, target, tid, client, _ = shared
    content = exported(shared)
    plan = preview(client, content).json()
    assert commit(client, content, {**plan, "library_id": "another-library"}).status_code == 409
    assert commit(client, content, {**plan, "package_hash": "0" * 64}).status_code == 409
    assert commit(client, content, {**plan, "video_id": tid + 1}).status_code == 409
    path = target.get_video(tid)["video_path"]
    from pathlib import Path
    Path(path).write_bytes(b"changed video bytes")
    assert commit(client, content, plan).status_code == 409
    assert preview(client, content).status_code == 409
    assert target.get_segments(tid) == []


def test_no_match_and_same_name_different_bytes_are_rejected(shared, tmp_path):
    _, _, target, tid, client, _ = shared
    with target.connect() as connection:
        connection.execute("UPDATE videos SET content_hash = ? WHERE id = ?", ("f" * 64, tid))
    assert preview(client, exported(shared)).status_code == 404
    assert target.get_segments(tid) == []


@pytest.mark.parametrize("status", ["queued", "running", "resource_paused"])
@pytest.mark.parametrize("kind", ["video", "batch-id", "batch-path", "batch-hash"])
def test_occupied_video_is_protected_including_entire_batch_queue(shared, status, kind):
    _, _, target, tid, client, _ = shared
    content = exported(shared)
    plan = preview(client, content).json()
    target.create_job("occupied", "video_process" if kind == "video" else "batch_video_process",
                      tid if kind == "video" else None)
    entry = {"video_id": tid} if kind == "batch-id" else (
        {"source_path": target.get_video(tid)["video_path"]} if kind == "batch-path" else
        {"content_hash": target.get_video(tid)["content_hash"]})
    target.update_job("occupied", status=status, request_json=json.dumps({"entries": [entry]}))
    assert not preview(client, content).json()["can_import"]
    assert commit(client, content, plan).status_code == 409
    assert target.get_segments(tid) == []
    target.update_job("occupied", status="interrupted")
    assert commit(client, content, plan).status_code == 200


def test_other_video_job_does_not_block_import_and_migration_does(shared):
    _, _, target, tid, client, application = shared
    content = exported(shared)
    plan = preview(client, content).json()
    application.state.storage_migrating.set()
    assert commit(client, content, plan).status_code == 409
    application.state.storage_migrating.clear()
    target.create_job("other", "video_process", None)
    assert commit(client, content, plan).status_code == 200
    target.update_job("other", status="interrupted")


def test_commit_rolls_back_all_tables_on_database_failure(shared):
    _, _, target, tid, client, _ = shared
    package = sharing.decode_package(exported(shared))
    with target.connect() as connection:
        connection.execute("""CREATE TRIGGER fail_share BEFORE INSERT ON video_markers
            BEGIN SELECT RAISE(ABORT, 'fixture failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        sharing.import_package(target, package, expected_hash=sharing.package_digest(package), expected_video_id=tid)
    assert target.get_segments(tid) == []
    assert target.list_recall_schemes() == []
    assert target.get_analysis_run(tid, "low_recall") is None
    assert target.get_video(tid)["status"] == "uploaded"
    with target.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM video_share_imports").fetchone()[0] == 0


@pytest.mark.parametrize("change", [
    lambda p: p.update(version=2),
    lambda p: p.update(version=True),
    lambda p: p.update(video_path="C:/private"),
    lambda p: p["video"].update(sha256="invalid"),
    lambda p: p["subtitles"][0].update(start_ms=-1),
    lambda p: p["subtitles"][0].update(end_ms=20_000),
    lambda p: p["subtitles"][0].update(start_ms=1, end_ms=0),
    lambda p: p["subtitles"].append(p["subtitles"][0]),
    lambda p: p["analysis_runs"].append(p["analysis_runs"][0]),
    lambda p: p["markers"].append(p["markers"][0]),
    lambda p: p["markers"][0].update(analysis_mode="custom_missing"),
    lambda p: p["markers"][0].update(user_start_ms=10_001),
    lambda p: p["markers"][0].update(confidence=float("nan")),
    lambda p: p["markers"][0].update(importance="execute"),
    lambda p: p["subtitles"][0]["words"][0].update(end=11),
])
def test_invalid_packages_never_write_data(shared, change):
    _, _, target, tid, client, _ = shared
    payload = json.loads(exported(shared))
    change(payload)
    response = preview(client, json.dumps(payload, ensure_ascii=False).encode())
    assert response.status_code == 400, response.text
    assert target.get_segments(tid) == [] and target.list_recall_schemes() == []


def test_truncated_empty_and_oversized_files_are_rejected(shared, monkeypatch):
    *_, client, _ = shared
    for data in (b"", b"{", b"not a share file"):
        assert preview(client, data).status_code == 400
    monkeypatch.setattr(sharing, "MAX_SHARE_BYTES", 10)
    assert preview(client, b"01234567890").status_code == 413


def test_export_api_blocks_incomplete_missing_and_occupied_video(shared):
    source, sid, *_ = shared
    application = api_main.create_app(source)
    try:
        client = TestClient(application)
        response = client.get(f"/api/videos/{sid}/study-share")
        assert response.status_code == 200
        assert ".studyshare" in response.headers["content-disposition"]
        assert response.headers["cache-control"] == "no-store"
        source.create_job("busy", "video_process", sid)
        assert client.get(f"/api/videos/{sid}/study-share").status_code == 409
        source.update_job("busy", status="interrupted")
        source.set_status(sid, "transcribed")
        assert client.get(f"/api/videos/{sid}/study-share").status_code == 409
        assert client.get("/api/videos/999/study-share").status_code == 404
    finally:
        application.state.jobs.shutdown(wait=True)


def test_existing_asr_rounding_and_end_of_video_jump_are_shareable(shared):
    source, sid, target, tid, client, _ = shared
    source.mark_transcribed(sid, [
        TranscriptSegment(1, 9000, 10_001, "保留舍入时间", [{"word": "时间", "start": 9., "end": 10.001}]),
        TranscriptSegment(2, 10_000, 10_000, "零时长字幕"),
    ])
    marker = source.list_markers(sid)[0]
    source.set_marker_jump_time(marker["id"], 10_000)
    source.set_status(sid, "review_ready")
    content = exported(shared)
    plan = preview(client, content).json()
    assert commit(client, content, plan).status_code == 200
    assert target.get_segments(tid) == source.get_segments(sid)
    assert target.list_markers(tid)[0]["user_start_ms"] == 10_000


def test_import_receipt_survives_recycle_restore_and_is_cleared_by_retranscription(shared, tmp_path):
    _, _, target, tid, client, _ = shared
    content = exported(shared)
    plan = preview(client, content).json()
    assert commit(client, content, plan).status_code == 200
    trash = tmp_path / "trash"
    target.trash_video(tid, trash)
    assert preview(client, content).status_code == 404
    target.undo_latest_recycle(trash)
    assert preview(client, content).json()["already_imported"]
    target.replace_transcript_for_reanalysis(tid, [TranscriptSegment(1, 0, 1000, "我的新字幕")], "new-engine")
    rechecked = preview(client, content).json()
    assert not rechecked["already_imported"] and not rechecked["can_import"]
    assert commit(client, content, plan).status_code == 409
    assert target.get_segments(tid)[0].text == "我的新字幕"


@pytest.fixture
def sender_export(shared, monkeypatch):
    source, sid, *_ = shared
    for name in ("process_video_once", "process_saved_analysis_once", "run_transcription_task"):
        monkeypatch.setattr(api_main, name, lambda *a, **kw: pytest.fail("Sharing must not start processing"))
    application = api_main.create_app(source)
    try:
        yield source, sid, TestClient(application), f"/api/videos/{sid}/study-share"
    finally:
        application.state.jobs.shutdown(wait=True)


def export_request(plan, consent=False):
    return {"library_id": plan["library_id"], "snapshot_id": plan["snapshot_id"],
            "allow_omitting_questions": consent}


def test_desktop_preflight_matches_old_question_free_export(sender_export):
    source, sid, client, url = sender_export
    preview = client.get(url + "/preview")
    plan = preview.json()
    assert preview.headers["cache-control"] == "no-store"
    assert plan["video_id"] == sid and plan["can_export"] and not plan["requires_consent"]
    assert (plan["subtitle_count"], plan["marker_count"], plan["question_count"]) == (2, 2, 0)
    assert client.get(url + "/preview").json()["snapshot_id"] == plan["snapshot_id"]
    legacy = sharing.decode_package(client.get(url).content)
    new = sharing.decode_package(client.post(url, json=export_request(plan)).content)
    assert new.model_dump(exclude={"exported_at"}) == legacy.model_dump(exclude={"exported_at"})
    assert source.list_active_jobs() == []


@pytest.mark.parametrize("kind", ["manual_without_run", "analysis", "both", "only_excluded"])
def test_question_omission_requires_explicit_snapshot_consent_and_roundtrips(shared, sender_export, kind):
    source, sid, client, url = sender_export
    _, _, target, tid, recipient, _ = shared
    manual = int(kind in ("manual_without_run", "both"))
    auto = int(kind in ("analysis", "both"))
    if manual:
        source.create_manual_question(sid, 1100)
    if auto:
        source.set_analysis_run(sid, "question_extraction", "completed", 1)
        source.add_marker(sid, 0, 1500, "题卡专用标题", "不传的解答", "", "题卡定位", .9, "question_extraction")
    excluded = source.create_manual_question(sid, 2700)["id"]
    source.set_marker_review_status(excluded, "excluded")
    # Genuine subtitle text still appears, even when it literally contains a question.
    with source.connect() as c:
        c.execute("UPDATE video_transcript_segments SET text='老师：第一题该怎么算？' WHERE video_id=? AND segment_id=1", (sid,))
    plan = client.get(url + "/preview").json()
    assert (plan["can_export"], plan["requires_consent"]) == (True, True)
    assert (plan["question_count"], plan["manual_question_count"], plan["excluded_question_count"]) == (manual + auto, manual, 1)
    assert (plan["subtitle_count"], plan["marker_count"]) == (2, 2)
    for params in ({}, export_request(plan, True)):
        blocked = client.get(url, params=params)
        assert blocked.status_code == 409 and "预检" in blocked.json()["detail"]
        assert "content-disposition" not in blocked.headers
    assert client.post(url, json=export_request(plan)).status_code == 409
    assert client.post(url, json={**export_request(plan), "allow_omitting_questions": "true"}).status_code == 422
    assert client.post(url, json={"allow_omitting_questions": True}).status_code == 422
    with pytest.raises(sharing.ShareError, match="明确确认"):
        sharing.export_package(source, sid)
    result = client.post(url, json=export_request(plan, True))
    assert result.status_code == 200
    raw = json.loads(result.content)
    assert set(raw) == {"format", "version", "exported_at", "video", "transcription_model", "subtitles", "markers", "analysis_runs"}
    assert "老师：第一题该怎么算？" == raw["subtitles"][0]["text"] and len(raw["markers"]) == 2
    assert not any(x in result.text for x in ("题卡专用标题", "不传的解答", "question_extraction", "MANUAL-question", "snapshot_id"))
    received = preview(recipient, result.content).json()
    assert commit(recipient, result.content, received).status_code == 200
    assert len(target.list_markers(tid)) == 2 and len(target.get_segments(tid)) == 2
    assert source.list_active_jobs() == target.list_active_jobs() == []


@pytest.mark.parametrize("reason", ["question_only", "no_transcript", "unknown_run", "unknown_marker", "unfinished_points"])
def test_unrepresentable_desktop_source_never_generates_a_file(sender_export, reason):
    source, sid, client, url = sender_export
    source.create_manual_question(sid, 100)
    with source.connect() as c:
        if reason == "question_only":
            c.execute("DELETE FROM video_markers WHERE video_id=? AND analysis_mode!='question_extraction'", (sid,))
            c.execute("DELETE FROM video_analysis_runs WHERE video_id=?", (sid,))
        elif reason == "no_transcript":
            c.execute("DELETE FROM video_transcript_segments WHERE video_id=?", (sid,))
        elif reason == "unknown_run":
            c.execute("UPDATE video_analysis_runs SET analysis_mode='future_mode' WHERE analysis_mode='low_recall'")
        elif reason == "unknown_marker":
            c.execute("UPDATE video_markers SET analysis_mode='future_mode' WHERE analysis_mode='medium_recall'")
        else:
            c.execute("UPDATE video_analysis_runs SET status='failed' WHERE analysis_mode='medium_recall'")
    if reason == "question_only":
        source.set_analysis_run(sid, "question_extraction", "completed", 1)
    plan = client.get(url + "/preview").json()
    assert not plan["can_export"] and plan["snapshot_id"] is None and plan["question_count"] == 1
    expected = {"question_only": "没有已完成的普通召回", "no_transcript": "没有字幕",
                "unknown_run": "未知分析模式", "unknown_marker": "未知分析模式", "unfinished_points": "缺少已完成召回"}[reason]
    assert expected in plan["block_reason"] and expected in client.get(url).json()["detail"]
    assert client.post(url, json={**export_request(plan, True), "snapshot_id": "a"*64}).status_code == 409
    if reason == "question_only":
        # This desktop guard does not change the behavior of the separate, existing USB v1 path.
        assert sharing.decode_package(sharing.export_package(source, sid, transfer=True)).analysis_runs[0].analysis_mode == "medium_recall"


def test_completed_real_zero_point_scheme_is_not_synthesized(sender_export):
    source, sid, client, url = sender_export
    with source.connect() as c:
        c.execute("DELETE FROM video_markers WHERE video_id=?", (sid,))
        c.execute("DELETE FROM video_analysis_runs WHERE video_id=? AND analysis_mode!='low_recall'", (sid,))
    source.create_manual_question(sid, 50)
    plan = client.get(url + "/preview").json()
    assert plan["can_export"] and plan["requires_consent"] and plan["marker_count"] == 0
    out = sharing.decode_package(client.post(url, json=export_request(plan, True)).content)
    assert len(out.subtitles) == 2 and not out.markers and [r.analysis_mode for r in out.analysis_runs] == ["low_recall"]


@pytest.mark.parametrize("change", ["new_question", "removed_question", "rename_same_count", "material", "evidence", "subtitle", "point", "file"])
def test_stale_export_consent_is_not_reused(sender_export, change):
    from pathlib import Path
    source, sid, client, url = sender_export
    qid = source.create_manual_question(sid, 2200)["id"]
    plan = client.get(url + "/preview").json()
    if change == "new_question":
        source.create_manual_question(sid, 2250)
    elif change == "removed_question":
        source.set_marker_review_status(qid, "excluded")
    elif change == "rename_same_count":
        source.rename_manual_question(qid, "数量没变，但题卡标题改了")
    elif change == "file":
        Path(source.get_video(sid)["video_path"]).write_bytes(b"other original bytes")
    else:
        with source.connect() as c:
            if change == "material":
                c.execute("INSERT INTO question_materials(marker_id,payload_json) VALUES(?,?)", (qid, '{"text":"改过的题干"}'))
            elif change == "evidence":
                c.execute("INSERT INTO question_visuals VALUES(?,?,?,?)", (qid, sid, "new-choice", '{"binding_mode":"manual"}'))
            elif change == "subtitle":
                c.execute("UPDATE video_transcript_segments SET text='更正字幕' WHERE video_id=? AND segment_id=1", (sid,))
            else:
                c.execute("UPDATE video_markers SET title='考点已修改' WHERE video_id=? AND analysis_mode='medium_recall'", (sid,))
    result = client.post(url, json=export_request(plan, True))
    assert result.status_code == 409 and "content-disposition" not in result.headers
    assert "重新预检" in result.json()["detail"]
    if change != "file":
        fresh = client.get(url + "/preview").json()
        assert fresh["snapshot_id"] != plan["snapshot_id"]
        assert client.post(url, json=export_request(fresh, True)).status_code == 200


def test_confirmation_belongs_to_library_even_with_same_video_id_file_and_data(sender_export, tmp_path):
    source, sid, client, url = sender_export
    source.create_manual_question(sid, 200)
    plan = client.get(url + "/preview").json()
    duplicate = VideoStore(tmp_path / "separate-library.sqlite")
    with source.connect() as src, duplicate.connect() as dest:
        src.backup(dest)
    app2 = api_main.create_app(duplicate)
    try:
        other = TestClient(app2)
        other_plan = other.get(url + "/preview").json()
        assert (other_plan["video_id"], other_plan["question_count"]) == (sid, 1)
        assert other_plan["snapshot_id"] != plan["snapshot_id"]
        assert other.get(url + "/preview", params={"library_id": plan["library_id"]}).status_code == 409
        assert "视频库已切换" in other.post(url, json=export_request(plan, True)).json()["detail"]
        assert other.post(url, json={**export_request(plan, True), "library_id": other_plan["library_id"]}).status_code == 409
    finally:
        app2.state.jobs.shutdown(wait=True)
