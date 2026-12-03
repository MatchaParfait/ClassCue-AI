"""Plan, prepare and verify local transcription using the existing ASR installers.

根据本机资源规划、准备并验证转写模型，沿用现有下载和任务。
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
from threading import Lock
from time import monotonic
from uuid import uuid4

from classcue.diagnostics import get_logger, log_exception, redact_text
from classcue.owned_process import run_process
from classcue.video_processing.control import ProcessingCancelled
from classcue.video_transcription import models
from classcue.video_transcription.dolphin import runtime as dolphin
from classcue.video_transcription.errors import ASRCudaUnavailable
from classcue.video_transcription.firered import runtime as firered
from classcue.video_transcription.hardware import capacity_at_least, installed_ram_mib
from classcue.video_transcription.model_downloads import download_snapshot
from classcue.video_transcription.transcriber import prepare_asr_model, require_prepared_asr_model

FIRERED = "fireredasr2-aed"
DOLPHIN = "dolphin-small-cn"
GIB = 2**30
PLAN_TTL = 600
LOGGER = get_logger("asr_setup")


@dataclass(frozen=True)
class Target:
    model_id: str
    device: str
    ram_gib: int
    vram_gib: int
    weights_download_gib: int
    runtime_download_gib: int
    runtime_peak_gib: int


# Conservative first-run screening thresholds. Actual readiness requires loading
# both model components and (on GPU) synchronizing a real CUDA operation.
FIRE_GPU = Target(FIRERED, "gpu", 16, 8, 3, 5, 14)
DOLPHIN_GPU = Target(DOLPHIN, "gpu", 8, 4, 2, 5, 14)
DOLPHIN_CPU = Target(DOLPHIN, "cpu", 8, 0, 2, 1, 5)
TARGETS = (FIRE_GPU, DOLPHIN_GPU, DOLPHIN_CPU)


def _hardware():
    gpu = None
    try:
        response = subprocess.run(
            ["nvidia-smi", "--id=0", "--query-gpu=name,driver_version,memory.total,compute_cap",
             "--format=csv,noheader,nounits"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=4,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        name, driver, memory, capability = (value.strip() for value in response.stdout.strip().split(",", 3))
        memory = float(memory)
        from classcue.video_transcription.gpu_status import supports_compute_capability
        if (response.returncode == 0 and name and driver and math.isfinite(memory)
                and memory > 0 and supports_compute_capability(capability)):
            gpu = {"name": name, "driver": driver, "dedicated_memory_mib": memory}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return {"nvidia": gpu, "ram_mib": installed_ram_mib(),
            "checked_at": datetime.now(timezone.utc).isoformat()}


def _location(path):
    location = Path(path).resolve()
    while not location.exists() and location != location.parent:
        location = location.parent
    # Disk usage is for the actual destination. st_dev distinguishes mounted
    # volumes even when their drive letters are the same.
    return location.stat().st_dev, location.anchor, shutil.disk_usage(location).free


def _runtime_path(target):
    return firered.ENVIRONMENT if target.model_id == FIRERED else dolphin.runtime_directory(target.device)


def _runtime_ready(target):
    return firered.gpu_runtime_is_ready() if target.model_id == FIRERED else dolphin.runtime_is_ready(target.device)


def _cuda_ready(model_id):
    if model_id == FIRERED:
        python = firered.runtime_python()
    elif model_id == DOLPHIN:
        python = dolphin.runtime_python("gpu")
    else:
        from classcue.video_transcription.paraformer.runtime import runtime_python

        python = runtime_python("gpu")
    try:
        return run_process(
            [str(python), "-c",
             "import torch; torch.ones(1, device='cuda:0').sum().item(); torch.cuda.synchronize()"],
            cwd=models.ROOT, timeout=12,
        ) == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _installation_identity(target):
    version = firered.RUNTIME_VERSION if target.model_id == FIRERED else dolphin.RUNTIME_VERSION
    paths = (str(models.model_directory(target.model_id).resolve()), str(_runtime_path(target).resolve()), version)
    return sha256(json.dumps(paths).encode()).hexdigest()


def _candidate(target, hardware, *, cuda_ready=False):
    reasons = []
    gpu = hardware["nvidia"]
    if not capacity_at_least(hardware["ram_mib"], target.ram_gib):
        reasons.append({"code": "insufficient_ram", "message": f"需要至少 {target.ram_gib} GiB 内存，或无法确认内存容量"})
    if target.vram_gib and not gpu:
        reasons.append({"code": "nvidia_unavailable", "message": "未检测到可用的 NVIDIA 设备及驱动"})
    elif target.vram_gib and not capacity_at_least(gpu["dedicated_memory_mib"], target.vram_gib, allowance_mib=64):
        reasons.append({"code": "insufficient_vram", "message": f"建议至少 {target.vram_gib} GiB 专用显存"})

    weights = models.model_is_downloaded(target.model_id)
    runtime = _runtime_ready(target)
    if target.vram_gib and not reasons and runtime and not (cuda_ready or _cuda_ready(target.model_id)):
        reasons.append({"code": "cuda_unavailable", "message": "已安装的运行环境无法使用 CUDA"})
    try:
        partial = None if weights else download_snapshot(target.model_id)
    except OSError:
        partial = None
    retained = partial["retained_bytes"] if partial and not partial["retained_bytes_estimated"] else 0
    weights_bytes = 0 if weights else target.weights_download_gib * GIB
    from classcue.storage.torch_packages import installed_image_available

    runtime_path = _runtime_path(target)
    reuse_torch = installed_image_available(
        runtime_path.parent, "torch", "cu128" if target.device == "gpu" else "cpu",
    )
    runtime_download = 0 if runtime else (GIB if reuse_torch else target.runtime_download_gib * GIB)
    runtime_peak = 0 if runtime else ((3 if reuse_torch else target.runtime_peak_gib) * GIB)
    disks = {}
    requirements = ((models.model_directory(target.model_id), max(0, weights_bytes * 2 - retained)),
                    (runtime_path, runtime_peak))
    for path, required in requirements:
        try:
            volume, drive, free = _location(path)
        except OSError:
            reasons.append({"code": "disk_unknown", "message": "无法读取安装位置的剩余空间"})
            continue
        entry = disks.setdefault(volume, {"drive": drive, "free_bytes": free, "required_bytes": 0})
        entry["required_bytes"] += required
    for entry in disks.values():
        if entry["required_bytes"] > entry["free_bytes"]:
            reasons.append({"code": "insufficient_disk", "message": f"{entry['drive']} 安装空间不足"})
    return {"model_id": target.model_id, "label": models.get_model(target.model_id).label,
            "recommendation": "最佳" if target.model_id == FIRERED else "赶时间",
            "device": target.device, "eligible": not reasons, "weights_ready": weights,
            "runtime_ready": runtime,
            "estimated_download_bytes": max(0, weights_bytes - retained) + runtime_download,
            "volumes": list(disks.values()), "reasons": reasons}


def _selection_device(selection):
    return selection.get(f"{models.get_model(selection['model_id']).engine}_device", "default")


def _current_ready(selection):
    try:
        with models.frozen_selection(selection, allow_preparation=False):
            require_prepared_asr_model(selection["model_id"])
            if _selection_device(selection) == "gpu" and not _cuda_ready(selection["model_id"]):
                return False
    except (RuntimeError, ValueError):
        return False
    return True


_VERIFY_CODE = """
import sys
model, device, recognizer, vad = sys.argv[1:]
if device == "gpu":
    import torch
    try:
        torch.ones(1, device="cuda:0").sum().item()
        torch.cuda.synchronize()
    except RuntimeError as error:
        print(error, file=sys.stderr)
        sys.exit(12)
