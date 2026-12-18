"""Low-overhead process resource metrics for runtime health and soak tests."""

from __future__ import annotations

import os
import sys
import threading
import time
from typing import Any


def _round_mb(value: int | float) -> float:
    return round(max(0.0, float(value)) / (1024 * 1024), 1)


def _windows_metrics() -> dict[str, Any]:
    import ctypes
    from ctypes import wintypes

    class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetProcessHandleCount.restype = wintypes.BOOL
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    process = kernel32.GetCurrentProcess()
    counters = PROCESS_MEMORY_COUNTERS_EX()
    counters.cb = ctypes.sizeof(counters)
    if not psapi.GetProcessMemoryInfo(
            process, ctypes.byref(counters), ctypes.sizeof(counters)):
        raise OSError(ctypes.get_last_error(), "GetProcessMemoryInfo failed")
    handles = wintypes.DWORD()
    if not kernel32.GetProcessHandleCount(process, ctypes.byref(handles)):
        raise OSError(ctypes.get_last_error(), "GetProcessHandleCount failed")
    return {
        "working_set_mb": _round_mb(counters.WorkingSetSize),
        "peak_working_set_mb": _round_mb(counters.PeakWorkingSetSize),
        "private_mb": _round_mb(counters.PrivateUsage),
        "handle_count": int(handles.value),
    }


def snapshot() -> dict[str, Any]:
    """Return metrics only; never command lines, paths, account data or payloads."""
    result: dict[str, Any] = {
        "available": True,
        "pid": os.getpid(),
        "python_thread_count": threading.active_count(),
        "process_cpu_time_s": round(time.process_time(), 2),
        "privacy": "resource_counts_only",
    }
    try:
        if sys.platform == "win32":
            result.update(_windows_metrics())
        else:
            import resource

            usage = resource.getrusage(resource.RUSAGE_SELF)
            scale = 1024 if sys.platform != "darwin" else 1
            result["peak_working_set_mb"] = _round_mb(usage.ru_maxrss * scale)
    except Exception as exc:  # noqa: BLE001
        result.update({"available": False, "reason": type(exc).__name__})
    return result
