"""Exercise both sharing policies on the same disposable lessons, never the user's library."""
from classcue.desktop import bundle_format
from classcue.device_exchange.share import decode_package
from tests.test_study_bundles import URL, add, libraries, scan, submit


def test_both_export_modes_use_the_same_lesson_but_different_omission_rules(libraries):
    src, api, scope, directory, folder, *_ = libraries[0]
    dst, _, _, other, target_folder, *_ = libraries[1]
    attached = add(src, directory, folder, "附题.mp4", b"fixture-with-evidence", ready=True)
    add(src, directory, folder, "普通.mp4", b"clean-fixture", ready=True)
    receiving_attached = add(dst, other, target_folder, "改过名A.mp4", b"fixture-with-evidence", ready=False)
    receiving_clean = add(dst, other, target_folder, "改过名B.mp4", b"clean-fixture", ready=False)
    marker = src.list_markers(attached)[0]["id"]
    question = f"/api/markers/{marker}/question"
    single = f"/api/videos/{attached}/study-share"

    # A material added since either preview changes what would be omitted.
    before_one = api.get(single + "/preview").json()
    before_dir = api.post(URL + "export/preview", json=scope).json()
    assert not before_one["requires_consent"]
    assert api.put(question, json={"text": "仅保存在本机的附题原文"}).status_code == 200
    def one(plan, allow=False):
        return api.post(single, json={"library_id": scope["library_id"], "snapshot_id": plan["snapshot_id"],
                                      "allow_omitting_questions": allow})
    def many(plan, allow=False):
        return api.post(URL + "export/download", json={**scope, "plan_hash": plan["plan_hash"],
                                                        "allow_partial": allow})

    assert one(before_one, True).status_code == 409
    assert many(before_dir, True).status_code == 409
    one_plan = api.get(single + "/preview").json()
    bundle_plan = api.post(URL + "export/preview", json=scope).json()
    assert one_plan["requires_consent"] and one_plan["attached_question_marker_count"] == 1
    assert one(one_plan).status_code == 409 and many(bundle_plan).status_code == 409

    one_blob, dir_blob = one(one_plan, True), many(bundle_plan, True)
    assert one_blob.status_code == dir_blob.status_code == 200
    one_data = decode_package(one_blob.content)
    assert one_data.version == 1 and len(one_data.subtitles) == len(one_data.markers) == 1
    omission, usable = bundle_format.read_file(dir_blob.content)
    assert (omission.status, omission.code, omission.raw) == ("omitted", "question", b"")
    assert usable.status == "available" and decode_package(usable.raw).version == 1
    assert "仅保存在本机的附题原文" not in one_blob.text and "仅保存在本机的附题原文" not in dir_blob.text
    assert api.get(question).json()["material"]["text"] == "仅保存在本机的附题原文"

    # The folder receiver has copies of both original media, but only the clean course is delivered.
    plan = scan(libraries, dir_blob.content).json()
    assert [i["status"] for i in plan["entries"]] == ["omitted", "ready"]
    assert submit(libraries, plan, plan["entries"][1]).json()["status"] == "imported"
    assert len(dst.get_segments(receiving_clean)) == 1 and not dst.get_segments(receiving_attached)
    assert not src.list_active_jobs() and not dst.list_active_jobs()
