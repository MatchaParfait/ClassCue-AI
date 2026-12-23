"""Synthetic, two-library functional tests of the desktop folder exchange."""
from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

import api.main as api_main
from api.study_bundles import Previews
from classcue.core import TranscriptSegment
from classcue.desktop import bundle_format as fmt
from classcue.device_exchange import share
from classcue.video_store import VideoStore

URL = "/api/study-bundles/"


def add(store, directory, folder, name, contents, *, ready):
    path = directory / name
    path.write_bytes(contents)
    vid = store.create_video(store.file_hash(path), name, str(path), "", 10_000,
                             len(contents), path.stat().st_mtime_ns)
    store.set_video_folder(vid, folder)
    if ready:
        store.mark_transcribed(vid, [TranscriptSegment(1, 0, 1000, "这是公开教学示例")])
        store.set_analysis_run(vid, "medium_recall", "completed", 1)
        store.add_marker(vid, 0, 1000, "重点", "", "这是公开教学示例", "重点", .9, "medium_recall")
        store.set_status(vid, "review_ready")
    return vid


@pytest.fixture
def libraries(tmp_path, monkeypatch):
    monkeypatch.setattr(api_main, "DIRECTORY_PROJECT_ROOT", tmp_path / "settings")
    data = []
    for node in ("sender", "receiver"):
        d = tmp_path / node
        d.mkdir()
        store = VideoStore(d / "db.sqlite")
        app = api_main.create_app(store)
        client = TestClient(app)
        root = store.create_folder("课程")
        sub = store.create_folder("第二章", root)
        other = store.create_folder("其他课")
        scope = {"library_id": client.get("/api/health").json()["library_id"], "folder_id": root}
        data.append((store, client, scope, d, sub, other, app))
    yield data
    for *_, app in data:
        app.state.jobs.shutdown(wait=True)


def export(libraries, *, allow=False):
    _, sender, scope, *_ = libraries[0]
    plan = sender.post(URL + "export/preview", json=scope)
    assert plan.status_code == 200, plan.text
    return plan.json(), sender.post(URL + "export/download", json={**scope, "plan_hash": plan.json()["plan_hash"],
                                                                    "allow_partial": allow})


def scan(libraries, data):
    _, target, scope, *_ = libraries[1]
    return target.post(URL + "preview", params=scope, content=data)


def submit(libraries, plan, row, **override):
    _, client, scope, *_ = libraries[1]
    args = {**scope, "token": plan["token"], "bundle_hash": plan["bundle_hash"], "entry_id": row["entry_id"],
            "package_hash": row["package_hash"], "video_id": row["video_id"], **override}
    return client.post(URL + "import", json=args)


def example(libraries):
    source, _, scope, d, sub, other, _ = libraries[0]
    target, _, _, path, target_sub, _, _ = libraries[1]
    a = add(source, d, sub, "lecture.mp4", b"classroom video one", ready=True)
    b = add(target, path, target_sub, "renamed.mp4", b"classroom video one", ready=False)
    add(source, d, other, "outside.mp4", b"other class", ready=True)
    return a, b


def test_sender_reports_manual_and_ai_questions_and_requires_consent(libraries):
    s, client, scope, d, sub, *_ = libraries[0]
    example(libraries)
    for name in ["手动", "AI", "未处理", "未完成方案"]:
        vid = add(s, d, sub, name + ".mp4", name.encode(), ready=name != "未处理")
        if name == "手动":
            s.create_manual_question(vid, 42)
        elif name == "AI":
            s.set_analysis_run(vid, "question_extraction", "completed", 0)
        elif name == "未完成方案":
            s.set_analysis_run(vid, "high_recall", "running", 1)
    plan, response = export(libraries)
    assert response.status_code == 409
    assert [r["status"] for r in plan["entries"]] == ["available", "omitted", "omitted", "omitted", "omitted"]
    assert not any(r["name"] == "outside" for r in plan["entries"])
    assert "题目" in plan["entries"][1]["reason"] and "题目" in plan["entries"][2]["reason"]
    _, response = export(libraries, allow=True)
    assert response.status_code == 200
    manifest = response.json()
    assert manifest["entries"][0]["group"] == ["第二章"]
    assert [r["omitted"] for r in manifest["entries"][1:]] == ["question", "question", "not_ready", "mode"]
    assert all("reason" in r and "studyshare" not in r for r in manifest["entries"][1:])
    item = fmt.read_file(response.content)[0]
    assert b"classroom video one" not in item.raw and str(d).encode() not in response.content
    assert share.decode_package(item.raw).version == 1
    # Changing the selection invalidates explicit partial consent.
    add(s, d, scope["folder_id"], "new.mp4", b"new", ready=False)
    assert client.post(URL + "export/download", json={**scope, "plan_hash":plan["plan_hash"], "allow_partial":True}).status_code == 409


