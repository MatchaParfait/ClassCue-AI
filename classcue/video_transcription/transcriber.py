"""Selectable local ASR backends with lazy downloads and one resident model.

协调模型准备、转写和会话内资源复用。
"""

from __future__ import annotations

import atexit
from contextlib import contextmanager
from contextvars import ContextVar
import gc
from pathlib import Path
from typing import Callable

from classcue.video_transcription.models import (
    OPERATION_LOCK, ROOT, component_paths, delete_model, download_model, get_model,
    model_operation, selected_model_id, selected_firered_device, selected_paraformer_device,
    selected_nano_device, selected_dolphin_device,
    require_selectable_model, model_is_downloaded, asr_preparation_allowed,
)
from classcue.core import TranscriptSegment
from classcue.video_transcription.qwen.runtime import clear_runtime, install_runtime, runtime_is_ready
from classcue.video_transcription.firered.runtime import (
    clear_runtime as clear_firered_runtime,
    install_runtime as install_firered_runtime,
    runtime_is_ready as firered_runtime_is_ready,
)
from classcue.video_transcription.paraformer.runtime import (
    clear_runtime as clear_paraformer_runtime,
    install_runtime as install_paraformer_runtime,
    runtime_is_ready as paraformer_runtime_is_ready,
)
from classcue.video_transcription.nano.runtime import (
    clear_runtime as clear_nano_runtime,
    install_runtime as install_nano_runtime,
    runtime_is_ready as nano_runtime_is_ready,
)
from classcue.video_transcription.dolphin.runtime import (
    clear_runtime as clear_dolphin_runtime,
    install_runtime as install_dolphin_runtime,
    runtime_is_ready as dolphin_runtime_is_ready,
)
from classcue.video_processing.control import ProcessingCancelled, ResourcePaused


from classcue.video_transcription.errors import ASRPreparationRequired, ASRSetupError
from classcue.video_transcription.resident_worker import _cleanup_resources
from classcue.video_transcription.dolphin.worker import DolphinWorker
from classcue.video_transcription.firered.worker import FireRedGPUWorker, FireRedWorker
from classcue.video_transcription.nano.worker import NanoWorker
from classcue.video_transcription.paraformer.worker import ParaformerWorker
from classcue.video_transcription.qwen.worker import QwenWorker
from classcue.video_transcription.whisper.transcriber import load_whisper_model, transcribe_whisper


_TRANSCRIBE_LOCK = OPERATION_LOCK
_loaded_key = None
_loaded_model = None
_loaded_session = None
_SESSION = ContextVar("asr_session", default=None)


@contextmanager
def asr_session():
    """Reuse a model within one video or batch, then release it on every exit."""
    if _SESSION.get() is not None:
        yield
        return
    session = object()
    token = _SESSION.set(session)
    primary_error = None
    try:
        yield
    except BaseException as error:
        primary_error = error
        raise
    finally:
        try:
            if _loaded_session is session:
                with OPERATION_LOCK:
                    if _loaded_session is session:
                        unload_model(primary_error=primary_error)
        finally:
            _SESSION.reset(token)


def unload_model(model_id: str | None = None, *, primary_error=None) -> None:
    global _loaded_key, _loaded_model, _loaded_session
    if model_id is not None and (_loaded_key is None or _loaded_key[0] != get_model(model_id).id):
        return
    model = _loaded_model
    _loaded_model = None
    _loaded_key = None
    _loaded_session = None
    steps = []
    if isinstance(model, (QwenWorker, FireRedWorker, FireRedGPUWorker,
                          NanoWorker, ParaformerWorker, DolphinWorker)):
        steps.append(("worker_close", model.close))
    steps.append(("gc", gc.collect))
    _cleanup_resources(steps, primary_error=primary_error, model=type(model).__name__)


def release_session_model() -> None:
    """Hand off resources owned by the current ASR session."""
    session = _SESSION.get()
    if session is not None:
        with OPERATION_LOCK:
            if _loaded_session is session:
                unload_model()


atexit.register(unload_model)


