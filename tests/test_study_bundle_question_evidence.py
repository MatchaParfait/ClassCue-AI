"""Guard unsupported v1 material using the real single-marker edit and folder export routes."""

import pytest

from classcue.desktop import bundle_format as fmt
from tests.test_study_bundles import URL, add, export, libraries


def test_attached_question_blocks_stale_download_and_requires_skipping_the_whole_affected_course(libraries):
    store, client, scope, root, sub, *_ = libraries[0]
    attached = add(store, root, sub, "有附题.mp4", b"attached", ready=True)
    add(store, root, sub, "无附题.mp4", b"clean", ready=True)
    marker = store.list_markers(attached)[0]["id"]
    before = client.post(URL + "export/preview", json=scope).json()
    qurl = f"/api/markers/{marker}/question"
    assert client.put(qurl, json={"text": "只存在于普通考点上的题干"}).status_code == 200
    stale = client.post(URL + "export/download", json={**scope, "plan_hash": before["plan_hash"], "allow_partial": True})
    assert stale.status_code == 409 and not stale.headers.get("content-disposition")
    plan, out = export(libraries)
    assert [(r["status"],r["name"]) for r in plan["entries"]] == [("omitted","有附题"), ("available","无附题")]
    assert "题目" in plan["entries"][0]["reason"]
    assert out.status_code == 409
    _, out = export(libraries, allow=True)
    assert out.status_code == 200
    skip, good = fmt.read_file(out.content)
    assert skip.status == "omitted" and skip.code == "question" and not skip.raw
    assert good.status == "available" and good.raw
    assert "只存在于普通考点上的题干" not in out.text
    assert client.get(qurl).json()["material"]["text"] == "只存在于普通考点上的题干"
    assert client.put(qurl, json={"text": ""}).status_code == 200
    assert export(libraries)[1].status_code == 200


@pytest.mark.parametrize("kind", ["analysis","visual","capture","selected_slide","unknown"])
def test_no_download_when_every_course_would_lose_evidence(libraries, kind):
    store, client, _, root, sub, *_ = libraries[0]
    vid = add(store, root, sub, "附件测试.mp4", b"evidence", ready=True)
    item = store.list_markers(vid)[0]["id"]
    store.set_marker_review_status(item, "excluded")
    with store.connect() as conn:
        if kind == "analysis":
            conn.execute("INSERT INTO question_analyses(id,marker_id,video_id,input_hash,payload_json) VALUES(?,?,?,?,?)",
                         ("analysis", item, vid, "synthetic", "{}"))
        elif kind == "visual":
            conn.execute("INSERT INTO question_visuals VALUES(?,?,?,?)", (item,vid,"visual","{}"))
        elif kind == "capture":
            conn.execute("INSERT INTO question_captures(id,marker_id,video_id,captured_at_ms,image_hash,mime_type,width,height) "
                         "VALUES(?,?,?,?,?,?,?,?)",("c"*32,item,vid,250,"fixture","image/png",1,1))
        else:
            conn.execute("INSERT INTO question_materials VALUES(?,?)", (item,'{"slide_ids":[314]}' if kind=="selected_slide" else '{"future_data":"unknown"}'))
    plan, download = export(libraries, allow=True)
    assert plan["entries"][0]["status"] == "omitted" and download.status_code == 409
    assert not download.headers.get("content-disposition")
    if kind != "unknown":
        assert "题目" in plan["entries"][0]["reason"]
