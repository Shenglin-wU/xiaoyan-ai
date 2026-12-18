"""Keep 小言's bundled browser from STEALING the user's foreground focus.

Step 1 of "open an independent BACKGROUND browser, not a foreground one": the bundled
Chromium launches visible (so the user can still see / verify the page) but must not
seize the window the user is actively typing in. Chromium grabs the foreground when it
starts, so we capture the user's current foreground window BEFORE launch and restore it
AFTER — focus returns to whatever the user was doing; the browser stays visible, just
not in front.

Everything here is best-effort and NEVER raises: a focus hiccup must never break the
browser launch. The Win32 get/set are injected so the decision logic is unit-testable
without a desktop. (A later chunk can move to launch-minimized + show-without-activate
for zero flash; this chunk returns focus to the user, verifiable on the real machine.)
"""

from __future__ import annotations

import os
from typing import Callable, Optional

# Env kill-switch: XIAOYAN_BROWSER_BACKGROUND=0 forces focus-stealing (debug a visible
# focused window) regardless of the user's chosen mode.
_ENV = "XIAOYAN_BROWSER_BACKGROUND"


def background_enabled() -> bool:
    """True -> restore the user's focus after launch (background mode). Decided by the
    user's window mode (default background), with the env var as a hard kill-switch."""
    if os.environ.get(_ENV, "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    try:
        from app.browser import window_mode

        return window_mode.is_background()
    except Exception:  # noqa: BLE001 - default to the safe (non-seizing) background mode
        return True


def _default_get_fg() -> Optional[dict]:
    from app.desktop.drivers import windows_uia

    return windows_uia.get_foreground()


def _default_focus(handle: str) -> bool:
    from app.desktop.drivers import windows_uia

    return bool(windows_uia.focus(handle))


def capture_foreground(get_fg: Callable[[], Optional[dict]] = _default_get_fg) -> Optional[str]:
    """The user's current foreground window handle (to restore later), or None.
    Never raises."""
    try:
        fg = get_fg() or {}
        handle = fg.get("window_handle")
        return handle if handle and handle != "0" else None
    except Exception:  # noqa: BLE001 - focus bookkeeping must never break a launch
        return None


def restore_foreground(handle: Optional[str],
                       focus: Callable[[str], bool] = _default_focus) -> bool:
    """Return focus to a previously-captured window. No-op (False) if nothing was
    captured or it fails. Never raises."""
    if not handle:
        return False
    try:
        return bool(focus(handle))
    except Exception:  # noqa: BLE001
        return False
