"""Who owns the desktop right now (M10-B, owner 2026-11-24).

M10-A's independent run met the owner's own Chrome window in front: Windows refused to bring
the test window forward and the run sent nothing - correctly. But the focus helper it used
(windows_uia.focus) falls back to attaching to the foreground thread, a trick that CAN take
the foreground away from the owner. The owner's rule: never steal focus from their active
window; if Windows refuses, stop without input, do not retry.

So, before any input:
  - our window already in front           -> go on;
  - another window in front and the owner used the keyboard or mouse within OWNER_ACTIVE_S
                                           -> stop: `desktop_in_use_by_owner` (no focus call);
  - otherwise ask Windows ONCE with a plain SetForegroundWindow (no thread attach, no retry)
                                           -> refused: `window_not_in_front`.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

OWNER_ACTIVE_S = 60.0
IN_USE, REFUSED = "desktop_in_use_by_owner", "window_not_in_front"
OWNERSHIP_REASONS = frozenset({IN_USE, REFUSED})


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_seconds() -> float:
    """Seconds since the last keyboard or mouse input on this desktop (any source)."""
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    now = ctypes.windll.kernel32.GetTickCount()
    return max(0.0, ((now - info.dwTime) & 0xFFFFFFFF) / 1000.0)


def front_is(hwnd: int) -> bool:
    u = ctypes.windll.user32
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetAncestor.restype = wintypes.HWND
    fg = u.GetForegroundWindow()
    return bool(fg) and (int(fg) == int(hwnd) or int(u.GetAncestor(fg, 2) or 0) == int(hwnd))


def may_bring_forward(hwnd: int) -> tuple[bool, str]:
    """(True, "") when the window is in front or was brought forward by ONE plain request;
    (False, reason) otherwise. Never takes the foreground from an owner who is using it."""
    if front_is(hwnd):
        return True, ""
    if idle_seconds() < OWNER_ACTIVE_S:
        return False, IN_USE
    from app.runtime import input_gate

    input_gate.dispatch("window_focus", str(hwnd),
                        lambda: ctypes.windll.user32.SetForegroundWindow(wintypes.HWND(int(hwnd))))
    return (True, "") if front_is(hwnd) else (False, REFUSED)