def test_receiver_checks_full_bytes_scope_and_idempotence(libraries):
    _, b = example(libraries)
    s, _, _, d, sub, *_ = libraries[0]
    t, _, _, path, target_sub, other, _ = libraries[1]
    for name in ("otherfolder", "same-name", "existing"):
        add(s, d, sub, name + ".mp4", name.encode(), ready=True)
    add(t, path, other, "outside.mp4", b"otherfolder", ready=False)
    add(t, path, target_sub, "same-name.mp4", b"different file", ready=False)
    conflicting = add(t, path, target_sub, "mine.mp4", b"existing", ready=False)
    t.mark_transcribed(conflicting, [TranscriptSegment(1, 0, 500, "个人字幕")])
    _, content = export(libraries)
    assert content.status_code == 200
    plan = scan(libraries, content.content).json()
    assert [r["status"] for r in plan["entries"]] == ["ready", "unmatched", "unmatched", "conflict"]
    row = plan["entries"][0]
    assert row["video_id"] == b and row["video_name"] == "renamed"
    assert not t.get_segments(b)
    for changed in [{"folder_id": other}, {"library_id":"another-lib"}, {"bundle_hash":"1"*64},
                    {"package_hash":"2"*64}, {"video_id":b+100}]:
        assert submit(libraries, plan, row, **changed).status_code == 409
    assert not t.get_segments(b)
    assert submit(libraries, plan, row).json()["status"] == "imported"
    assert submit(libraries, plan, row).json()["status"] == "already"
    assert scan(libraries, content.content).json()["entries"][0]["status"] == "already"
    assert len(t.get_segments(b)) == 1 and t.get_segments(conflicting)[0].text == "个人字幕"
    with t.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM processing_jobs").fetchone()[0] == 0


@pytest.mark.parametrize("change", ["move", "bytes", "personal", "job", "duration", "registered-size"])
def test_change_after_preview_never_overwrites(libraries, change):
    _, b = example(libraries)
    t, _, _, path, _, other, _ = libraries[1]
    _, response = export(libraries)
    plan = scan(libraries, response.content).json()
    if change == "move":
        t.set_video_folder(b, other)
    elif change == "bytes":
        (path / "renamed.mp4").write_bytes(b"different bytes")
    elif change == "personal":
        t.create_manual_question(b, 5)
    elif change == "job":
        t.create_job("busy", "video_process", b)
    elif change in ("duration", "registered-size"):
        column = "duration_ms" if change == "duration" else "source_size"
        with t.connect() as con:
            con.execute(f"UPDATE videos SET {column}={column}+1 WHERE id=?", (b,))
    assert submit(libraries, plan, plan["entries"][0]).status_code == 409
    assert t.get_segments(b) == []
    with t.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM video_share_imports").fetchone()[0] == 0


def test_expired_or_evicted_readonly_preview_reopens_original(libraries, monkeypatch):
    _, b = example(libraries)
    monkeypatch.setattr(Previews, "MAX_COUNT", 1)
    _, response = export(libraries)
    first = scan(libraries, response.content).json()
    second = scan(libraries, response.content).json()
    assert submit(libraries, first, first["entries"][0]).status_code == 409
    assert submit(libraries, second, second["entries"][0]).json()["status"] == "imported"
    monkeypatch.setattr(Previews, "TTL", 0)
    expired = scan(libraries, response.content).json()
    assert expired["entries"][0]["status"] == "already"
    assert submit(libraries, expired, expired["entries"][0]).status_code == 409
    assert len(libraries[1][0].get_segments(b)) == 1


def test_per_item_version_and_checksum_error_leave_good_rows_usable(libraries):
    example(libraries)
    _, response = export(libraries)
    manifest = response.json()
    original = manifest["entries"][0]
    manifest["entries"] += [{**original, "id":"v2", "inner_version":2},
                            {**original, "id":"v3", "package_sha256":"0"*64}]
    plan = scan(libraries, fmt.encoded(manifest)).json()
    assert [r["status"] for r in plan["entries"]] == ["ready", "unsupported", "invalid"]
    assert plan["entries"][1]["inner_version"] == 2
    assert submit(libraries, plan, plan["entries"][0]).json()["status"] == "imported"