if model == "fireredasr2-aed":
    from classcue.video_transcription.firered.transcriber import load_firered_model
    loaded = load_firered_model(recognizer, vad, use_gpu=True)
else:
    from classcue.video_transcription.dolphin.transcriber import load_dolphin_model
    loaded = load_dolphin_model(recognizer, vad, device=device, cpu_threads=2)
"""


def _verify(target, stop):
    from classcue.storage.directories import log_directory
    from classcue.video_transcription.torch_worker import runtime_environment

    paths = models.component_paths(target.model_id)
    vad = paths["vad"] / "VAD" if target.model_id == FIRERED else paths["vad"]
    python = firered.runtime_python() if target.model_id == FIRERED else dolphin.runtime_python(target.device)
    env = {**os.environ, **runtime_environment(target.device, 2),
           "PYTHONUTF8": "1", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
    logs = log_directory(models.ROOT)
    logs.mkdir(parents=True, exist_ok=True)
    try:
        with (logs / "asr-setup-verify.log").open("a", encoding="utf-8") as log:
            code = run_process(
                [str(python), "-c", _VERIFY_CODE, target.model_id, target.device,
                 str(paths["recognizer"]), str(vad)], cwd=models.ROOT, env=env,
                should_stop=stop, timeout=180, on_line=lambda line: log.write(redact_text(line)),
            )
    except subprocess.TimeoutExpired:
        raise RuntimeError("模型加载验证超时，请查看 ASR 初始化日志") from None
    if code == 12:
        raise ASRCudaUnavailable("独立运行环境无法使用 CUDA")
    if code != 0:
        raise RuntimeError("模型或所选设备未通过加载验证，请查看 ASR 初始化日志")


@dataclass(frozen=True)
class Plan:
    library_id: str
    target: Target
    activation: str
    revision: str
    location: str
    expires: float


class ASRSetup:
    """Keep short-lived previews and submit through the durable preparation queue."""

    def __init__(self, jobs, invalidate=lambda model_id: None):
        self.jobs = jobs
        self.invalidate = invalidate
        self.plans: OrderedDict[str, Plan] = OrderedDict()
        self._lock = Lock()

    def plan(self, args, library_id):
        selection, revision, configured = models.saved_selection_state()
        device = _selection_device(selection)
        ready = configured and _current_ready(selection)
        current = {"model_id": selection["model_id"], "device": device, "configured": configured, "ready": ready}
        if ready and args.goal == "initialize" and args.target is None and args.preference == "auto":
            return {"state": "ready", "current": current, "message": "当前保存的转写模型可复用"}

        hardware = _hardware()
        ordered = TARGETS
        if args.goal == "improve_speed" or args.preference == "fast":
            ordered = (DOLPHIN_GPU, DOLPHIN_CPU, FIRE_GPU)
        candidates = []
        for target in ordered:
            if ready and (target.model_id, target.device) == (selection["model_id"], device):
                candidates.append(_candidate(target, hardware, cuda_ready=True))
            else:
                candidates.append(_candidate(target, hardware))
        options = list(zip(ordered, candidates))
        if args.target is not None:
            options = [(target, candidate) for target, candidate in options
                       if (target.model_id, target.device) == (args.target.model_id, args.target.device)]
        elif args.goal == "improve_accuracy":
            options = [(target, candidate) for target, candidate in options
                       if target.model_id == FIRERED and target.model_id != selection["model_id"]]
        elif args.goal == "improve_speed":
            options = [(target, candidate) for target, candidate in options
                       if target.model_id == DOLPHIN and (not configured or
                           selection["model_id"] != DOLPHIN or (device == "cpu" and target.device == "gpu"))]
        elif args.preference == "fast":
            options = [(target, candidate) for target, candidate in options if target.model_id == DOLPHIN]

        base = {"current": current, "hardware": hardware, "candidates": candidates}
        chosen = next(((target, candidate) for target, candidate in options if candidate["eligible"]), None)
        if chosen is None:
            reasons = [reason for _, candidate in options for reason in candidate["reasons"]]
            return {**base, "state": "blocked",
                    "reasons": reasons or [{"code": "no_recommended_target", "message": "本机暂无符合目标且有明确推荐依据的型号或设备"}]}
        target, candidate = chosen
        activation = args.activation or ("set_default" if args.goal == "initialize" else "prepare_only")
        plan_id = uuid4().hex
        now = monotonic()
        with self._lock:
            self.plans[plan_id] = Plan(library_id, target, activation, revision, _installation_identity(target), now + PLAN_TTL)
            while self.plans:
                if len(self.plans) <= 64 and next(iter(self.plans.values())).expires > now:
                    break
                self.plans.popitem(last=False)
        return {**base, "state": "actionable", "plan_id": plan_id, "target": candidate,
                "activation": activation, "expires_in_seconds": PLAN_TTL}

    def submit(self, plan_id, library_id, store, marker):
        with self._lock:
            plan = self.plans.get(plan_id)
        if (plan is None or plan.library_id != library_id or plan.expires <= monotonic()
                or _installation_identity(plan.target) != plan.location
                or models.saved_selection_state()[1] != plan.revision):
            raise ValueError("plan_stale：初始化计划已过期或本机设置已变化，请重新规划")
        return self._submit_plan(plan, store, marker)

    def resume_download(self, store, model_id, device):
        with store.connect() as db:
            row = db.execute(
                "SELECT status, request_json FROM processing_jobs WHERE job_type='asr_prepare' "
                "AND json_extract(CASE WHEN json_valid(request_json) THEN request_json ELSE '{}' END, "
                "'$.model_id') = ? ORDER BY rowid DESC LIMIT 1", (model_id,),
            ).fetchone()
        if not row or row["status"] not in {"interrupted", "failed"}:
            return None
        state = json.loads(row["request_json"])
        if state.get("kind") != "asr_setup":
            return None
        saved_device = state["device"]
        if device is not None and device != saved_device:
            raise ValueError("下载记录的设备已变化，请重新规划初始化")
        target = next((value for value in TARGETS
                       if (value.model_id, value.device) == (model_id, saved_device)), None)
        if target is None or state.get("location") != _installation_identity(target):
            raise ValueError("初始化的安装位置或设备已变化，请重新规划")
        plan = Plan("", target, state["activation"], state["selection_revision"], state["location"], 0)
        return {**self._submit_plan(plan, store, None), "model_id": model_id}

    def _submit_plan(self, plan, store, marker):
        target = plan.target
        state = {"kind": "asr_setup", "model_id": target.model_id, "device": target.device,
                 "activation": plan.activation, "mcp_request": marker, "selection_revision": plan.revision,
                 "location": plan.location}
        job_id = uuid4().hex

        def operation(update, stop):
            self.invalidate(target.model_id)
            try:
                return self._run(plan, state, job_id, store, update, stop)
            finally:
                self.invalidate(target.model_id)

        self.jobs.submit("asr_prepare", None, operation, request=state, job_id=job_id)
        return {"job_id": job_id}

    def _run(self, plan, state, job_id, store, update, stop):
        target = plan.target
        with models.model_operation(target.model_id):
            update(0, "重新检查本机设备和安装空间", "checking")
            candidate = _candidate(target, _hardware())
            if _installation_identity(target) != plan.location:
                raise ValueError("plan_stale：安装位置已变化，请重新规划")
            if candidate["reasons"]:
                state["setup_error"] = candidate["reasons"][0]["code"]
                store.update_job(job_id, request_json=json.dumps(state, ensure_ascii=False))
                raise RuntimeError("；".join(reason["message"] for reason in candidate["reasons"]))
            phase = "preparation_failed"
            try:
                if not candidate["weights_ready"] or not candidate["runtime_ready"]:
                    selection = models.selection_snapshot(target.model_id)
                    selection.update(firered_device="gpu", dolphin_device=target.device)
                    with models.frozen_selection(selection, allow_preparation=True):
                        prepare_asr_model(target.model_id, lambda fraction, message: update(.8 * fraction, message, "preparing"))
                phase = "verification_failed"
                update(.85, "正在加载模型并验证所选设备", "verifying")
                _verify(target, stop)
            except ProcessingCancelled:
                raise
            except Exception as exc:
                if isinstance(exc, ASRCudaUnavailable):
                    state["setup_error"] = "cuda_unavailable"
                    message = str(exc)
                else:
                    state["setup_error"] = phase
                    message = ("模型准备失败，详情见 ClassCue 本地日志" if phase == "preparation_failed"
                               else "模型加载验证失败，详情见 ClassCue 本地日志")
                store.update_job(job_id, request_json=json.dumps(state, ensure_ascii=False))
                log_exception(LOGGER, message, exc=exc, job_id=job_id)
                raise RuntimeError(message) from None
            update(.98, "正在完成本地转写初始化", "finalizing")
            result, message = "ready_only", "转写模型已验证，可在设置中选择"
            with self.jobs._lock:
                if stop():
                    raise ProcessingCancelled("用户已停止初始化")
                if plan.activation == "set_default":
                    options = ({"firered_device": "gpu"} if target.model_id == FIRERED else
                               {"dolphin_device": target.device, "verified_dolphin_cuda": target.device == "gpu"})
                    try:
                        models.select_model(target.model_id, expected_revision=plan.revision, **options)
                    except models.ASRSelectionChanged:
                        result, message = "ready_not_selected", "模型已验证，保留安装期间用户保存的选择"
                    else:
                        result, message = "ready_and_selected", "模型已验证并设为默认转写模型"
                store.update_job(job_id, request_json=json.dumps({**state, "setup_result": result}, ensure_ascii=False))
        return {"message": message, "committed": True}
