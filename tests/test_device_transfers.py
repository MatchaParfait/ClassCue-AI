from decimal import Decimal
import json
from pathlib import Path
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from api.device_transfers import device_transfer_router
from classcue.device_exchange import protocol as wire
from classcue.device_exchange import share as study_share
from classcue.core import TranscriptSegment
from classcue.device_exchange.transfers import TransferManager
from classcue.device_exchange.wpd import FolderTransport, relative_path
from classcue.video_store import VideoStore

FIXTURE = Path(__file__).parent / "fixtures" / "device-transfer-v1.studyshare"


def synthetic_store(root, *, studied=False):
    store = VideoStore(root / "library.sqlite")
    video = root / "synthetic.mp4"
    video.write_bytes(b"synthetic video bytes")
    identity = store.create_video(store.file_hash(video), video.name, str(video), "", 10000,
                                  source_size=video.stat().st_size, source_mtime_ns=video.stat().st_mtime_ns)
    if studied:
        store.mark_transcribed(identity, [TranscriptSegment(1, 0, 1000, "Synthetic subtitle")], "synthetic-asr")
        store.set_analysis_run(identity, "medium_recall", "completed", 1)
        store.set_analysis_run(identity, "low_recall", "completed", 0)
        store.add_marker(identity, 0, 1000, "Synthetic marker", "Note", "Synthetic subtitle", "Important", .9, "medium_recall")
        store.set_status(identity, "review_ready")
    return store, identity


def test_semantic_vector_normalizes_numbers_custom_modes_and_export_time():
    content = FIXTURE.read_bytes()
    assert wire.semantic_digest(content) == "7315106680127a55ebd4c646614a413d9bc33704160f97d29ea5cfde6910806d"
    assert wire.canonical({"negative": -0.0, "x": Decimal("1E-7")}) == b'{"negative":0,"x":0.0000001}'
    assert wire.canonical(Decimal("0.123456789012345678901234567890100")) == b"0.1234567890123456789012345678901"
    changed = json.loads(content)
    changed["exported_at"] = "another export"
    changed["analysis_runs"][0]["analysis_mode"] = "custom_another"
    changed["analysis_runs"][0]["scheme_revision"] = 90
    changed["markers"][0]["analysis_mode"] = "custom_another"
    assert wire.semantic_digest(json.dumps(changed).encode()) == wire.semantic_digest(content)
    changed["markers"][0]["importance"] = "critical"
    assert wire.semantic_digest(json.dumps(changed).encode()) != wire.semantic_digest(content)


def test_signatures_bind_raw_bytes_key_peer_task_and_message_type():
    left = ec.generate_private_key(ec.SECP256R1())
    right = ec.generate_private_key(ec.SECP256R1())
    recipient = wire.peer_id(wire.public_key(right))
    content = wire.envelope(left, "offer", "task-1", recipient, {"text": "Synthetic<>&"})
    body, public = wire.open_envelope(content, recipient=recipient, message_id="task-1", message_type="offer")
    assert body["data"]["text"] == "Synthetic<>&"
    assert public == wire.public_key(left)
    for kwargs in ({"recipient": "another"}, {"message_id": "another"}, {"key": wire.public_key(right)}, {"message_type": "receipt"}):
        with pytest.raises(ValueError):
            wire.open_envelope(content, **kwargs)
    modified = json.loads(content)
    modified["payload"] = modified["payload"][:-4] + "AAAA"
    with pytest.raises(Exception):
        wire.open_envelope(json.dumps(modified).encode())
    assert wire.pairing_code(wire.public_key(left), wire.public_key(right), "nonce") == wire.pairing_code(wire.public_key(right), wire.public_key(left), "nonce")


@pytest.mark.parametrize("path", ["../outside", "/absolute", "tasks/../other", "tasks\\other", "./same", "bad\0name"])
def test_transport_paths_are_scoped(path):
    with pytest.raises(ValueError):
        relative_path(path)


def paired_transfer(root, *, studied=True):
    store, video_id = synthetic_store(root / "library", studied=studied)
    transport = FolderTransport(root / "usb")
    remote_key = ec.generate_private_key(ec.SECP256R1())
    remote_public = wire.public_key(remote_key)
    remote_id = wire.peer_id(remote_public)
    transport.write("synthetic", "identity.json", json.dumps({
        "peer_id": remote_id, "public_key": remote_public, "name": "Synthetic Android", "foreground": True,
        "capabilities": ["study-sync-v1"],
    }).encode())
    local = TransferManager(lambda: store, root / "journal", transport=transport,
                            identity=ec.generate_private_key(ec.SECP256R1()))
    local.journal.trust(remote_id, "Synthetic Android", remote_public)
    local.scan()
    return local, store, video_id, transport, remote_key