def test_bounded_format_on_ordinary_fixture(libraries, monkeypatch):
    example(libraries)
    _, response = export(libraries)
    manifest = response.json()
    original = manifest["entries"][0]
    assert scan(libraries, fmt.encoded({**manifest, "version":2})).status_code == 400
    manifest["entries"].append({**original, "id":"v2"})
    assert [r["status"] for r in scan(libraries, fmt.encoded(manifest)).json()["entries"]] == ["duplicate", "duplicate"]
    with monkeypatch.context() as m:
        m.setattr(fmt, "MAX_ITEMS", 1)
        assert scan(libraries, fmt.encoded(manifest)).status_code == 413
    with monkeypatch.context() as m:
        m.setattr(fmt, "MAX_DECODED", 1)
        assert scan(libraries, response.content).status_code == 413
    with monkeypatch.context() as m:
        m.setattr(fmt, "MAX_FILE", 1)
        assert scan(libraries, response.content).status_code == 413
    with monkeypatch.context() as m:
        m.setattr(share, "MAX_SHARE_BYTES", 1)
        assert scan(libraries, response.content).json()["entries"][0]["status"] == "invalid"


def test_read_snapshot_guards_receiver_membership_at_transaction_boundary(libraries, monkeypatch):
    _, b = example(libraries)
    t, _, _, _, _, other, _ = libraries[1]
    _, response = export(libraries)
    plan = scan(libraries, response.content).json()
    verify = share.verify_video

    def move_after_hash(store, video, expected):
        verify(store, video, expected)
        store.set_video_folder(b, other)

    monkeypatch.setattr(share, "verify_video", move_after_hash)
    assert submit(libraries, plan, plan["entries"][0]).status_code == 409
    assert t.get_segments(b) == []


def request_page(libraries, plan, kind, offset, **override):
    _, client, scope, *_ = libraries[1]
    return client.post(URL + "receiver-page", json={**scope, "token": plan["token"], "bundle_hash": plan["bundle_hash"],
                                                     "kind": kind, "offset": offset, **override})


def test_two_sided_missing_scope_unknowns_and_exact_hash_read_set(libraries, monkeypatch):
    from classcue.desktop import bundle_inventory as inventory

    example(libraries)
    s, _, _, d, sub, *_ = libraries[0]
    t, _, _, path, tsub, outside, _ = libraries[1]
    for name in ("absent", "manual", "future", "damaged", "dupe"):
        vid = add(s, d, sub, name + ".mp4", name.encode(), ready=True)
        if name == "manual":
            s.create_manual_question(vid, 5)
    for name in ("manual", "future", "damaged", "dupe"):
        add(t, path, tsub, "local-" + name + ".mp4", name.encode(), ready=False)
    # Same filename, different bytes. A matching registered video outside the selection is not a target.
    add(t, path, tsub, "absent.mp4", b"unrelated local recording", ready=False)
    add(t, path, outside, "outside.mp4", b"absent", ready=False)
    bad = add(t, path, tsub, "old-registry.mp4", b"legacy fixture", ready=False)
    secondary = add(t, path, tsub, "secondary.mp4", b"secondary fixture", ready=False)
    with t.connect() as con:
        con.execute("UPDATE videos SET content_hash = 'legacy-unknown' WHERE id=?", (bad,))
        con.execute("UPDATE videos SET is_secondary = 1 WHERE id=?", (secondary,))
    _, content = export(libraries, allow=True)
    manifest = content.json()
    by_name = {r["name"]:r for r in manifest["entries"]}
    by_name["future"]["inner_version"] = 2
    by_name["damaged"]["package_sha256"] = "0" * 64
    manifest["entries"].append({**by_name["dupe"], "id":"v200"})
    reads, file_hash = [], t.file_hash
    def counted(p):
        reads.append(p.name)
        return file_hash(p)
    monkeypatch.setattr(t, "file_hash", counted)
    monkeypatch.setattr(inventory, "PAGE_SIZE", 2)
    plan = scan(libraries, fmt.encoded(manifest)).json()
    assert [r["status"] for r in plan["entries"]] == ["ready","unmatched","omitted","unsupported","invalid","duplicate","duplicate"]
    assert reads == ["renamed.mp4"]  # No read of any unmatched/unknown/duplicate/reverse-listed file.
    local = plan["receiver"]
    assert local["unverifiable_package_entries"] == 3
    assert local["unpaired"]["total"] == 4 and len(local["unpaired"]["items"]) == 2
    second = request_page(libraries, plan, "unpaired", 2).json()
    both = local["unpaired"]["items"] + second["items"]
    assert {v["name"] for v in both} == {"local-manual","local-future","local-damaged","absent"}
    assert all(v["group"] == ["第二章"] and set(v) == {"video_id","name","group"} for v in both)
    assert local["invalid_registration"]["items"] == [{"video_id":bad,"name":"old-registry","group":["第二章"]}]
    assert reads == ["renamed.mp4"]
    for override in ({"folder_id":outside}, {"library_id":"unrelated-lib"}, {"bundle_hash":"0"*64}, {"token":"other"}):
        assert request_page(libraries, plan, "unpaired", 0, **override).status_code == 409
    assert not t.get_segments(bad)
    with t.connect() as con:
        assert con.execute("SELECT count(*) FROM processing_jobs").fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM video_share_imports").fetchone()[0] == 0


