"""A recall point can own question material without being a question-extraction marker."""
from types import SimpleNamespace

import pytest

import api.main as api_main
from tests.test_question_analysis import add_slide
from tests.test_study_share import commit, export_request, preview, sender_export, shared


def point_id(source, video_id, mode="medium_recall"):
    return next(m["id"] for m in source.list_markers(video_id) if m["analysis_mode"] == mode)


def test_attached_question_material_is_not_an_invisible_omission(shared, sender_export):
    source, video_id, client, url = sender_export
    _, _, target, tid, recipient, _ = shared
    marker = point_id(source, video_id)
    qurl = f"/api/markers/{marker}/question"
    assert client.put(qurl, json={"text": "仅在普通考点上的附题原文"}).status_code == 200
    plan = client.get(url + "/preview").json()
    assert plan["marker_count"] == 2 and plan["question_count"] == 0
    assert plan["attached_question_marker_count"] == 1 and plan["requires_consent"]
    for response in (client.get(url), client.post(url, json=export_request(plan))):
        assert response.status_code == 409 and "content-disposition" not in response.headers
        assert "普通考点" in response.json()["detail"]
    blob = client.post(url, json=export_request(plan, True))
    assert blob.status_code == 200 and "仅在普通考点上的附题原文" not in blob.text
    assert len(blob.json()["markers"]) == 2
    imported = preview(recipient, blob.content).json()
    assert commit(recipient, blob.content, imported).status_code == 200
    assert len(target.list_markers(tid)) == 2
    assert client.get(qurl).json()["material"]["text"] == "仅在普通考点上的附题原文"
    assert not source.list_active_jobs() and not target.list_active_jobs()
    assert client.put(qurl, json={"text": "改过但仍为一个普通考点"}).status_code == 200
    assert client.post(url, json=export_request(plan, True)).status_code == 409
    assert client.put(qurl, json={"text": ""}).status_code == 200
    assert not client.get(url + "/preview").json()["requires_consent"]


def test_distinct_ordinary_owners_include_stored_evidence_not_just_material_rows(sender_export):
    source, video_id, client, url = sender_export
    marker = point_id(source, video_id)
    with source.connect() as db:
        other = db.execute("SELECT id FROM video_markers WHERE video_id=? AND review_status='excluded'", (video_id,)).fetchone()[0]
        db.execute("INSERT INTO question_visuals VALUES(?,?,?,?)", (marker, video_id, "visual", "{}"))
        db.execute("INSERT INTO question_analyses(id,marker_id,video_id,input_hash,payload_json) VALUES(?,?,?,?,?)",
                   ("analysis", marker, video_id, "synthetic", "{}"))
        db.execute("INSERT INTO question_analyses(id,marker_id,video_id,input_hash,payload_json) VALUES(?,?,?,?,?)",
                   ("excluded", other, video_id, "synthetic", "{}"))
    assert client.put(f"/api/markers/{marker}/question", json={"text":"一组附题"}).status_code == 200
    source.create_manual_question(video_id, 1250)
    plan = client.get(url + "/preview").json()
    assert plan["attached_question_marker_count"] == 2   # two owners, not four rows
    assert plan["question_count"] == 1 and plan["marker_count"] == 2


@pytest.mark.parametrize("change", ["row_removed", "row_hash", "row_time", "file_removed", "file_replaced"])
@pytest.mark.parametrize("owner", ["ordinary", "question"])
def test_changed_selected_slide_invalidates_scope_even_if_material_text_is_identical(sender_export, change, owner):
    source, video_id, client, url = sender_export
    marker = (point_id(source, video_id) if owner == "ordinary" else source.create_manual_question(video_id, 2200)["id"])
    root = api_main.asr_storage.slide_directory(api_main.DIRECTORY_PROJECT_ROOT, source.path.parent)
    key = add_slide(SimpleNamespace(store=source), video_id, root)
    assert client.put(f"/api/markers/{marker}/question", json={"slide_ids": [key]}).status_code == 200
    assert client.get(f"/api/videos/{video_id}/slides/{key}/image").status_code == 200
    plan = client.get(url + "/preview").json()
    assert plan["can_export"] and plan["requires_consent"]
    if change in {"row_removed", "row_hash", "row_time"}:
        with source.connect() as db:
            if change == "row_removed":
                db.execute("DELETE FROM video_slides WHERE id=?", (key,))
            elif change == "row_hash":
                db.execute("UPDATE video_slides SET image_hash=? WHERE id=?", ("c" * 64, key))
            else:
                db.execute("UPDATE video_slides SET representative_ms=representative_ms+1 WHERE id=?", (key,))
    elif change == "file_removed":
        (root / "synthetic.png").unlink()
    else:
        (root / "synthetic.png").write_bytes(b"changed test fixture")
    response = client.post(url, json=export_request(plan, True))
    assert response.status_code == 409 and "重新预检" in response.text and "content-disposition" not in response.headers
    fresh = client.get(url + "/preview").json()
    assert fresh["snapshot_id"] != plan["snapshot_id"] and fresh["requires_consent"]
    assert client.post(url, json=export_request(fresh, True)).status_code == 200


def test_unselected_ppt_changes_do_not_invalidate_a_plan(sender_export):
    source, video_id, client, url = sender_export
    marker = point_id(source, video_id)
    assert client.put(f"/api/markers/{marker}/question", json={"text": "无图的附题"}).status_code == 200
    plan = client.get(url + "/preview").json()
    root = api_main.asr_storage.slide_directory(api_main.DIRECTORY_PROJECT_ROOT, source.path.parent)
    add_slide(SimpleNamespace(store=source), video_id, root)
    assert client.get(url + "/preview").json()["snapshot_id"] == plan["snapshot_id"]
    assert client.post(url, json=export_request(plan, True)).status_code == 200


@pytest.mark.parametrize("change", ["capture_missing", "ppt_reextracted"])
def test_manual_visual_binding_tracks_both_copied_capture_and_live_ppt(sender_export, change):
    from classcue.question_evidence.captures import QuestionCaptures

    source, video_id, client, url = sender_export
    marker = source.create_manual_question(video_id, 1800)["id"]
    qurl = f"/api/markers/{marker}/question"
    root = api_main.asr_storage.slide_directory(api_main.DIRECTORY_PROJECT_ROOT, source.path.parent)
    slide = add_slide(SimpleNamespace(store=source), video_id, root)
    bind = client.put(qurl + "/visual/binding", json={"slide_id": slide})
    assert bind.status_code == 200
    capture = bind.json()["binding"]["capture_id"]
    material = client.get(qurl).json()["material"]
    assert material["slide_ids"] == [] and capture in material["capture_ids"]
    plan = client.get(url + "/preview").json()
    assert plan["can_export"] and plan["requires_consent"]
    if change == "capture_missing":
        QuestionCaptures(source).path(capture).unlink()   # disposable library only
        assert client.get(qurl + "/visual").json()["binding"]["missing"]
    else:
        fresh_slide = add_slide(SimpleNamespace(store=source), video_id, root)
        assert fresh_slide != slide
        assert QuestionCaptures(source).path(capture).is_file()
        assert client.get(qurl + "/visual").json()["stale"]
    blocked = client.post(url, json=export_request(plan, True))
    assert blocked.status_code == 409 and "重新预检" in blocked.text and "content-disposition" not in blocked.headers
    fresh = client.get(url + "/preview").json()
    assert fresh["snapshot_id"] != plan["snapshot_id"]
    assert client.post(url, json=export_request(fresh, True)).status_code == 200
