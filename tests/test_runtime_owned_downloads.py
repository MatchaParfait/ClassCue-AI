"""Ordinary interrupted transfers and complete-vs-quiet uninstall in synthetic releases."""
import hashlib
import io
import os
from pathlib import Path

import pytest

from classcue.desktop import uninstall
from classcue.desktop.transient_receipts import INDEX, track
from classcue.paths import local_hf_cache
from classcue.storage import torch_packages as torch
from classcue.updates.center import UpdateCenter
from tests.test_complete_uninstall import install, put


def _rel(path, root):
    return path.relative_to(root).as_posix()


class Stream(io.BytesIO):
    status = 200


def test_partial_update_real_download_retained_for_retry_only_complete_inventory(install):
    body = b"update payload"
    release = {"version": "9.0.0", "size": len(body), "sha256": hashlib.sha256(body).hexdigest(), "url": "synthetic"}
    center = UpdateCenter(install, download=lambda *a, **kw: Stream(body[:4]))
    center._download(release)  # normal short HTTP response preserves resumption bytes
    partial = center.package_path(release).with_suffix(".part")
    assert partial.read_bytes() == body[:4] and center.state["download_error"]
    rel = _rel(partial, install)
    neighbor = put(partial.with_name("my-project.part"), b"personal")
    complete = uninstall.build_plan(install, include_models=True)
    assert rel in complete["files"] and _rel(neighbor, install) not in complete["files"]
    assert rel not in uninstall.build_plan(install, include_data=False)["files"]
    assert any(n.startswith(INDEX + "/") for n in complete["files"])
    # A user changing or replacing it after pause cancels the ownership proof.
    partial.write_bytes(b"manually changed")
    assert rel not in uninstall.build_plan(install, include_models=True)["files"]


def test_never_adopt_preexisting_model_or_external_temp(install, tmp_path):
    dst = install / "models/asr/whisper-turbo/recognizer"
    part = dst / "model.bin.part"
    control = dst / "model.bin.part.aria2"
    foreign = put(dst / "tokenizer.json.part", b"earlier")
    outside = tmp_path / "outside/weights.part"
    other = put(dst / "notes.md", b"keep")
    with pytest.raises(InterruptedError), track(install, [part, control, foreign, outside, other]):
        put(part, b"fragment"); put(control, b"map"); put(outside)
        raise InterruptedError()
    complete = uninstall.build_plan(install, include_models=True)
    assert {_rel(part, install), _rel(control, install)} <= complete["files"].keys()
    assert {_rel(foreign, install), _rel(other, install)}.isdisjoint(complete["files"])
    assert _rel(part, install) not in uninstall.build_plan(install, include_models=False)["files"]
    assert outside.exists() and not complete["trees"]


def test_interrupted_torch_wheel_writer_records_only_pinned_slot(install, monkeypatch):
    runtime = install / ".runtime"
    name = torch.wheel_name("torch", "cu128")
    partial = runtime / torch.STORE / (name + ".part")
    fake = put(partial.parent / "unrelated.whl.part")
    def interrupted(src, output, length):
        output.write(b"truncated")
        raise OSError("network interrupted")
    monkeypatch.setattr(torch, "urlopen", lambda *a, **kw: Stream(b"synthetic"))
    monkeypatch.setattr(torch.shutil, "copyfileobj", interrupted)
    with pytest.raises(ValueError, match="下载失败"):
        torch._wheel(runtime, "torch", "cu128", torch.WHEEL_HASHES["torch","cu128"])
    assert partial.exists()
    plan = uninstall.build_plan(install, include_models=True)
    assert _rel(partial, install) in plan["files"] and _rel(fake, install) not in plan["files"]


def test_default_xet_and_installer_paths_do_not_adopt_personal_caches(tmp_path):
    env = {}
    local_hf_cache(env, tmp_path)
    assert env == {"HF_XET_CACHE": str(tmp_path / ".runtime/cache/hf-xet"), "HF_XET_LOG_DEST": os.devnull}
    custom = {"HF_XET_CACHE": str(tmp_path / "personal")}
    local_hf_cache(custom, tmp_path)
    assert custom == {"HF_XET_CACHE": str(tmp_path / "personal")}
    root = Path(__file__).resolve().parents[1]
    assert "$env:UV_UNMANAGED_INSTALL = $UvBin" in (root / "scripts/bootstrap.ps1").read_text()
    boot = (root / "scripts/desktop_bootstrap.ps1").read_text(encoding="utf-8-sig")
    assert '$LogDirectory = Join-Path $Runtime "logs"' in boot
    assert 'Join-Path $LogDirectory "desktop-prepare.log"' in boot
    assert "Join-Path $LogDirectory 'desktop-prepare-error.log'" in boot