def _checkpoint_worker_attempt(model_id, worker_type, run_attempt):
    session = _SESSION.get()
    key = (model_id, "checkpoint-worker")
    if _loaded_key is not None and (_loaded_key != key or _loaded_session is not session):
        unload_model()
    if session is None:
        return None

    def attempt(*args):
        global _loaded_key, _loaded_model, _loaded_session
        if _loaded_model is None:
            _loaded_model = worker_type()
            _loaded_key, _loaded_session = key, session
        try:
            record = run_attempt(*args, worker=_loaded_model)
        except BaseException as error:
            unload_model(primary_error=error)
            raise
        if failure := record.get("failure"):
            unload_model(primary_error=RuntimeError(failure["message"]))
        return record

    return attempt


def prepare_asr_model(model_id: str, progress=None, *, paraformer_device: str | None = None,
                      firered_device: str | None = None,
                      nano_device: str | None = None, dolphin_device: str | None = None) -> None:
    from classcue.video_transcription.preparation_progress import stage
    from classcue.video_transcription.model_downloads import download_session

    model = require_selectable_model(model_id)
    device = {
        "firered": lambda: firered_device or selected_firered_device(),
        "paraformer": lambda: paraformer_device or selected_paraformer_device(),
        "dolphin": lambda: dolphin_device or selected_dolphin_device(),
        "nano": lambda: nano_device or selected_nano_device(),
    }.get(model.engine, lambda: None)()
    from classcue.desktop.install_receipt import record_provisioning
    from classcue.storage.directories import active_storage_root
    environments = {"qwen": "qwen-asr", "firered": "firered-asr2", "dolphin": f"dolphin-{device}",
                    "nano": f"fun-asr-nano-{device}", "paraformer": f"paraformer-{device}"}
    component = active_storage_root(ROOT) / ".runtime" / environments.get(model.engine, "none")
    with model_operation(model.id), download_session(model.id, device=device), record_provisioning(ROOT, component):
        stage("checking", f"检查 {model.label} 已有环境与权重", model_id=model.id)
        runtime_progress = (lambda value, message: progress(.25 * value, message)) if progress else None
        weight_progress = (lambda value, message: progress(.25 + .7 * value, message)) if progress else None
        if model.engine == "qwen":
            install_runtime(runtime_progress)
        elif model.engine == "firered":
            install_firered_runtime(runtime_progress, device=device)
        elif model.engine == "paraformer":
            install_paraformer_runtime(runtime_progress, device=device)
        elif model.engine == "nano":
            install_nano_runtime(runtime_progress, device=device)
        elif model.engine == "dolphin":
            install_dolphin_runtime(runtime_progress, device=device)
        if model.engine == "paraformer":
            download_model(model.id, weight_progress, reuse_legacy=False)
        else:
            download_model(model.id, weight_progress)
        stage("finalizing", f"{model.label} 环境与权重已就绪", model_id=model.id, phase_progress=1, active=False)


def clear_asr_model(model_id: str, remove_runtime: bool = False) -> int:
    with model_operation(model_id):
        size = delete_model(model_id, unload=unload_model)
        if remove_runtime and get_model(model_id).engine == "qwen":
            unload_model(model_id)
            size += clear_runtime()
        elif remove_runtime and get_model(model_id).engine == "firered":
            unload_model(model_id)
            size += clear_firered_runtime()
        elif remove_runtime and get_model(model_id).engine == "paraformer":
            unload_model(model_id)
            size += clear_paraformer_runtime()
        elif remove_runtime and get_model(model_id).engine == "nano":
            unload_model(model_id)
            size += clear_nano_runtime()
        elif remove_runtime and get_model(model_id).engine == "dolphin":
            unload_model(model_id)
            size += clear_dolphin_runtime()
        return size


