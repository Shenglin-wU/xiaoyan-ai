"""Chrome profile manager (通用 Agent 核心 §三) — manage a DEDICATED, debuggable Chrome
for 小言's DOM/CDP eye, without disturbing the user's everyday browser. It builds the
launch args (`--remote-debugging-port=<port> --user-data-dir=<xiaoyan profile>`), finds
an installed Chrome/Edge, and can launch it. Site-agnostic; no per-site logic.

The dedicated profile lives under DATA_ROOT so the user's real profile/logins are never
touched. The user logs into Facebook/Gmail/etc once IN this profile; from then on 小言
controls a real, logged-in, CDP-readable Chrome.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Optional

from app import paths

DEFAULT_DEBUG_PORT = 9222
PROFILE_DIR: Path = paths.DATA_ROOT / "chrome_cdp_profile"


def profile_dir() -> str:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    return str(PROFILE_DIR)


def find_chrome() -> str:
    """Path to an installed Chrome/Edge (never Chrome-for-Testing / bundled)."""
    try:
        from app.browser import system_browser_discovery as disc
        d = disc.discover_all()
        for key in ("chrome", "edge", "brave"):
            b = next((x for x in d.get("installed", []) if x.get("browser") == key
                      and x.get("executable_path")), None)
            if b:
                return b["executable_path"]
        inst = d.get("installed") or []
        return inst[0]["executable_path"] if inst else ""
    except Exception:  # noqa: BLE001
        return ""


def launch_args(*, port: int = DEFAULT_DEBUG_PORT, profile: Optional[str] = None) -> list[str]:
    """The CDP launch args for the dedicated profile (no user-session damage)."""
    return [
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile or profile_dir()}",
        "--no-first-run", "--no-default-browser-check",
        "--start-maximized",
        "--disable-session-crashed-bubble",
        "--disable-features=InfiniteSessionRestore",
        "--hide-crash-restore-bubble",
    ]


def is_debuggable(port: int = DEFAULT_DEBUG_PORT) -> bool:
    from app.browser import user_profile_connector as upc
    return bool(upc.detect_cdp_endpoint(port))


def ensure_launched(*, port: int = DEFAULT_DEBUG_PORT, wait_s: float = 6.0) -> dict[str, Any]:
    """Connect to an already-debuggable Chrome on `port`, or launch the dedicated profile
    Chrome with the debug port. Returns {ok, endpoint, launched, reason}."""
    from app.browser import user_profile_connector as upc

    ep = upc.detect_cdp_endpoint(port)
    if ep:
        return {"ok": True, "endpoint": ep, "launched": False, "reason": "already_debuggable"}
    exe = find_chrome()
    if not exe:
        return {"ok": False, "endpoint": None, "launched": False, "reason": "chrome_not_found"}
    try:
        import time
        subprocess.Popen([exe, *launch_args(port=port)], close_fds=True)
        deadline = wait_s
        step = 0.4
        while deadline > 0:
            time.sleep(step)
            deadline -= step
            ep = upc.detect_cdp_endpoint(port)
            if ep:
                return {"ok": True, "endpoint": ep, "launched": True, "reason": "launched"}
        return {"ok": False, "endpoint": None, "launched": True, "reason": "launch_timeout"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "endpoint": None, "launched": False,
                "reason": f"launch_error:{type(e).__name__}"}
