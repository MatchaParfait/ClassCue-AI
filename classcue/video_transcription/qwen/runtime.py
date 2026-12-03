"""Prepare Qwen dependencies in a separate environment, only on user request.

Qwen 准备及检查模型的独立运行环境。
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

from classcue.video_transcription.models import Progress, ROOT
from classcue.storage.directories import log_directory, active_storage_root as storage_root


ENVIRONMENT = storage_root(ROOT) / ".runtime" / "qwen-asr"
RUNTIME_VERSION = "qwen-asr-0.0.6-torch-2.10.0-shared-safetensors-0.8.0"


class _CudaProbeError(RuntimeError):
    pass


def runtime_python() -> Path:
    return ENVIRONMENT / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def runtime_is_ready() -> bool:
    recover_runtime(ENVIRONMENT, "qwen-setup.lock")
    try:
        version = json.loads((ENVIRONMENT / "ready.json").read_text(encoding="utf-8"))["version"]
        return version == RUNTIME_VERSION and runtime_python().is_file()
    except (OSError, ValueError, KeyError, TypeError):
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
    targets = [*runtime_targets(ENVIRONMENT, "Qwen 运行环境"), *install_cache_targets(root, ["qwen"])]
    return cleanup_directories(root, targets,
                               shared_runtime=True, scope="Qwen 运行环境", locks=[root / "qwen-setup.lock"])


def install_runtime(progress: Progress | None = None) -> None:
    from filelock import FileLock, Timeout
    from classcue.storage.install_cache import finish_installation

    ENVIRONMENT.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(ENVIRONMENT.parent / "qwen-setup.lock"), timeout=0):
            if runtime_is_ready():
                finish_installation(ENVIRONMENT.parent, "qwen")
                return
            use_gpu = _has_nvidia()
            try:
                with preserve_runtime(ENVIRONMENT):
                    _install_runtime(progress, gpu=use_gpu)
            except _CudaProbeError:
                if progress:
                    progress(0.0, "CUDA 运算验证失败，正在准备 Qwen CPU 环境")
                with preserve_runtime(ENVIRONMENT):
                    _install_runtime(progress, gpu=False)
            finish_installation(ENVIRONMENT.parent, "qwen")
    except Timeout as exc:
        raise RuntimeError("Qwen 运行环境正在安装，请等待安装完成。") from exc


def _install_runtime(progress: Progress | None, *, gpu: bool) -> None:
    from classcue.storage.install_cache import install_environment

    target = ENVIRONMENT.resolve()
    root = (storage_root(ROOT) / ".runtime").resolve()
    if target == root or not target.is_relative_to(root) or target != ENVIRONMENT.absolute():
        raise ValueError("Qwen environment path is not an application-owned directory")
    log_path = log_directory(ROOT) / "qwen-install.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    bundled_uv = ROOT / ".runtime" / "bin" / ("uv.exe" if os.name == "nt" else "uv")
    uv = str(bundled_uv) if bundled_uv.is_file() else shutil.which("uv")
    env = os.environ.copy()
    env.update(install_environment(ENVIRONMENT.parent, "qwen"))
    env["UV_PYTHON_INSTALL_DIR"] = str(ROOT / ".runtime" / "python")
    env["UV_HTTP_TIMEOUT"] = "300"
    env["PYTHONUTF8"] = "1"
    if not gpu:
        env["CUDA_VISIBLE_DEVICES"] = ""
    commands = []
    if uv:
        commands.append([uv, "venv", "--python", "3.12", str(ENVIRONMENT)])
        pip = [uv, "pip", "install", "--python", str(runtime_python())]
    else:
        if sys.version_info[:2] != (3, 12):
            raise RuntimeError("安装 Qwen 需要 uv 或 Python 3.12；请使用一键启动入口。")
        commands.append([sys.executable, "-m", "venv", str(ENVIRONMENT)])
        pip = [str(runtime_python()), "-m", "pip", "install"]
    if runtime_python().is_file():
        commands.clear()
    commands.append(install_command(pip, ENVIRONMENT, gpu=gpu))
    cuda_probe = [str(runtime_python()), "-c",
                  "import torch; assert torch.ones(1, device='cuda:0').item() == 1; torch.cuda.synchronize()"]
    if gpu:
        commands.append(cuda_probe)
    commands += [
        pip + ["-r", str(ROOT / "scripts" / "qwen_requirements.txt")],
        [str(runtime_python()), "-c",
         "from qwen_asr import Qwen3ASRModel; import av; import torch; "
         "assert torch.ones(1).item() == 1"],
    ]
    with log_path.open("a", encoding="utf-8") as log:
        for index, command in enumerate(commands):
            if progress:
                progress(index / len(commands), "准备 Qwen 独立运行环境（CUDA）" if gpu else "准备 Qwen 独立运行环境（CPU）")
            completed = run_logged(
                command, progress=progress, step=index + 1, steps=len(commands),
                stdout=log, stderr=log, cwd=ROOT, env=env, timeout=3600,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            log.flush()
            if completed.returncode:
                if command is cuda_probe:
                    raise _CudaProbeError("Qwen CUDA 运算验证失败")
                raise RuntimeError(f"Qwen 依赖安装失败，详情见 {log_path}；重试会复用下载缓存。")
    atomic_json(ENVIRONMENT / "ready.json", {"version": RUNTIME_VERSION, "gpu_wheel": gpu})
    if progress:
        progress(1.0, "Qwen 独立运行环境已就绪")