def clear_asr_runtime(model_id: str, device: str | None = None) -> int:
    """Clear the selected inference environment, keeping downloaded weights."""
    model = get_model(model_id)
    if device not in {None, "cpu", "gpu"} or (device is not None and model.engine in {"qwen", "firered"}):
        raise ValueError("所选运行环境不支持该设备")
    with model_operation(model.id):
        unload_model(model.id)
        if model.engine == "qwen":
            return clear_runtime()
        if model.engine == "firered":
            return clear_firered_runtime()
        if model.engine == "paraformer":
            return clear_paraformer_runtime(device=device)
        if model.engine == "dolphin":
            return clear_dolphin_runtime(device=device)
        if model.engine == "nano":
            return clear_nano_runtime(device=device)
        raise ValueError("该模型没有可单独清理的推理环境")


def _load_whisper_model(model_id: str, device: str, compute_type: str):
    global _loaded_key, _loaded_model, _loaded_session
    key = (model_id, device, compute_type)
    if _loaded_key != key:
        unload_model()
        _loaded_model = load_whisper_model(component_paths(model_id)["recognizer"], device, compute_type)
        _loaded_key = key
    _loaded_session = _SESSION.get()
    return _loaded_model


@asr_session()
def transcribe_audio(
    audio_path: str | Path,
    model_size: str | None = None,
    progress: Callable[[float, str], None] | None = None,
    *,
    model_id: str | None = None,
    should_stop: Callable[[], bool] | None = None,
    qwen_options=None,
    cache_directory: str | Path | None = None,
    prepared_only: bool = False,
) -> tuple[list[TranscriptSegment], int]:
    global _loaded_key, _loaded_model, _loaded_session
    try:
        selected = require_selectable_model(model_id or model_size or selected_model_id())
    except ValueError as exc:
        raise ASRSetupError(str(exc)) from exc
    with model_operation(selected.id):
        try:
            if prepared_only or not asr_preparation_allowed():
                require_prepared_asr_model(selected.id)
            else:
                prepare_asr_model(selected.id, progress)
        except (ProcessingCancelled, ASRPreparationRequired):
            raise
        except Exception as exc:
            raise ASRSetupError(f"{selected.label} 准备失败：{exc}") from exc
        use_firered_cpu = selected.engine == "firered" and selected_firered_device() == "cpu"
        if use_firered_cpu or (prepared_only and selected.engine in {"qwen", "firered"}):
            device = selected_firered_device() if selected.engine == "firered" else "gpu"
            key = (selected.id, "alignment-worker", device)
            if _loaded_key != key:
                unload_model()
                _loaded_model = QwenWorker() if selected.engine == "qwen" else FireRedWorker(device=device)
                _loaded_key = key
            _loaded_session = _SESSION.get()
            try:
                return _loaded_model.transcribe(audio_path, component_paths(selected.id), progress, should_stop)
            except BaseException as error:
                unload_model(primary_error=error)
                if (selected.engine != "qwen" or not isinstance(error, ASRSetupError)
                        or not any(message in str(error) for message in (
                            "CUDA out of memory", "os error 1455", "Qwen 转写失败：MemoryError:",
                            "DefaultCPUAllocator: not enough memory", "DefaultCPUAllocator: can't allocate memory",
                            "CUDA error: unknown error",
                        ))):
                    raise
                if progress:
                    progress(0, "Qwen 常驻推理内存不足，切换到分段处理")
                if qwen_options is None:
                    qwen_options = {"mode": "low-resource"}
        if selected.engine == "qwen":
            from classcue.video_transcription.qwen.resilience import QwenOptions, run_qwen
            unload_model()
            try:
                return run_qwen(
                    audio_path, cache_directory or ROOT / "data" / "qwen_jobs",
                    component_paths(selected.id),
                    options=QwenOptions(**qwen_options) if isinstance(qwen_options, dict) else qwen_options,
                    progress=progress, should_stop=should_stop,
                )
            except (ProcessingCancelled, ResourcePaused):
                raise
            except Exception as exc:
                raise ASRSetupError(f"Qwen 转写失败：{exc}") from exc
        if selected.engine == "firered":
            from classcue.video_transcription.firered.resilience import run_attempt, run_firered

            paths = component_paths(selected.id)
            try:
                return run_firered(
                    audio_path, cache_directory or ROOT / "data" / "firered_jobs",
                    {"recognizer": str(paths["recognizer"]), "vad": str(paths["vad"] / "VAD")},
                    progress=progress, should_stop=should_stop,
                    attempt_runner=_checkpoint_worker_attempt(selected.id, FireRedGPUWorker, run_attempt),
                )
            except (ProcessingCancelled, ResourcePaused):
                raise
            except Exception as exc:
                raise ASRSetupError(f"FireRed 转写失败：{exc}") from exc
        if selected.engine == "paraformer":
            device = selected_paraformer_device()
            key = (selected.id, "worker", device)
            if _loaded_key != key:
                unload_model()
                _loaded_model = ParaformerWorker(device=device)
                _loaded_key = key
            _loaded_session = _SESSION.get()
            try:
                return _loaded_model.transcribe(
                    audio_path, component_paths(selected.id), progress, should_stop,
                )
            except BaseException as error:
                unload_model(primary_error=error)
                raise
        if selected.engine == "nano":
            device = selected_nano_device()
            key = (selected.id, "worker", device)
            if _loaded_key != key:
                unload_model()
                _loaded_model = NanoWorker(device=device)
                _loaded_key = key
            _loaded_session = _SESSION.get()
            try:
                return _loaded_model.transcribe(
                    audio_path, component_paths(selected.id), progress, should_stop,
                )
            except BaseException as error:
                unload_model(primary_error=error)
                raise
        if selected.engine == "dolphin":
            device = selected_dolphin_device()
            key = (selected.id, "worker", device)
            if _loaded_key != key:
                unload_model()
                _loaded_model = DolphinWorker(device=device)
                _loaded_key = key
            _loaded_session = _SESSION.get()
            try:
                return _loaded_model.transcribe(
                    audio_path, component_paths(selected.id), progress, should_stop)
            except BaseException as error:
                unload_model(primary_error=error)
                raise
        return _transcribe_whisper(audio_path, selected.id, progress, should_stop)


