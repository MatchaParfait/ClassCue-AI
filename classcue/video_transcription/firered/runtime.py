"""Prepare FireRedASR2 dependencies in an isolated environment.

Firered 准备及检查模型的独立运行环境。
"""

from __future__ import annotations

from classcue.desktop.runtime import atomic_json
from classcue.storage.torch_packages import install_command, preserve_runtime, recover_runtime, runtime_targets
from classcue.video_transcription.gpu_status import has_nvidia as _has_nvidia
from classcue.video_transcription.preparation_progress import run_logged

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from classcue.video_transcription.models import Progress, ROOT, selected_firered_device
from classcue.storage.directories import log_directory, active_storage_root as storage_root


ENVIRONMENT = storage_root(ROOT) / ".runtime" / "firered-asr2"
RUNTIME_VERSION = "firered-asr2-4e7d9aa-torch-2.10.0-cu128-fbank-1.22.3-v4-shared"


def runtime_python() -> Path:
    return ENVIRONMENT / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def runtime_is_ready(device=None) -> bool:
    recover_runtime(ENVIRONMENT, "firered-setup.lock")
    try:
        marker = json.loads((ENVIRONMENT / "ready.json").read_text(encoding="utf-8"))
        return (marker["version"] == RUNTIME_VERSION and runtime_python().is_file()
                and (device is None or marker.get("gpu_wheel") is (device == "gpu")))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def gpu_runtime_is_ready() -> bool:
    if not runtime_is_ready():
        return False
    try:
        return json.loads((ENVIRONMENT / "ready.json").read_text(encoding="utf-8")).get("gpu_wheel") is not False
    except (OSError, ValueError, AttributeError):
        return False


def runtime_size() -> int:
    if not ENVIRONMENT.exists():
        return 0
    return sum(file.stat().st_size for file in ENVIRONMENT.rglob("*")
               if file.is_file() and not file.is_symlink())


def clear_runtime() -> int:
    from classcue.storage.cleanup_progress import cleanup_directories
    from classcue.storage.install_cache import install_cache_targets
    root = storage_root(ROOT) / ".runtime"
    targets = [*runtime_targets(ENVIRONMENT, "FireRed GPU 环境"), *install_cache_targets(root, ["firered"])]
    return cleanup_directories(root, targets,
                               shared_runtime=True, scope="FireRed 运行环境", locks=[root / "firered-setup.lock"])


def install_runtime(progress: Progress | None = None, *, device=None) -> None:
    from filelock import FileLock, Timeout
    from classcue.storage.install_cache import finish_installation

    device = device or selected_firered_device()
    if device == "gpu" and not _has_nvidia():
        raise ValueError("FireRed GPU 需要支持 PyTorch 2.10 的 NVIDIA 显卡，请准备 CPU 环境。")
    ENVIRONMENT.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(ENVIRONMENT.parent / "firered-setup.lock"), timeout=0):
            if runtime_is_ready(device):
                finish_installation(ENVIRONMENT.parent, "firered")
                return
            with preserve_runtime(ENVIRONMENT):
                _install_runtime(progress, device=device)
            finish_installation(ENVIRONMENT.parent, "firered")
    except Timeout as exc:
        raise RuntimeError("FireRedASR2 运行环境正在安装，请等待安装完成。") from exc


def _install_runtime(progress: Progress | None, *, device) -> None:
    from classcue.storage.install_cache import install_environment

    target = ENVIRONMENT.resolve()
    root = (storage_root(ROOT) / ".runtime").resolve()
    if target == root or not target.is_relative_to(root) or target != ENVIRONMENT.absolute():
        raise ValueError("FireRed environment path is not an application-owned directory")
    log_path = log_directory(ROOT) / "firered-install.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    bundled_uv = ROOT / ".runtime" / "bin" / ("uv.exe" if os.name == "nt" else "uv")
    uv = str(bundled_uv) if bundled_uv.is_file() else shutil.which("uv")
    env = os.environ.copy()
    env.update(install_environment(ENVIRONMENT.parent, "firered"))
    env["UV_PYTHON_INSTALL_DIR"] = str(ROOT / ".runtime" / "python")
    env["UV_HTTP_TIMEOUT"] = "300"
    env["PYTHONUTF8"] = "1"
    cpu_selected = device == "cpu"
    if cpu_selected:
        env["CUDA_VISIBLE_DEVICES"] = "-1"
    gpu = not cpu_selected
    if uv:
        commands = [[uv, "venv", "--python", "3.12", str(ENVIRONMENT)]]
        pip = [uv, "pip", "install", "--python", str(runtime_python())]
    else:
        if sys.version_info[:2] != (3, 12):
            raise RuntimeError("安装 FireRedASR2 需要 uv 或 Python 3.12；请使用一键启动入口。")
        commands = [[sys.executable, "-m", "venv", str(ENVIRONMENT)]]
        pip = [str(runtime_python()), "-m", "pip", "install"]
    if runtime_python().is_file():
        commands.clear()
    commands += [
        install_command(pip, ENVIRONMENT, gpu=gpu, audio=True),
        pip + ["-r", str(ROOT / "scripts" / "firered_requirements.txt")],
        [str(runtime_python()), "-c",
         f"import sys; sys.path.insert(0, {str(ROOT)!r}); "
         "import kaldi_native_fbank; import av; import pydantic; import torch; import torchaudio; "
         "from fireredasr2s.fireredasr2 import FireRedAsr2; "
         "from fireredasr2s.fireredvad import FireRedVad; "
         "from fireredasr2s.fireredasr2system import FireRedAsr2System; "
         "from classcue.video_transcription.firered.transcriber import load_firered_model, transcribe_firered; "
         + ("assert torch.version.cuda is None; assert torch.ones(1).item() == 1" if cpu_selected else
            "assert torch.ones(1, device='cuda:0').item() == 1; torch.cuda.synchronize()")],
    ]
    (ENVIRONMENT / "ready.json").unlink(missing_ok=True)
    with log_path.open("a", encoding="utf-8") as log:
        for index, command in enumerate(commands):
            if progress:
                progress(index / len(commands), "准备 FireRedASR2 独立运行环境（CUDA）" if gpu
                         else "准备 FireRedASR2 独立运行环境（CPU）")
            completed = run_logged(
                command, progress=progress, step=index + 1, steps=len(commands),
                stdout=log, stderr=log, cwd=ROOT, env=env, timeout=3600,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            log.flush()
            if completed.returncode:
                raise RuntimeError(f"FireRedASR2 依赖安装失败，详情见 {log_path}；重试会复用下载缓存。")
    atomic_json(ENVIRONMENT / "ready.json", {"version": RUNTIME_VERSION, "gpu_wheel": gpu})
    if progress:
        progress(1.0, "FireRedASR2 独立运行环境已就绪")
