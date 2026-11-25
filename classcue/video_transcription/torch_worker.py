"""Set the offline environment and provide shared PyTorch worker operations.

设置离线环境，提供多个 PyTorch 转写进程使用的运行操作。
"""

from contextlib import contextmanager
import gc


DEFAULT_CPU_THREADS = 16


def cpu_environment(cpu_threads: int = DEFAULT_CPU_THREADS) -> dict[str, str]:
    return runtime_environment("cpu", cpu_threads)


def runtime_environment(device: str = "cpu", cpu_threads: int = DEFAULT_CPU_THREADS) -> dict[str, str]:
    if device not in ("cpu", "gpu"):
        raise ValueError("Paraformer device must be cpu or gpu")
    if isinstance(cpu_threads, bool) or not isinstance(cpu_threads, int) or cpu_threads < 1:
        raise ValueError("cpu_threads must be a positive integer")
    environment = {
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "MODELSCOPE_OFFLINE": "1",
        "PYTHONUTF8": "1",
        "OMP_NUM_THREADS": str(cpu_threads),
        "MKL_NUM_THREADS": str(cpu_threads),
        "OPENBLAS_NUM_THREADS": str(cpu_threads),
        "OMP_WAIT_POLICY": "PASSIVE",
    }
    if device == "cpu":
        environment["CUDA_VISIBLE_DEVICES"] = ""
    return environment


def synchronize_device(model) -> None:
    if model.device == "gpu":
        import torch

        torch.cuda.synchronize(0)


def is_cuda_oom(error: Exception) -> bool:
    import torch

    return isinstance(error, torch.cuda.OutOfMemoryError)


def release_cuda_memory() -> None:
    import torch

    gc.collect()
    torch.cuda.empty_cache()


@contextmanager
def observe_encoder_batches(recognizer):
    observed = []
    encoder = getattr(getattr(recognizer, "model", None), "encoder", None)
    handle = None
    if encoder is not None:
        handle = encoder.register_forward_pre_hook(
            lambda _module, inputs: observed.append(int(inputs[0].shape[0]))
        )
    try:
        yield observed
    finally:
        if handle is not None:
            handle.remove()