def check_asr_preparation_consent(model_id: str, confirmation: str | None, *, check_ready=None) -> bool:
    """Check readiness or accept confirmation for the exact model and device."""
    model = require_selectable_model(model_id)
    devices = {"paraformer": selected_paraformer_device, "dolphin": selected_dolphin_device,
               "firered": selected_firered_device, "nano": selected_nano_device}
    device = devices[model.engine]() if model.engine in devices else "default"
    expected = f"{model.id}:{device}"
    if confirmation is not None and confirmation != expected:
        raise ASRPreparationRequired("所选 ASR 模型或设备已改变，请重新检查后确认准备")
    try:
        (check_ready or require_prepared_asr_model)(model.id)
    except ASRPreparationRequired as error:
        if confirmation == expected:
            return True
        device_label = device.upper() if device != "default" else "默认设备"
        raise ASRPreparationRequired(
            f"{error}。本次使用 {device_label}。请先说明所需下载或安装，得到用户确认后，"
            f"用相同任务参数重试并传入 asr_preparation_confirmation={expected}"
        ) from None
    return confirmation == expected


def require_prepared_asr_model(model_id: str) -> None:
    model = require_selectable_model(model_id)
    ready = {
        "qwen": runtime_is_ready,
        "firered": lambda: firered_runtime_is_ready(selected_firered_device()),
        "paraformer": lambda: paraformer_runtime_is_ready(device=selected_paraformer_device()),
        "dolphin": lambda: dolphin_runtime_is_ready(device=selected_dolphin_device()),
        "nano": lambda: nano_runtime_is_ready(device=selected_nano_device()),
    }
    missing = []
    if not model_is_downloaded(model.id):
        missing.append("模型权重未下载")
    if model.engine in ready and not ready[model.engine]():
        missing.append("所选设备的运行环境未安装或配置未完成")
    if missing:
        raise ASRPreparationRequired(f"{model.label} 尚未准备好（{'、'.join(missing)}），请先准备 ASR 模型")




def _transcribe_whisper(audio_path, model_id, progress, should_stop=None):
    return transcribe_whisper(
        audio_path, model_id, progress, should_stop,
        load_model=_load_whisper_model, operation_lock=_TRANSCRIBE_LOCK,
    )