def test_receiver_pages_beyond_sender_limit_without_opening_unpaired_files(libraries):
    example(libraries)
    t, _, _, _, sub, *_ = libraries[1]
    with t.connect() as con:
        con.executemany("""INSERT INTO videos(content_hash,filename,video_path,audio_path,library_folder_id)
            VALUES (?,?,'offline registration','',?)""", [(fmt.digest(f"v{i}".encode()),f"local-{i}",sub) for i in range(261)])
    _, content = export(libraries)
    plan = scan(libraries, content.content).json()
    assert plan["receiver"]["unpaired"]["total"] == 261
    pages = [request_page(libraries, plan, "unpaired", offset).json() for offset in range(0,261,50)]
    assert all(p["total"] == 261 for p in pages)
    assert len({v["video_id"] for p in pages for v in p["items"]}) == 261


@pytest.mark.parametrize(("case","expected"), [
    ("duration","metadata_conflict"), ("manifest-size","metadata_conflict"), ("registered-size","metadata_conflict"),
    ("changed-file","unverified"), ("offline-file","unverified"),
])
def test_diagnostics_separate_verified_metadata_conflict_from_unverified_bytes(libraries, monkeypatch, case, expected):
    _, vid = example(libraries)
    t, _, _, d, *_ = libraries[1]
    _, content = export(libraries)
    data = content.content
    path = d / "renamed.mp4"
    if case == "manifest-size":
        item = fmt.read_file(data)[0]
        pkg = share.decode_package(item.raw)
        pkg = pkg.model_copy(update={"video":pkg.video.model_copy(update={"size":pkg.video.size + 1})})
        raw = share.encode_package(pkg)
        from dataclasses import replace
        data = fmt.build_file([replace(item, raw=raw, package_hash=fmt.digest(raw))])
    elif case in ("duration","registered-size"):
        field = "duration_ms" if case == "duration" else "source_size"
        with t.connect() as con:
            con.execute(f"UPDATE videos SET {field}={field}+1 WHERE id=?", (vid,))
    elif case == "changed-file":
        path.write_bytes(b"different local file")
    else:
        path.rename(d / "offline.mp4")
    hashes, original_hash = [], t.file_hash
    def counted(p):
        value = original_hash(p); hashes.append(value); return value
    monkeypatch.setattr(t, "file_hash", counted)
    plan = scan(libraries, data).json()
    row = plan["entries"][0]
    assert row["status"] == expected and plan["receiver"]["unpaired"]["total"] == 0
    item = fmt.read_file(data)[0]
    if expected == "metadata_conflict":
        assert hashes == [item.video_hash]
        assert "整文件 SHA-256 已确认相同" in row["reason"] and "不必重复导入" in row["reason"]
        assert ("时长" if case == "duration" else "大小") in row["reason"]
    else:
        assert hashes != [item.video_hash]
        assert "本次未能验证" in row["reason"] and "已确认相同" not in row["reason"]
    assert submit(libraries, plan, {**row, "video_id":vid, "package_hash":item.package_hash}).status_code == 409
    assert not t.get_segments(vid)


