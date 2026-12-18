"""DPI scaling helpers (開發指令 §八).

Windows scales coordinates by the monitor DPI; a screenshot captured at physical
pixels must be mapped back to the logical coordinates SendInput expects (and vice
versa). This reads the real per-window DPI via Win32 and exposes a pure scale
factor so the coordinate mapper can convert Vision pixel coords to click coords.
"""

from __future__ import annotations

import sys
from typing import Any

_STANDARD_DPI = 96.0


def process_dpi_aware() -> bool:
    """Make this process per-monitor DPI aware so GetWindowRect / SendInput use
    physical pixels consistently. Safe to call repeatedly; honest False off-Windows."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
            return True
        except Exception:  # noqa: BLE001 — older Windows
            ctypes.windll.user32.SetProcessDPIAware()
            return True
    except Exception:  # noqa: BLE001
        return False


PER_MONITOR = 2          # PROCESS_PER_MONITOR_DPI_AWARE


def awareness() -> int | None:
    """This process's DPI awareness as Windows reports it: 0 unaware, 1 system, 2 per monitor;
    None when it cannot be read (not Windows, an old Windows)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        value = ctypes.c_int(-1)
        if ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(value)) != 0:
            return None
        return int(value.value) if value.value in (0, 1, 2) else None
    except Exception:  # noqa: BLE001 - not knowing is said, never guessed
        return None


def prepare_process() -> dict[str, Any]:
    """Make the process per-monitor DPI aware AT ITS START, before anything reads the screen.

    The server ran DPI-UNAWARE until its first real mouse click (input_controller set the
    mode lazily; measured 2026-12-08: 0 at start, 0 after the UIA client is made, 2 only
    after the click path). Python's own python.exe / pythonw.exe carry no DPI entry in their
    manifest, so a process is unaware unless it says otherwise. Microsoft's rule is that the
    mode is set before any call that depends on it, and that a UI Automation client must be
    DPI aware: UI Automation always answers in PHYSICAL pixels, while an unaware process's
    other calls (the window under a point, a window's rectangle, the cursor) are in scaled,
    logical ones. At 100 % the two are the same - which is why this machine never showed it;
    at 125 % / 150 % the 「is the browser the window under this point」 check and a picture's
    place on screen were worked out in another space than the control's box, until the first
    click switched the whole process over.

    Returns {before, after, ok}; `ok` only when Windows itself says per monitor afterwards."""
    if sys.platform != "win32":
        return {"before": None, "after": None, "ok": True, "skipped": "not_windows"}
    before = awareness()
    if before != PER_MONITOR:
        process_dpi_aware()
    after = awareness()
    return {"before": before, "after": after, "ok": after == PER_MONITOR}


def dpi_for_window(hwnd) -> int:
    """The DPI of the monitor the window is on (default 96)."""
    if sys.platform != "win32":
        return 96
    try:
        import ctypes
        from ctypes import wintypes

        u = ctypes.windll.user32
        u.GetDpiForWindow.argtypes = [wintypes.HWND]
        u.GetDpiForWindow.restype = wintypes.UINT
        d = int(u.GetDpiForWindow(wintypes.HWND(int(hwnd))))
        return d or 96
    except Exception:  # noqa: BLE001
        return 96


def scale_factor(dpi: int) -> float:
    return (dpi or 96) / _STANDARD_DPI


def to_physical(x: float, y: float, dpi: int) -> tuple[int, int]:
    s = scale_factor(dpi)
    return int(round(x * s)), int(round(y * s))


def to_logical(x: float, y: float, dpi: int) -> tuple[int, int]:
    s = scale_factor(dpi) or 1.0
    return int(round(x / s)), int(round(y / s))
