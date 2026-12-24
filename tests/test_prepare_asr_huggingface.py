from types import SimpleNamespace
from threading import Thread

import pytest

import classcue.video_transcription.models as asr_models
from classcue.video_transcription.preparation_progress import preparation_events
from scripts import prepare_asr_huggingface as downloader
from tests.test_complete_uninstall import install


@pytest.mark.parametrize("model_id", ["whisper-turbo", "whisper-large-v3", "qwen3-asr-1.7b", "fireredasr2-aed"])
def test_fallback_reports_specific_file_and_pinned_revision(tmp_path, monkeypatch, model_id):
    import huggingface_hub
    monkeypatch.setattr(asr_models, "MODEL_ROOT", tmp_path)
    model = asr_models.get_model(model_id)
    def metadata(self, repository, **_kwargs):
        component = next(name for name, repo in model.repositories if repo == repository)
        names = asr_models.FIRERED_REQUIRED_FILES[component] if model.engine == "firered" else ["config.json", "model.safetensors"]
        return SimpleNamespace(sha="a" * 40, siblings=[
            SimpleNamespace(rfilename=name, size=100) for name in names])
    monkeypatch.setattr(huggingface_hub.HfApi, "model_info", metadata)
    requests = []
    def download(**kwargs):
        requests.append(kwargs)
        # Some Hub engines invoke progress callbacks from a worker thread.
        def transfer():
            with kwargs["tqdm_class"](total=100, initial=0) as bar:
                bar.update(50)
        worker = Thread(target=transfer)
        worker.start()
        worker.join()
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)
    events = []
    with preparation_events(events.append):
        received = downloader.download_components(model, asr_models.component_paths(model.id),
                                       asr_models.model_directory(model.id))
    assert set(received) == {f"{next(c for c, repo in model.repositories if repo == i['repo_id'])}/{i['filename']}" for i in requests}
    assert requests and all(item["revision"] == "a" * 40 for item in requests)
    file_events = [event for event in events if event["phase"] == "downloading"]
    assert any(event["file_bytes_completed"] == 50 for event in file_events)
    assert {event["current_file"] for event in file_events} == {item["filename"] for item in requests}
    assert file_events[-1]["bytes_completed"] == file_events[-1]["bytes_total"]

def test_download_receipt_ordinary_git_blob_requires_matching_pinned_bytes(tmp_path):
    import hashlib
    path = tmp_path / "config.json"
    path.write_bytes(b"test")
    blob = hashlib.sha1(b"blob 4\0test", usedforsecurity=False).hexdigest()
    assert asr_models._asset_digest(path, None, blob) == hashlib.sha256(b"test").hexdigest()
    path.write_bytes(b"user")
    assert asr_models._asset_digest(path, None, blob) is None
    assert asr_models._asset_digest(path, None, None) is None


