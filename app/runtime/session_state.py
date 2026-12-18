"""Windows session-state detection (開發指令 §一.9-11, §十三).

Answers honestly whether 小言 currently has an INTERACTIVE desktop it can drive,
so the heartbeat / UI / mobile never pretend desktop control works on a lock
screen or after the user logged out. Best-effort via Win32 `OpenInputDesktop`
(the input desktop is not openable by a normal process while the session is
locked). On non-Windows or any probe error it degrades to an honest "unknown".
"""

from __future__ import annotations

import sys
from typing import Any

INTERACTIVE = "interactive"
LOCKED = "locked"
DISCONNECTED = "disconnected"
UNKNOWN = "unknown"


def detect() -> dict[str, Any]:
    """Return {state, interactive, reason}."""
    if sys.platform != "win32":
        # On non-Windows the desktop driver itself reports unavailable; treat the
        # session as non-interactive for desktop purposes, honestly.
        return {"state": UNKNOWN, "interactive": False, "reason": "non_windows_platform"}
    try:
        import ctypes

        u = ctypes.windll.user32
        # DESKTOP_SWITCHDESKTOP = 0x0100 — succeeds only when an input desktop is
        # available to this session (fails while locked).
        h = u.OpenInputDesktop(0, False, 0x0100)
        if h:
            u.CloseDesktop(h)
            return {"state": INTERACTIVE, "interactive": True, "reason": "input_desktop_available"}
        return {"state": LOCKED, "interactive": False, "reason": "desktop_locked_or_logged_out"}
    except Exception as e:  # noqa: BLE001
        return {"state": UNKNOWN, "interactive": False, "reason": f"probe_error:{type(e).__name__}"}


def is_interactive() -> bool:
    return detect()["interactive"]