def test_slide_gpu_probe_only_owns_new_driver_cache_entries(install, monkeypatch):
    from classcue.slides import runtime
    from types import SimpleNamespace
    cache = install / ".runtime/slides-cache"
    monkeypatch.setattr(runtime, "PROJECT_ROOT", install)
    monkeypatch.setattr(runtime, "cache_directory", lambda: cache)
    monkeypatch.setattr(runtime.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    manual = put(cache / "cuda/ba/123456789abc")
    document = cache / "cuda/ba/notes.txt"
    generated = cache / "cuda/ba/bbbbbbbb.cubin"
    def run(*args, **kwargs):
        assert kwargs["env"]["CUDA_CACHE_PATH"] == str(cache / "cuda")
        put(generated, b"driver output"); put(document)
        return SimpleNamespace(returncode=0, stdout='{"gpu_name":"fixture"}')
    monkeypatch.setattr(runtime.subprocess, "run", run)
    runtime._probe_cuda()
    plan = uninstall.build_plan(install, include_models=True)
    assert _rel(generated, install) in plan["files"]
    assert {_rel(manual, install), _rel(document, install)}.isdisjoint(plan["files"])
    assert _rel(cache, install) not in plan["trees"]
    assert _rel(cache / "torch-extensions", install) in plan["dirs"]


def test_actual_xet_session_does_not_write_default_diagnostic_files(tmp_path):
    import subprocess
    import sys
    import importlib.util
    if importlib.util.find_spec("hf_xet") is None:
        pytest.skip("Native hf_xet unavailable on this platform")
    env = dict(os.environ)
    for key in ("HF_XET_CACHE", "HF_XET_LOG_DEST"):
        env.pop(key, None)
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path), HF_HOME=str(tmp_path/"fake-home"),
               HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    local_hf_cache(env, tmp_path/"app")
    subprocess.run([sys.executable, "-c", "import hf_xet; hf_xet.XetSession()"], cwd=tmp_path,
                   env=env, check=True, capture_output=True, timeout=30)
    assert not [f for f in tmp_path.rglob("*") if f.is_file()]
    # An intentional custom diagnostic destination remains exactly as configured.
    explicit = {"HF_XET_LOG_DEST": str(tmp_path/"chosen.log")}
    local_hf_cache(explicit, tmp_path/"app")
    assert explicit["HF_XET_LOG_DEST"] == str(tmp_path/"chosen.log")


def test_modelscope_completed_component_uses_upstream_proof_without_ready(install, monkeypatch):
    from scripts import prepare_asr_modelscope as writer

    data = b"completed fixture weights"
    checksum = hashlib.sha256(data).hexdigest()
    path = install / "models/asr/whisper-turbo/recognizer/model.bin"
    rel = _rel(path, install)
    monkeypatch.setattr(writer, "ROOT", install)
    monkeypatch.setattr("classcue.video_transcription.models.MODEL_ROOT", install / "models/asr")
    monkeypatch.setattr(writer, "_stream", lambda url, part, size, report: part.write_bytes(data))
    writer._download(path, {"Size": len(data), "Sha256": checksum}, "fixture", lambda _: None)
    assert not (path.parents[1] / "ready.json").exists()
    preview = uninstall.build_plan(install, include_models=True)
    assert preview["files"].get(rel) == checksum and rel in preview["user_files"]
    # Ordinary edit while the user is deciding. Do not perform an uninstall on the machine.
    path.write_bytes(b"my edited version")
    confirmed = uninstall.build_plan(install, include_models=True)
    assert rel not in confirmed["files"] and path.read_bytes() == b"my edited version"
    assert rel not in uninstall.build_plan(install, include_data=False)["files"]


def test_conflicting_complete_model_record_cancels_earlier_file_receipt(install, monkeypatch):
    import json
    from scripts import prepare_asr_modelscope as writer
    from classcue.video_transcription.models import get_model

    model = get_model("whisper-turbo")
    body = b"first verified model version"
    checksum = hashlib.sha256(body).hexdigest()
    directory = install / "models/asr" / model.id
    path = directory / "recognizer/model.bin"
    rel = _rel(path, install)
    monkeypatch.setattr(writer, "ROOT", install)
    monkeypatch.setattr("classcue.video_transcription.models.MODEL_ROOT", install / "models/asr")
    monkeypatch.setattr(writer, "_stream", lambda url, part, size, report: part.write_bytes(body))
    writer._download(path, {"Size": len(body), "Sha256": checksum}, "fixture", lambda _: None)
    # The finalized model lists a different revision. Conflicting evidence is not deletion consent.
    put(directory / "ready.json", json.dumps({
        "repositories": dict(model.repositories), "files": {"recognizer/model.bin": len(body)},
        "sha256": {"recognizer/model.bin": hashlib.sha256(b"second revision").hexdigest()}
    }).encode())
    plan = uninstall.build_plan(install, include_models=True)
    assert rel in plan["changed"] and rel not in plan["files"] and rel not in plan["user_files"]
    assert path.read_bytes() == body
