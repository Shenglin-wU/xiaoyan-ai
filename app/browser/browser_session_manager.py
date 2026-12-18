"""Browser session manager (開發指令 §三) — decide WHICH browser session to use,
never defaulting to the bundled test Chromium.

Decision order (pure, testable):

  existing_window   — a normal browser is already open → take that window over
  installed_browser — none open but Chrome/Edge/Brave is installed → launch it
                      (the system-installed browser, the user's real profile)
  isolated_browser  — ONLY when the user explicitly asks for an isolated/test env,
                      or nothing normal is installed (last resort)

It prefers the user's DEFAULT browser, then a sensible order. It returns a plan;
the worker/connector carries it out.
"""

from __future__ import annotations

from typing import Any, Optional

EXISTING_WINDOW = "existing_window"
INSTALLED_BROWSER = "installed_browser"
ISOLATED_BROWSER = "isolated_browser"

_PREFERENCE_ORDER = ("chrome", "edge", "brave", "firefox")


def _pick(candidates: list[dict], default_browser: Optional[str]) -> Optional[dict]:
    if not candidates:
        return None
    if default_browser:
        d = next((c for c in candidates if c["browser"] == default_browser), None)
        if d:
            return d
    for key in _PREFERENCE_ORDER:
        c = next((c for c in candidates if c["browser"] == key), None)
        if c:
            return c
    return candidates[0]


def choose(discovery: dict[str, Any], *, want_isolated: bool = False) -> dict[str, Any]:
    """Return {mode, browser, executable_path, profile_path, channel, window_handle,
    reason}. `want_isolated` is True only when the user explicitly asked for a
    throwaway/test browser."""
    default = discovery.get("default_browser")
    running = discovery.get("running", [])
    installed = discovery.get("installed", [])

    if want_isolated:
        return _plan(ISOLATED_BROWSER, None, "user_requested_isolated")

    # 1) take over an already-open normal browser window
    win = _pick(running, default)
    if win is not None:
        return _plan(EXISTING_WINDOW, win, "normal_browser_already_open")

    # 2) launch the installed system browser (user's real profile)
    inst = _pick(installed, default)
    if inst is not None:
        return _plan(INSTALLED_BROWSER, inst, "launch_installed_default_browser")

    # 3) last resort: isolated automation browser (bundled)
    return _plan(ISOLATED_BROWSER, None, "no_normal_browser_found")


def _plan(mode: str, browser: Optional[dict], reason: str) -> dict[str, Any]:
    b = browser or {}
    return {
        "mode": mode,
        "browser": b.get("browser", ""),
        "executable_path": b.get("executable_path", ""),
        "profile_path": b.get("profile_path", ""),
        "channel": b.get("channel", ""),
        "window_handle": b.get("window_handle", ""),
        "window_title": b.get("window_title", ""),
        "is_default": b.get("is_default", False),
        "reason": reason,
    }