def test_sender_waits_for_signed_receipt_and_does_not_resend_acknowledged_blocks(tmp_path):
    local, _, video_id, transport, remote_key = paired_transfer(tmp_path)
    created = local.create_send("synthetic", video_ids=[video_id])
    task_id = created["id"]
    task = local.journal.send_task(task_id)
    item = task["offer"]["items"][0]
    decision = {"accepted": True, "items": [{"id": item["id"], "action": "receive", "need_video": True}],
                "target_folder_id": None}
    transport.write("synthetic", f"tasks/{task_id}/decision.json",
                    wire.envelope(remote_key, "decision", task_id, local.peer_id, decision))
    local.tick()
    stem = f"tasks/{task_id}/chunks/{item['id']}.000000"
    assert transport._path(stem + ".bin").read_bytes() == b"synthetic video bytes"
    ready, _ = wire.open_envelope(transport._path(stem + ".ready.json").read_bytes(), message_type="block")
    assert ready["data"]["sha256"] == item["blocks"][0]["sha256"]
    # Merely copying the complete bytes is not equivalent to receiver import.
    assert local.journal.send_task(task_id)["state"] == "sending"
    status = {"state": "receiving", "acks": [{"id": item["id"], "index": 0}], "completed": [], "errors": [], "updated_at": wire.now()}
    transport.write("synthetic", f"tasks/{task_id}/status.json",
                    wire.envelope(remote_key, "status", task_id, local.peer_id, status))
    local.tick()
    assert not transport._path(stem + ".bin").exists()
    assert local.journal.send_task(task_id)["transferred_bytes"] == item["size"]
    receipt = {"state": "completed", "items": [{"id": item["id"], "state": "imported", "video_id": "synthetic",
                "subtitle_count": 1, "marker_count": 1, "message": "Imported"}], "completed_at": wire.now()}
    transport.write("synthetic", f"tasks/{task_id}/receipt.json",
                    wire.envelope(remote_key, "receipt", task_id, local.peer_id, receipt))
    local.tick()
    assert local.journal.send_task(task_id)["state"] == "completed"


def test_oversized_envelope_rejected_before_transport():
    key = ec.generate_private_key(ec.SECP256R1())
    with pytest.raises(ValueError, match="大小限制"):
        wire.envelope(key, "offer", "task", wire.peer_id(wire.public_key(key)), {"huge": "x" * wire.MAX_CONTROL_BYTES})


def test_terminal_cleanup_only_removes_expected_payloads_within_own_task(tmp_path):
    local, _, video_id, transport, _ = paired_transfer(tmp_path)
    task_id = local.create_send("synthetic", video_ids=[video_id])["id"]
    item = local.journal.send_task(task_id)["offer"]["items"][0]
    other = str(uuid4())
    transport.write("synthetic", f"tasks/{other}/chunks/keep.bin", b"unrelated")
    transport.write("synthetic", f"tasks/{task_id}/chunks/unrecognized.bin", b"unrelated")
    stem = f"tasks/{task_id}/chunks/{item['id']}.000000"
    transport.write("synthetic", stem + ".bin", b"uncommitted")
    transport.write("synthetic", stem + ".ready.json", b"uncommitted")
    local.control(task_id, "cancel")
    local.tick()
    assert not transport._path(stem + ".bin").exists()
    assert not transport._path(stem + ".ready.json").exists()
    assert transport._path(f"tasks/{other}/chunks/keep.bin").read_bytes() == b"unrelated"
    assert transport._path(f"tasks/{task_id}/chunks/unrecognized.bin").read_bytes() == b"unrelated"
    assert transport._path(f"tasks/{task_id}/cancel.json").exists()


def test_send_retry_creates_new_confirmation_and_preserves_original_failed_task(tmp_path):
    local, _, video_id, transport, remote_key = paired_transfer(tmp_path)
    task_id = local.create_send("synthetic", video_ids=[video_id])["id"]
    item = local.journal.send_task(task_id)["offer"]["items"][0]
    receipt = {"state": "partial", "items": [{"id": item["id"], "state": "failed", "video_id": None,
                "subtitle_count": 0, "marker_count": 0, "message": "Changed after confirmation"}], "completed_at": wire.now()}
    transport.write("synthetic", f"tasks/{task_id}/receipt.json",
                    wire.envelope(remote_key, "receipt", task_id, local.peer_id, receipt))
    local.tick()
    assert local.journal.send_task(task_id)["state"] == "completed"
    retry = local.retry_failed(task_id)
    assert retry["id"] != task_id
    assert retry["state"] == "awaiting_confirmation"
    assert local.journal.send_task(task_id)["results"][0]["state"] == "failed"
    assert local.journal.send_task(retry["id"])["offer"]["items"][0]["id"] == item["id"]


