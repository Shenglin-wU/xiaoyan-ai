"""User-profile connector (開發指令 §三/§五.C) — how to reach the chosen NORMAL
browser without launching a second hidden Chromium.

Strategies (the worker carries them out):

  uia_visible          — drive the already-open window visibly (UIA + keyboard +
                         mouse); DOM via CDP only if the running browser already
                         exposes a debug endpoint (auxiliary, never required)
  launch_system_channel— launch the installed Chrome/Edge via Playwright `channel`
                         with the user's REAL profile + a remote-debugging port, so
                         CDP controls the real browser/profile (real logins)
  bundled_chromium     — last-resort isolated automation browser

It never reads cookies/passwords; the debug-endpoint probe is a plain HTTP GET to
the local DevTools JSON, used only to learn IF an attachable browser is present.
"""

from __future__ import annotations

from typing import Any, Optional

from app.browser import browser_session_manager as bsm

DEFAULT_DEBUG_PORT = 9222
_LISTENING_WITHIN_S = 0.15


def detect_cdp_endpoint(port: int = DEFAULT_DEBUG_PORT, *, timeout: float = 1.0) -> Optional[str]:
    """Probe the local DevTools endpoint of an already-running, debuggable browser.
    Returns the websocket/base URL string, or None. Read-only; never raises."""
    import json
    import socket
    import urllib.request

    url = f"http://127.0.0.1:{port}/json/version"
    # Is anything listening at all? On Windows a refused connection to this computer is
    # retried until the timeout, so with no debuggable browser (the usual case) the request
    # below took the whole second to say no - and a page read asked twice: two of the
    # 2.4 seconds every page read took (profiled live, 2026-11-12). A listening port
    # answers a connection in a millisecond.
    try:
        socket.create_connection(("127.0.0.1", int(port)), timeout=min(float(timeout), _LISTENING_WITHIN_S)).close()
    except Exception:  # noqa: BLE001 - nothing there
        return None
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
            return data.get("webSocketDebuggerUrl") or url
    except Exception:  # noqa: BLE001 — no debuggable browser present
        return None


def connection_plan(session: dict[str, Any], *, debug_port: int = DEFAULT_DEBUG_PORT) -> dict[str, Any]:
    """Turn a session-manager choice into a concrete connection plan."""
    mode = session.get("mode")
    if mode == bsm.EXISTING_WINDOW:
        cdp = detect_cdp_endpoint(debug_port)
        return {
            "strategy": "uia_visible",
            "primary": "windows_uia_keyboard_mouse",   # §四 — the visible interface
            "cdp_endpoint": cdp,                         # auxiliary understanding only
            "dom_available": bool(cdp),
            "window_handle": session.get("window_handle", ""),
            "browser": session.get("browser", ""),
            "reason": session.get("reason", ""),
        }
    if mode == bsm.INSTALLED_BROWSER:
        return {
            "strategy": "launch_system_channel",
            "channel": session.get("channel") or "chrome",
            "executable_path": session.get("executable_path", ""),
            "profile_path": session.get("profile_path", ""),  # the user's REAL profile
            "debug_port": debug_port,
            # launch args keep the user's session safe (no first-run wipe, no restore
            # bubble); the real profile carries existing logins.
            "args": ["--no-first-run", "--no-default-browser-check",
                     "--start-maximized",
                     "--disable-session-crashed-bubble",
                     f"--remote-debugging-port={debug_port}"],
            "browser": session.get("browser", ""),
            "reason": session.get("reason", ""),
        }
    return {
        "strategy": "bundled_chromium",
        "reason": session.get("reason", "isolated_last_resort"),
    }