@pytest.mark.parametrize("mode", ["export-preview","export-download","receive-preview"])
def test_cancelling_heavy_operations_stops_at_one_video_and_bounds_reopen(libraries, monkeypatch, mode):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    example(libraries)
    s, _, _, d, sub, *_ = libraries[0]
    t, _, _, path, target_sub, *_ = libraries[1]
    add(s, d, sub, "second.mp4", b"second", ready=True)
    add(t, path, target_sub, "second.mp4", b"second", ready=False)
    plan, downloaded = export(libraries)
    idx = int(mode == "receive-preview")
    store, client, scope, _, _, wrong_folder, _ = libraries[idx]
    entered, release, reads = Event(), Event(), []
    original_hash = store.file_hash
    def slow(p):
        reads.append(p.name)
        entered.set()
        assert release.wait(8)
        return original_hash(p)
    monkeypatch.setattr(store, "file_hash", slow)
    def operation(scan_id):
        args = {**scope, "scan_id":scan_id}
        if mode == "receive-preview":
            return client.post(URL + "preview", params=args, content=downloaded.content)
        if mode == "export-download":
            return client.post(URL + "export/download", json={**args, "plan_hash":plan["plan_hash"]})
        return client.post(URL + "export/preview", json=args)
    key = "synthetic-scan-key-1"
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(operation, key)
        try:
            assert entered.wait(5)
            assert client.post(URL+"cancel", json={**scope, "folder_id":wrong_folder, "scan_id":key}).json() == {"stopping":False}
            assert operation("synthetic-other-1").status_code == 409
            assert client.post(URL+"cancel", json={**scope,"scan_id":key}).json() == {"stopping":True}
            assert operation("synthetic-other-2").status_code == 409  # Still reading first file.
            assert client.get("/api/health").status_code == 200
        finally:
            release.set()
        cancelled = first.result(timeout=8)
    assert cancelled.status_code == 409 and "取消" in cancelled.json()["detail"]
    assert len(reads) == 1
    # A cancel which arrived before a new HTTP scan request cannot accidentally start that scan.
    early = "synthetic-early-1"
    client.post(URL+"cancel",json={**scope, "scan_id":early})
    assert operation(early).status_code == 409 and len(reads) == 1
    assert operation("synthetic-retry-1").status_code == 200 and len(reads) == 3
    with store.connect() as con:
        assert con.execute("SELECT count(*) FROM video_share_imports").fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM processing_jobs").fetchone()[0] == 0


def test_real_loopback_disconnect_stops_after_inflight_hash_without_explicit_cancel(libraries, monkeypatch):
    import http.client
    import json
    import socket
    from threading import Event, Thread
    from time import monotonic, sleep
    import uvicorn
    from api.study_bundle_scans import ScanLane

    s, _, scope, d, sub, _, app = libraries[0]
    for n in ("first","second"):
        add(s, d, sub, n+".mp4", n.encode(), ready=True)
    entered, release, finished, reads, scans = Event(), Event(), Event(), [], []
    original_hash, original_begin, original_finish = s.file_hash, ScanLane._begin, ScanLane._finish
    def begin(lane, *args):
        scan_job = original_begin(lane, *args); scans.append(scan_job); return scan_job
    def end(lane, job):
        original_finish(lane, job); finished.set()
    def slow(p):
        reads.append(p.name); entered.set()
        assert release.wait(8)
        return original_hash(p)
    monkeypatch.setattr(ScanLane, "_begin", begin)
    monkeypatch.setattr(ScanLane, "_finish", end)
    monkeypatch.setattr(s, "file_hash", slow)
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error", access_log=False))
    with socket.create_server(("127.0.0.1", 0)) as listener:
        thread = Thread(target=server.run, kwargs={"sockets":[listener]}, daemon=True)
        thread.start()
        conn = http.client.HTTPConnection("127.0.0.1", listener.getsockname()[1], timeout=5)
        try:
            timeout = monotonic() + 5
            while not server.started and monotonic() < timeout:
                sleep(.01)
            assert server.started
            conn.request("POST", URL+"export/preview", body=json.dumps(scope), headers={"Content-Type":"application/json"})
            assert entered.wait(5)
            conn.close()  # Window lost; no /cancel request is sent.
            assert scans[0].stopped.wait(5)
            release.set()
            assert finished.wait(5)
            assert reads == ["first.mp4"]
        finally:
            conn.close(); release.set(); server.should_exit = True; thread.join(6)
    assert not thread.is_alive()


def test_long_lecture_explains_existing_inner_limit_in_sender_manifest(libraries):
    example(libraries)
    s, _, _, folder, sub, *_ = libraries[0]
    vid = add(s, folder, sub, "90-minutes.mp4", b"long lecture fixture", ready=True)
    with s.connect() as conn:
        conn.execute("UPDATE videos SET duration_ms=? WHERE id=?", (90*60*1000, vid))
    plan, download = export(libraries, allow=True)
    omitted = next(r for r in plan["entries"] if r["name"] == "90-minutes")
    assert omitted["status"] == "omitted" and "60 分钟" in omitted["reason"]
    assert next(r for r in download.json()["entries"] if r["name"] == "90-minutes")["omitted"] == "video_limits"
