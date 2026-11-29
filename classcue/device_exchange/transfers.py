"""Send Windows courses over USB and coordinate study-edit sync.

将 Windows 课程发送到平板，并协调学习修改同步。
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
from pathlib import Path
import re
from threading import Event, RLock, Thread
import time
from uuid import uuid4

from classcue.device_exchange import protocol
from classcue.device_exchange import share as study_share
from classcue.device_exchange.store import TransferStore
from classcue.device_exchange.study_sync_tasks import StudySyncLink
from classcue.device_exchange.wpd import WpdTransport


class TransferManager:
    def __init__(self, get_store, directory: Path,
                 *, previous_databases=(), block_reason=lambda _: None, operation_lock=None,
                 transport=None, identity=None):
        self.get_store = get_store
        self.previous_databases = frozenset(str(path) for path in previous_databases)
        self.journal = TransferStore(directory)
        self.transport = transport or WpdTransport()
        self.identity = identity or protocol.load_identity(directory)
        self.public_key = protocol.public_key(self.identity)
        self.peer_id = protocol.peer_id(self.public_key)
        self.block_reason = block_reason
        self.operation_lock = operation_lock or RLock()
        self.lock = RLock()
        self.stop = Event()
        self.devices_cache = []
        self.discovery_error = ""
        self.thread = None
        self.sync = StudySyncLink(self)

    def start(self):
        if self.thread is None:
            self.thread = Thread(target=self._loop, daemon=True, name="classcue-device-transfers")
            self.thread.start()

    def close(self):
        self.stop.set()
        self.transport.close()
        if self.thread is not None:
            self.thread.join(timeout=4)

    def _loop(self):
        while not self.stop.wait(1):
            try:
                self.tick()
            except Exception:
                self.discovery_error = "设备连接暂不可用，请检查平板前台状态和数据线"

    def _read(self, device, path, maximum=protocol.MAX_CONTROL_BYTES):
        try:
            return self.transport.read(device, path, maximum)
        except OSError:
            return None

    def _message(self, device, task, filename, kind):
        content = self._read(device, f"tasks/{task['id']}/{filename}")
        if content is None:
            return None
        value, _ = protocol.open_envelope(content, key=task["public_key"],
                                           recipient=self.peer_id, message_id=task["id"], message_type=kind)
        previous = task.setdefault("remote_sequences", {}).get(filename, -1)
        if value["sequence"] < previous:
            return None
        task["remote_sequences"][filename] = value["sequence"]
        return value

    def _publish(self, task, filename, kind, data):
        task["sequence"] = task.get("sequence", 0) + 1
        content = protocol.envelope(self.identity, kind, task["id"], task["peer_id"], data, task["sequence"])
        self.transport.write(task["device_id"], f"tasks/{task['id']}/{filename}", content)

    def scan(self):
        devices = []
        for device in self.transport.devices():
            info = {**device, "root_available": False, "paired": False, "foreground": False}
            try:
                content = self.transport.read(device["id"], "identity.json", protocol.MAX_CONTROL_BYTES)
                identity = json.loads(content)
                public = identity["public_key"]
                if identity["peer_id"] != protocol.peer_id(public):
                    raise ValueError("设备身份无效")
                info.update(root_available=True, peer_id=identity["peer_id"], public_key=public,
                            name=str(identity.get("name", device["name"]))[:200],
                            capabilities=identity.get("capabilities", []),
                            foreground=identity.get("foreground") is True)
                peer = self.journal.peer(info["peer_id"])
                info["paired"] = peer is not None and peer["public_key"] == public
                info["message"] = "" if info["foreground"] else "请在平板打开“连接电脑”"
            except Exception:
                info["message"] = "请在平板“连接电脑”中授权接收目录"
            devices.append(info)
        self.devices_cache = devices
        self.discovery_error = ""
        return devices

    def _device(self, identity):
        device = next((device for device in self.devices_cache if device["id"] == identity), None)
        if device is None:
            self.scan()
            device = next((device for device in self.devices_cache if device["id"] == identity), None)
        if device is None or not device.get("root_available"):
            raise ValueError("设备尚未准备好，请在平板打开连接页面并授权目录")
        return device

    def request_pairing(self, device_id):
        with self.lock:
            device = self._device(device_id)
            for pending in self.journal.pairs():
                if pending["peer_id"] == device["peer_id"] and not pending.get("trusted") and not pending.get("rejected"):
                    return self._public_pair(pending)
            identity = str(uuid4())
            nonce = protocol.token()
            pair = {"id": identity, "device_id": device_id, "peer_id": device["peer_id"],
                    "name": device["name"], "public_key": device["public_key"], "nonce": nonce,
                    "code": protocol.pairing_code(self.public_key, device["public_key"], nonce),
                    "confirmed": False, "accepted": False}
            self.journal.save_pair(pair)
            self.transport.write(device_id, f"pairing/{identity}.request.json", protocol.envelope(
                self.identity, "pair_request", identity, device["peer_id"], {"name": "ClassCue Windows", "nonce": nonce}))
            return self._public_pair(pair)

    @staticmethod
    def _public_pair(pair):
        return {key: pair[key] for key in ("id", "name", "code", "confirmed", "accepted")}

    def confirm_pairing(self, identity):
        with self.lock:
            pair = self.journal.pair(identity)
            if pair is None:
                raise ValueError("配对请求不存在")
            pair["confirmed"] = True
            self.journal.save_pair(pair)
            self._pair_responses()
            return self._public_pair(self.journal.pair(identity))

    def _pair_responses(self):
        for pair in self.journal.pairs():
            if pair.get("trusted") or pair.get("rejected"):
                continue
            content = self._read(pair["device_id"], f"pairing/{pair['id']}.response.json")
            if content is None:
                continue
            try:
                response, _ = protocol.open_envelope(content, key=pair["public_key"], recipient=self.peer_id,
                                                    message_id=pair["id"], message_type="pair_response")
            except Exception:
                continue
            if (response["data"].get("request_id") != pair["id"]
                    or response["data"].get("nonce") != pair["nonce"]):
                continue
            pair["accepted"] = response["data"].get("accepted") is True
            pair["rejected"] = response["data"].get("accepted") is False
            if pair["accepted"] and pair["confirmed"]:
                self.journal.trust(pair["peer_id"], pair["name"], pair["public_key"])
                pair["trusted"] = True
            self.journal.save_pair(pair)

    def status(self):
        with self.lock:
            return {
                "devices": [{key: value for key, value in device.items() if key != "public_key"} for device in self.devices_cache],
                "tasks": [self.public_task(task) for task in self.journal.send_tasks()
                          if self._owns_task(task)],
                "pairings": [self._public_pair(pair) for pair in self.journal.pairs()
                             if not pair.get("trusted") and not pair.get("rejected")],
                "error": self.discovery_error,
                "sync_tasks": [self.sync.public(task) for task in self.sync.store().tasks()],
            }

    @staticmethod
    def public_task(task):
        offer = task["offer"]
        return {"id": task["id"], "direction": task["direction"], "title": offer["title"],
                "state": task["state"], "peer_name": task.get("peer_name", ""), "total_bytes": offer["total_bytes"],
                "transferred_bytes": task.get("transferred_bytes", 0),
                "video_count": len(offer["items"]),
                "results": [{**result, "name": next((item["name"] for item in offer["items"] if item["id"] == result["id"]), "")}
                            for result in task.get("results", [])],
                "error": task.get("error", ""), "updated": task.get("updated")}

    def create_send(self, device_id, *, video_ids=None, folder_id=None, retry_task=None):
        with self.lock:
            device = self._device(device_id)
            if not device["paired"]:
                raise ValueError("请先完成两端配对")
            store = self.get_store()
            folders = []
            rows = []
            title = "选中视频"
            if folder_id is not None:
                folder = store.get_folder(folder_id)
                if folder is None:
                    raise ValueError("课程文件夹不存在")
                title = folder["name"]

                def collect(folder):
                    if folder["id"] != folder_id:
                        folders.append({"id": str(folder["id"]), "name": folder["name"],
                                        "parent_id": None if folder["parent_id"] == folder_id else str(folder["parent_id"])})
                    rows.extend(store.list_folder_videos(folder["id"]))
                    for child in store.list_folders(folder["id"]):
                        collect(child)
                collect(folder)
            else:
                for identity in video_ids or []:
                    row = store.get_video(identity)
                    if row is None:
                        raise ValueError("选中的视频不存在")
                    rows.append(row)
                if len(rows) == 1:
                    title = rows[0]["display_name"] or rows[0]["filename"]
            retry_items = {}
            if retry_task is not None:
                folders = retry_task["offer"]["folders"]
                title = retry_task["offer"]["title"]
                retry_items = {item["id"]: item for item in retry_task["offer"]["items"]}
            unique = {row["content_hash"]: row for row in rows}
            if not unique:
                raise ValueError("选中的课程没有视频")
            identity = str(uuid4())
            task_dir = self.journal.directory / "tasks" / identity
            task_dir.mkdir(parents=True, exist_ok=True)
            items = []
            paths = {}
            for row in unique.values():
                if reason := self.block_reason(row["id"]):
                    raise ValueError(reason)
                path = Path(row["video_path"])
                before = path.stat()
                blocks = []
                full = hashlib.sha256()
                with path.open("rb") as stream:
                    while piece := stream.read(protocol.BLOCK_BYTES):
                        full.update(piece)
                        blocks.append({"index": len(blocks), "size": len(piece), "sha256": hashlib.sha256(piece).hexdigest()})
                if full.hexdigest() != row["content_hash"] or path.stat().st_mtime_ns != before.st_mtime_ns:
                    raise ValueError("源视频内容已变化，未发送")
                study = None
                if row["status"] == "review_ready":
                    content = study_share.export_package(store, row["id"], transfer=True)
                    package = study_share.decode_package(content)
                    (task_dir / f"{row['content_hash']}.studyshare").write_bytes(content)
                    study = {"size": len(content), "sha256": hashlib.sha256(content).hexdigest(),
                             "semantic_digest": protocol.semantic_digest(content), "subtitle_count": len(package.subtitles),
                             "marker_count": len(package.markers),
                             "runs": [{"mode": run.analysis_mode, "name": run.name,
                                       "count": sum(marker.analysis_mode == run.analysis_mode for marker in package.markers)}
                                      for run in package.analysis_runs]}
                items.append({"id": row["content_hash"], "name": row["display_name"] or row["filename"],
                              "size": before.st_size, "duration_ms": row["duration_ms"],
                              "mime": mimetypes.guess_type(path.name)[0] or "video/mp4",
                              "folder_id": retry_items[row["content_hash"]]["folder_id"] if retry_task is not None
                                           else str(row["library_folder_id"]) if folder_id is not None and row["library_folder_id"] != folder_id else None,
                              "blocks": blocks, "study": study})
                paths[row["content_hash"]] = {"path": str(path), "mtime_ns": before.st_mtime_ns}
            offer = {"title": title, "course_id": retry_task["offer"]["course_id"] if retry_task is not None
                                                else f"folder-{folder_id}" if folder_id is not None else identity,
                     "folders": folders, "items": items, "total_bytes": sum(item["size"] for item in items)}
            protocol.validate_offer(offer)
            task = {"id": identity, "device_id": device_id, "peer_id": device["peer_id"], "peer_name": device["name"],
                    "public_key": device["public_key"], "direction": "send", "state": "awaiting_confirmation",
                    "offer": offer, "paths": paths, "results": [], "sequence": 0,
                    "library_path": str(Path(store.path).resolve())}
            self.journal.save(task)
            self._publish(task, "offer.json", "offer", offer)
            self.journal.save(task)
            return self.public_task(task)

    def retry_failed(self, identity):
        with self.lock:
            old = self.journal.send_task(identity)
            if old["state"] not in {"completed", "failed"}:
                raise ValueError("当前任务没有可重试的失败项")
            self._require_task_library(old)
            results = {result["id"]: result for result in old.get("results", [])}
            failed = [item for item in old["offer"]["items"]
                      if results.get(item["id"], {}).get("state") == "failed"
                      or old["state"] == "failed" and item["id"] not in results]
            if not failed:
                raise ValueError("当前任务没有失败项")
            rows = [self.get_store().get_video_by_hash(item["id"]) for item in failed]
            if any(row is None for row in rows):
                raise ValueError("失败项的源视频已移除，请重新选择课程")
            self.scan()
            device = next((row for row in self.devices_cache if row.get("peer_id") == old["peer_id"] and row.get("paired")), None)
            if device is None:
                raise ValueError("请先连接已配对的平板")
            return self.create_send(device["id"], video_ids=[row["id"] for row in rows], retry_task=old)

    def _owns_task(self, task):
        path = task.get("library_path")
        return path in self.previous_databases or path == str(Path(self.get_store().path).resolve())

    def _require_task_library(self, task):
        if not self._owns_task(task):
            raise ValueError("传输任务属于另一个视频库，请切回原视频库")

    def control(self, identity, action):
        with self.lock:
            task = self.journal.send_task(identity)
            self._require_task_library(task)
            if action == "pause":
                if task["state"] != "sending":
                    raise ValueError("当前任务不能暂停")
                task["state"] = "paused"
                task["manual_pause"] = True
            elif action == "resume":
                if task["state"] in {"completed", "cancelled"}:
                    raise ValueError("已结束的任务不能继续")
                task["state"] = "sending"
                task["manual_pause"] = False
                task["error"] = ""
            elif action == "cancel":
                if task["state"] in {"completed", "cancelled"}:
                    raise ValueError("任务已结束")
                task["pending_cancel"] = True
                self._cancel_local(task)
                return self.public_task(task)
            else:
                raise ValueError("未知传输操作")
            self.journal.save(task)
            return self.public_task(task)

    def _cancel_local(self, task):
        task["state"] = "cancelled"
        task["pending_cleanup"] = True
        self.journal.save(task)
        self._finish_local_cleanup(task)

    def tick(self):
        with self.lock:
            tasks = [task for task in self.journal.send_tasks() if self._owns_task(task)]
            for task in tasks:
                self._finish_local_cleanup(task)
            self.scan()
            self._pair_responses()
            self.sync.tick(self.devices_cache)
            for task in tasks:
                device = next((row for row in self.devices_cache if row.get("peer_id") == task["peer_id"] and row.get("paired")), None)
                if device is None:
                    continue
                task["device_id"] = device["id"]
                if task.get("pending_cancel"):
                    try:
                        self._publish(task, "cancel.json", "cancel", {})
                        task["pending_cancel"] = False
                        self.journal.save(task)
                    except (OSError, TimeoutError):
                        continue
                try:
                    if task["state"] in {"completed", "cancelled"}:
                        if task.get("pending_cleanup"):
                            self._cleanup_shared(task)
                        continue
                except (OSError, TimeoutError):
                    continue
                if task["state"] == "failed" or task.get("manual_pause"):
                    continue
                if not device.get("foreground"):
                    task["error"] = "等待平板回到连接页面"
                    self.journal.save(task)
                    continue
                try:
                    if self._message(device["id"], task, "cancel.json", "cancel"):
                        self._cancel_local(task)
                        continue
                    self._send(task)
                except (OSError, TimeoutError):
                    task["error"] = "连接暂时中断，等待重新连接"
                except Exception as error:
                    task["error"] = str(error)[:500]
                    task["state"] = "failed"
                self.journal.save(task)
                self._finish_local_cleanup(task)

    def _send(self, task):
        device = task["device_id"]
        receipt = self._message(device, task, "receipt.json", "receipt")
        if receipt:
            data = receipt["data"]
            expected = {item["id"] for item in task["offer"]["items"]}
            results = data.get("items", [])
            if not isinstance(results, list) or data.get("state") not in {"completed", "partial", "cancelled"}:
                raise ValueError("接收入库回执状态无效")
            actual = {item["id"] for item in results}
            if (len(actual) != len(results) or not actual <= expected
                    or data["state"] != "cancelled" and actual != expected
                    or any(item.get("state") not in {"imported", "reused", "skipped", "failed"} for item in results)):
                raise ValueError("接收入库回执不完整")
            task["results"] = results
            task["receipt_state"] = data["state"]
            task["state"] = "cancelled" if data["state"] == "cancelled" else "completed"
            task["pending_cleanup"] = True
            finished = {result["id"] for result in results if result["state"] in {"imported", "reused"}}
            choices = {item["id"]: item for item in task.get("decision", {}).get("items", [])}
            task["transferred_bytes"] = sum(item["size"] for item in task["offer"]["items"]
                                             if item["id"] in finished and choices.get(item["id"], {}).get("need_video",
                                                 any(result["id"] == item["id"] and result["state"] == "imported" for result in results)))
            task["error"] = ""
            return
        decision = self._message(device, task, "decision.json", "decision")
        if not decision:
            return
        if not decision["data"].get("accepted"):
            self._cancel_local(task)
            return
        task["decision"] = decision["data"]
        choices = {item["id"]: item for item in decision["data"]["items"]}
        status = self._message(device, task, "status.json", "status")
        remote = status["data"] if status else {}
        if remote.get("state") == "paused":
            task["error"] = "接收端已暂停"
            return
        acknowledgements = {(entry["id"], entry["index"]) for entry in remote.get("acks", [])}
        task["state"] = "sending"
        task["transferred_bytes"] = 0
        for item in task["offer"]["items"]:
            choice = choices.get(item["id"])
            if choice is None:
                raise ValueError("接收决定缺少课程条目")
            if choice["action"] == "skip":
                continue
            if item["id"] in remote.get("completed", []):
                task["transferred_bytes"] += item["size"]
                continue
            if item["study"] is not None and time.time() - task.get("study_sent", {}).get(item["id"], 0) > 10:
                content = (self.journal.directory / "tasks" / task["id"] / f"{item['id']}.studyshare").read_bytes()
                self.transport.delete(device, f"tasks/{task['id']}/studies/{item['id']}.ready.json")
                self.transport.write(device, f"tasks/{task['id']}/studies/{item['id']}.studyshare", content)
                self._publish(task, f"studies/{item['id']}.ready.json", "study",
                              {"id": item["id"], "size": len(content), "sha256": item["study"]["sha256"]})
                task.setdefault("study_sent", {})[item["id"]] = time.time()
            if not choice.get("need_video"):
                continue
            source = task["paths"][item["id"]]
            path = Path(source["path"])
            if path.stat().st_mtime_ns != source["mtime_ns"] or path.stat().st_size != item["size"]:
                raise ValueError("源视频在传输期间发生变化")
            for block in item["blocks"]:
                stem = f"tasks/{task['id']}/chunks/{item['id']}.{block['index']:06d}"
                if (item["id"], block["index"]) in acknowledgements:
                    task["transferred_bytes"] += block["size"]
                    if task.get("last_block") == stem:
                        self.transport.delete(device, stem + ".bin")
                        self.transport.delete(device, stem + ".ready.json")
                        task.pop("last_block", None)
                    continue
                if task.get("last_block") == stem and self._read(device, stem + ".ready.json") is not None:
                    return
                with path.open("rb") as stream:
                    stream.seek(block["index"] * protocol.BLOCK_BYTES)
                    content = stream.read(block["size"])
                if hashlib.sha256(content).hexdigest() != block["sha256"]:
                    raise ValueError("源视频数据块已改变")
                self.transport.delete(device, stem + ".ready.json")
                self.transport.write(device, stem + ".bin", content)
                ready = {"id": item["id"], **block}
                self._publish(task, f"chunks/{item['id']}.{block['index']:06d}.ready.json", "block", ready)
                task["last_block"] = stem
                return

    def _finish_local_cleanup(self, task):
        if (task["state"] not in {"completed", "cancelled"}
                or not task.get("pending_local_cleanup", task.get("pending_cleanup"))):
            return
        try:
            self._cleanup_local_packages(task)
        except OSError:
            # A locked local file must not prevent cancellation or cleanup on the tablet.
            if not task.get("pending_local_cleanup"):
                task["pending_local_cleanup"] = True
                self.journal.save(task)
            return
        task["pending_local_cleanup"] = False
        self.journal.save(task)

    def _cleanup_local_packages(self, task):
        directory = self.journal.directory / "tasks" / task["id"]
        root = Path(self.journal.directory).absolute()
        directory = directory.absolute()
        if (directory.parent != root / "tasks"
                or not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", task["id"])):
            raise OSError("USB 传输缓存目录无效")
        if directory.resolve() != directory:
            raise OSError("USB 传输缓存目录不能经过链接")
        for item in task["offer"]["items"]:
            name = item["id"]
            if not re.fullmatch(r"[a-f0-9]{64}", name):
                raise OSError("USB 学习包编号无效")
            (directory / f"{name}.studyshare").unlink(missing_ok=True)
        try:
            directory.rmdir()
        except OSError:
            pass

    def _cleanup_shared(self, task):
        allowed = {
            "chunks": {f"{item['id']}.{block['index']:06d}{suffix}"
                       for item in task["offer"]["items"] for block in item["blocks"]
                       for suffix in (".bin", ".ready.json")},
            "studies": {f"{item['id']}{suffix}" for item in task["offer"]["items"]
                        for suffix in (".studyshare", ".ready.json")},
        }
        for folder, names in allowed.items():
            path = f"tasks/{task['id']}/{folder}"
            try:
                children = self.transport.list(task["device_id"], path)
            except FileNotFoundError:
                continue
            for child in children:
                if not child.get("folder") and child["name"] in names:
                    self.transport.delete(task["device_id"], f"{path}/{child['name']}")
        task["pending_cleanup"] = False
        self.journal.save(task)
