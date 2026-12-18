"""How loaded the computer is, and a way to step back while doing heavy work.

Another computer (2026-11-15, another user): the server froze four times, each time while
the orb's local Whisper was recognising speech, and once took 47 s just to begin logging
after a restart. Whisper already leaves one core free; what was short there (CPU or
memory) was not in the log. `snapshot()` is written at start-up and in a freeze report;
`stepped_back()` lowers this process's CPU priority while heavy local work runs, so
Windows serves the server (and everything the owner is doing) first.
Windows API through ctypes only (psutil is not in the main environment).
"""
from __future__ import annotations

import contextlib
import os
import sys
import threading

_BELOW_NORMAL = 0x4000
_NORMAL = 0x20
_LOCK = threading.Lock()
_DEPTH = {"n": 0}


def _this_process():
    """This process's handle, typed: ctypes' default int cut the 64-bit pseudo-handle and
    every call on it failed silently (caught by its own test, 2026-11-15)."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.SetPriorityClass.restype = wintypes.BOOL
    kernel32.GetPriorityClass.argtypes = [wintypes.HANDLE]
    kernel32.GetPriorityClass.restype = wintypes.DWORD
    return kernel32, kernel32.GetCurrentProcess()


def snapshot() -> dict:
    """{cores, ram_total_gb, ram_free_gb, ram_load_pct, process_mb} - what can be read."""
    out: dict = {"cores": os.cpu_count() or 0}
    if sys.platform != "win32":
        return out
    try:
        import ctypes
        from ctypes import wintypes

        class _Mem(ctypes.Structure):
            _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        mem = _Mem()
        mem.dwLength = ctypes.sizeof(_Mem)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            out.update(ram_total_gb=round(mem.ullTotalPhys / 2**30, 1),
                       ram_free_gb=round(mem.ullAvailPhys / 2**30, 1),
                       ram_load_pct=int(mem.dwMemoryLoad))

        class _Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

        counters = _Counters()
        counters.cb = ctypes.sizeof(_Counters)
        _kernel32, process = _this_process()
        psapi = ctypes.windll.psapi
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        if psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
            out["process_mb"] = int(counters.WorkingSetSize / 2**20)
    except Exception:  # noqa: BLE001 - a reading that fails is left out
        pass
    return out


def describe() -> str:
    s = snapshot()
    parts = [f"{s.get('cores', '?')} cores"]
    if "ram_total_gb" in s:
        parts.append(f"RAM {s['ram_free_gb']}/{s['ram_total_gb']} GB free ({s['ram_load_pct']}% in use)")
    if "process_mb" in s:
        parts.append(f"this process {s['process_mb']} MB")
    return ", ".join(parts)


def _set_priority(value: int) -> None:
    if sys.platform != "win32":
        return
    try:
        kernel32, process = _this_process()
        kernel32.SetPriorityClass(process, value)
    except Exception:  # noqa: BLE001 - priority is a courtesy, never a failure
        pass


@contextlib.contextmanager
def stepped_back():
    """Below-normal CPU priority for this process while the block runs (nesting-safe:
    the priority comes back when the last concurrent block ends)."""
    with _LOCK:
        _DEPTH["n"] += 1
        if _DEPTH["n"] == 1:
            _set_priority(_BELOW_NORMAL)
    try:
        yield
    finally:
        with _LOCK:
            _DEPTH["n"] -= 1
            if _DEPTH["n"] == 0:
                _set_priority(_NORMAL)