def test_pairing_response_must_match_both_request_id_and_nonce(tmp_path):
    local, _, _, transport, remote_key = paired_transfer(tmp_path)
    with local.journal.connect() as connection:
        connection.execute("DELETE FROM peers")
    requested = local.request_pairing("synthetic")
    pair = local.journal.pair(requested["id"])
    response = {"request_id": pair["id"], "accepted": True, "name": "Synthetic Android", "nonce": "another-request"}
    path = f"pairing/{pair['id']}.response.json"
    transport.write("synthetic", path, wire.envelope(remote_key, "pair_response", pair["id"], local.peer_id, response))
    local.confirm_pairing(pair["id"])
    assert local.journal.peer(pair["peer_id"]) is None
    assert local.journal.pair(pair["id"])["accepted"] is False
    response["nonce"] = pair["nonce"]
    transport.write("synthetic", path, wire.envelope(remote_key, "pair_response", pair["id"], local.peer_id, response))
    local._pair_responses()
    assert local.journal.peer(pair["peer_id"]) is not None


def test_explicit_pair_rejection_allows_a_fresh_request_and_nonce(tmp_path):
    local, _, _, transport, remote_key = paired_transfer(tmp_path)
    with local.journal.connect() as connection:
        connection.execute("DELETE FROM peers")
    requested = local.request_pairing("synthetic")
    pair = local.journal.pair(requested["id"])
    response = {"request_id": pair["id"], "accepted": False, "name": "Synthetic Android", "nonce": pair["nonce"]}
    transport.write("synthetic", f"pairing/{pair['id']}.response.json",
                    wire.envelope(remote_key, "pair_response", pair["id"], local.peer_id, response))
    local._pair_responses()
    assert local.journal.pair(pair["id"])["rejected"] is True
    retry = local.request_pairing("synthetic")
    assert retry["id"] != pair["id"]
    assert local.journal.pair(retry["id"])["nonce"] != pair["nonce"]


def test_sender_reuses_pad_video_and_sends_study_payload(tmp_path):
    local, store, video_id, transport, remote_key = paired_transfer(tmp_path)
    task_id = local.create_send("synthetic", video_ids=[video_id])["id"]
    item = local.journal.send_task(task_id)["offer"]["items"][0]
    decision = {"accepted": True, "items": [{"id": item["id"], "action": "receive", "need_video": False}],
                "target_folder_id": None}
    task_path = f"tasks/{task_id}"
    local_package = local.journal.directory / task_path / f"{item['id']}.studyshare"
    transport.write("synthetic", f"{task_path}/decision.json",
                    wire.envelope(remote_key, "decision", task_id, local.peer_id, decision))
    local.tick()
    content = transport.read("synthetic", f"{task_path}/studies/{item['id']}.studyshare")
    assert wire.semantic_digest(content) == item["study"]["semantic_digest"]
    assert not transport._path(f"{task_path}/chunks").exists()
    assert store.get_segments(video_id)[0].text == "Synthetic subtitle"
    receipt = {"state": "completed", "items": [{"id": item["id"], "state": "reused", "video_id": "synthetic",
                "subtitle_count": 1, "marker_count": 1, "message": "Reused"}], "completed_at": wire.now()}
    transport.write("synthetic", f"{task_path}/receipt.json",
                    wire.envelope(remote_key, "receipt", task_id, local.peer_id, receipt))
    local.tick()
    assert local.journal.send_task(task_id)["state"] == "completed"
    assert local.journal.send_task(task_id)["transferred_bytes"] == 0
    assert not local_package.exists()


