"""Inspect native resources and classify model worker failures.

读取硬件资源并识别模型进程的失败类型。
"""

import math
import os
import subprocess


def capacity_at_least(value, gib, allowance_mib=0):
    return (isinstance(value, (int, float)) and math.isfinite(value)
            and value >= gib * 1024 - allowance_mib)


def _gpu_memory_mib(field):
    try:
        result = subprocess.run(
            ["nvidia-smi", f"--query-gpu=memory.{field}", "--format=csv,noheader,nounits", "--id=0"],
            capture_output=True, text=True, timeout=3,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        value = float(result.stdout.strip().splitlines()[0]) if result.returncode == 0 else None
        return value if value is not None and math.isfinite(value) and value >= 0 else None
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def gpu_free_mib():
    return _gpu_memory_mib("free")


def installed_ram_mib():
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            query = kernel.GetPhysicallyInstalledSystemMemory
            query.argtypes = [ctypes.POINTER(ctypes.c_ulonglong)]
            query.restype = wintypes.BOOL
            kib = ctypes.c_ulonglong()
            return kib.value / 1024 if query(ctypes.byref(kib)) and kib.value else None
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**20
    except (OSError, ValueError, AttributeError):
        return None


def classify_error(error, torch=None):
    if torch is not None and isinstance(error, torch.cuda.OutOfMemoryError):
        return "cuda_oom"
    if isinstance(error, MemoryError) or (isinstance(error, OSError)
                                         and getattr(error, "winerror", None) in (8, 14, 1455)):
        return "system_memory"
    # CPU allocator uses RuntimeError rather than Python's MemoryError.
    if isinstance(error, RuntimeError) and any(
        marker in str(error) for marker in ("DefaultCPUAllocator: can't allocate memory",
                                           "DefaultCPUAllocator: not enough memory")
    ):
        return "system_memory"
    if isinstance(error, (ImportError, FileNotFoundError)):
        return "environment"
    return "inference"