@pytest.mark.parametrize("external", [False, True])
def test_actual_hub_short_response_retries_without_adopting_neighbors(install, tmp_path, monkeypatch, external):
    """The actual pinned Hub writes and moves files over a loopback connection; only the registry listing is a fixture."""
    from hashlib import sha1, sha256
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import os
    import huggingface_hub as hub
    from classcue.desktop import uninstall

    # The test connects only to its loopback server, independent of workstation proxy settings.
    for key in tuple(os.environ):
        if key.lower() in {"http_proxy", "https_proxy", "all_proxy"}:
            monkeypatch.delenv(key)
    storage = (tmp_path / "my-external-models") if external else (install / "models/asr")
    monkeypatch.setattr(asr_models, "MODEL_ROOT", storage)
    monkeypatch.setattr(downloader, "PROJECT_ROOT", install)
    model = asr_models.get_model("whisper-turbo")
    paths = asr_models.component_paths(model.id)
    component = paths["recognizer"]
    directory = asr_models.model_directory(model.id)
    revision = "a" * 40
    bodies = {"config.json": b"{}", "already.bin": b"pre-existing matching original", "weights.safetensors": b"pinned original bytes",
              "second.bin": b"second model weights"}
    tags = {k: sha256(v).hexdigest() for k, v in bodies.items()}
    tags["config.json"] = sha1(b"blob 2\0{}", usedforsecurity=False).hexdigest()
    counts = dict.fromkeys(bodies, 0)
    success = False
    class Files(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass
        def reply(self, head):
            name = self.path.rsplit("/", 1)[-1]
            assert name in bodies, name
            data = bodies[name]
            if not head:
                counts[name] += 1
                if not success and name == "second.bin":
                    data = data[:3]
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("ETag", '"' + tags[name] + '"')
            self.send_header("X-Repo-Commit", revision)
            self.end_headers()
            if not head:
                self.wfile.write(data)
        def do_HEAD(self):
            self.reply(True)
        def do_GET(self):
            self.reply(False)

    monkeypatch.setattr(hub.HfApi, "model_info", lambda *_a, **_kw: SimpleNamespace(
        sha=revision, siblings=[SimpleNamespace(rfilename=k, size=len(v), blob_id=tags[k],
                                    lfs=None if k == "config.json" else SimpleNamespace(sha256=tags[k]))
                                for k, v in bodies.items()]))
    original_download = hub.hf_hub_download
    from tests.test_complete_uninstall import put
    def in_plan(plan, path):
        return path.is_relative_to(install) and path.relative_to(install).as_posix() in plan["files"]
    with ThreadingHTTPServer(("127.0.0.1", 0), Files) as server:
        t = Thread(target=server.serve_forever, daemon=True); t.start()
        try:
            endpoint = f"http://127.0.0.1:{server.server_port}"
            monkeypatch.setattr(hub, "hf_hub_download", lambda **kw: original_download(
                endpoint=endpoint, token=False, **kw))
            neighbor = put(component / ".cache/huggingface/download/manual.deadbeef.incomplete", b"my lecture notes")
            preexisting = put(component / "already.bin", bodies["already.bin"])
            with pytest.raises(OSError, match="Consistency check failed"):
                downloader.download_components(model, paths, directory)
            assert not (directory / "ready.json").exists()
            assert sorted(component.rglob("*.incomplete")) == [neighbor]  # actual Hub finally, not our cleanup
            finished = component / "weights.safetensors"
            assert finished.read_bytes() == bodies[finished.name] and not (component / "second.bin").exists()
            meta = component / ".cache/huggingface/download/weights.safetensors.metadata"
            cache_tag = component / ".cache/huggingface/CACHEDIR.TAG"
            assert meta.is_file() and cache_tag.is_file()
            normal = uninstall.build_plan(install, include_models=True)
            assert all(in_plan(normal, p) == (not external) for p in (finished, meta, cache_tag, component / "config.json"))
            assert not any(in_plan(normal, p) for p in (neighbor, preexisting))
            assert not in_plan(uninstall.build_plan(install, include_data=False), finished)
            success = True
            downloader.download_components(model, paths, directory)
            assert counts["weights.safetensors"] == 1 and counts["second.bin"] == 2
            assert (component / "second.bin").read_bytes() == bodies["second.bin"]
            assert sorted(component.rglob("*.incomplete")) == [neighbor]
            if not external:
                # A later ready manifest shares the pinned weight receipt, not a second full model hash.
                prefix = "recognizer/weights.safetensors"
                marker = put(directory / "ready.json", json.dumps({"repositories": dict(model.repositories),
                             "files": {prefix: len(bodies[finished.name])},
                             "sha256": {prefix: tags[finished.name]}}).encode())
                actual_digest, reads = uninstall.digest, []
                def counting(path):
                    reads.append(path)
                    return actual_digest(path)
                monkeypatch.setattr(uninstall, "digest", counting)
                assert in_plan(uninstall.build_plan(install, include_models=True), finished)
                assert reads.count(finished) == 1
                marker.unlink()
            # A replacement or even an in-place equal-size edit with restored timestamps isn't the pinned asset.
            st = finished.stat(); finished.write_bytes(b"X" * st.st_size)
            os.utime(finished, ns=(st.st_atime_ns, st.st_mtime_ns))
            st = meta.stat(); meta.write_bytes(b"z" * st.st_size)
            os.utime(meta, ns=(st.st_atime_ns, st.st_mtime_ns))
            modified = uninstall.build_plan(install, include_models=True)
            assert not in_plan(modified, finished) and not in_plan(modified, meta)
            assert neighbor.read_bytes() == b"my lecture notes" and preexisting.read_bytes() == bodies["already.bin"]
        finally:
            server.shutdown()
            t.join(timeout=5)