def test_cancel_continues_on_usb_when_local_package_is_locked(tmp_path, monkeypatch):
    local, _, video_id, transport, _ = paired_transfer(tmp_path)
    task_id = local.create_send("synthetic", video_ids=[video_id])["id"]
    task = local.journal.send_task(task_id)
    item = task["offer"]["items"][0]
    package = local.journal.directory / "tasks" / task_id / f"{item['id']}.studyshare"
    remote_package_path = f"tasks/{task_id}/studies/{item['id']}.studyshare"
    transport.write("synthetic", remote_package_path, b"synthetic package")

    def locked(_):
        raise PermissionError("synthetic lock on local package")

    with monkeypatch.context() as patch:
        patch.setattr(local, "_cleanup_local_packages", locked)
        local.control(task_id, "cancel")
        local.tick()
    task = local.journal.send_task(task_id)
    assert task["pending_local_cleanup"]
    assert not task["pending_cancel"]
    assert not task["pending_cleanup"]
    assert package.is_file()
    assert not transport._path(remote_package_path).exists()
    assert transport._path(f"tasks/{task_id}/cancel.json").is_file()

    def disconnected():
        raise OSError("synthetic WPD enumeration failure")

    monkeypatch.setattr(transport, "devices", disconnected)
    with pytest.raises(OSError, match="WPD enumeration"):
        local.tick()
    assert not package.exists()
    assert not local.journal.send_task(task_id)["pending_local_cleanup"]


def test_incoming_course_and_legacy_journal_stay_inactive(tmp_path):
    local, store, video_id, transport, remote_key = paired_transfer(tmp_path)
    send_id = local.create_send("synthetic", video_ids=[video_id])["id"]
    offer = local.journal.send_task(send_id)["offer"]
    item = offer["items"][0]
    incoming_id = str(uuid4())
    path = f"tasks/{incoming_id}"
    transport.write("synthetic", f"{path}/offer.json", wire.envelope(remote_key, "offer", incoming_id, local.peer_id, offer))
    # Model an interrupted pre-upgrade receive, including its pending messages and data on disk.
    remote_public = wire.public_key(remote_key)
    legacy_id = str(uuid4())
    local.journal.save({"id": legacy_id, "direction": "receive", "state": "receiving", "offer": offer,
                        "peer_id": wire.peer_id(remote_public), "public_key": remote_public,
                        "library_path": str(store.path.resolve()), "pending_status": True, "pending_cancel": True})
    staging = local.journal.directory / "tasks" / legacy_id
    staging.mkdir(parents=True)
    artifact = staging / "legacy-media.mp4"
    artifact.write_bytes(b"legacy synthetic bytes")
    with local.journal.connect() as connection:
        connection.execute("CREATE TABLE snapshots (id TEXT PRIMARY KEY, video_id INTEGER, body TEXT, created REAL, restored INTEGER)")
        connection.execute("INSERT INTO snapshots VALUES(?,?,?,?,?)", ("old-backup", video_id, "{}", 0, 0))
        legacy_before = connection.execute("SELECT body FROM tasks WHERE id=?", (legacy_id,)).fetchone()[0]

    # Reopen using the same journal, as Windows would after an upgrade.
    local = TransferManager(lambda: store, local.journal.directory, transport=transport, identity=local.identity)
    decision = {"accepted": True, "items": [{"id": item["id"], "action": "receive", "need_video": True}]}
    transport.write("synthetic", f"tasks/{send_id}/decision.json",
                    wire.envelope(remote_key, "decision", send_id, local.peer_id, decision))
    local.tick()
    status = local.status()
    assert [task["id"] for task in status["tasks"]] == [send_id]
    assert "snapshots" not in status
    assert local.journal.send_task(send_id)["state"] == "sending"
    assert transport._path(f"tasks/{send_id}/chunks/{item['id']}.000000.bin").is_file()
    assert not transport._path(f"tasks/{legacy_id}").exists()
    assert not transport._path(f"{path}/decision.json").exists()
    assert artifact.read_bytes() == b"legacy synthetic bytes"
    with local.journal.connect() as connection:
        assert not connection.execute("SELECT 1 FROM tasks WHERE id=?", (incoming_id,)).fetchone()
        assert connection.execute("SELECT body FROM tasks WHERE id=?", (legacy_id,)).fetchone()[0] == legacy_before
        assert connection.execute("SELECT body FROM snapshots WHERE id='old-backup'").fetchone()[0] == "{}"
    assert [row["id"] for row in store.list_videos()] == [video_id]
    assert store.get_segments(video_id)[0].text == "Synthetic subtitle"
    assert [row["title"] for row in store.list_markers(video_id)] == ["Synthetic marker"]

    app = FastAPI()
    app.include_router(device_transfer_router(lambda: local, lambda: "synthetic-library"))
    payload = {"library_id": "synthetic-library"}
    with TestClient(app) as client:
        prefix = "/api/device-transfers"
        assert client.post(f"{prefix}/snapshots/old-backup/restore", json=payload).status_code == 404
        assert client.post(f"{prefix}/tasks/{legacy_id}/accept", json=payload).status_code == 422
        for action in ("resume", "pause", "cancel", "retry"):
            assert client.post(f"{prefix}/tasks/{legacy_id}/{action}", json=payload).status_code == 409
