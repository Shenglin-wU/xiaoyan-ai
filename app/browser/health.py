"""Browser health — deeper than "can I import playwright".

`report()` returns the full field set; `capability_ok()` is the cached gate that
decides whether browser tools may be exposed to the LLM. Exposure requires the
toolchain to be genuinely runnable (playwright + a real Chromium executable +
a startable worker). The live fields (context_alive / page_alive) only become
true after the first navigation, so they are reported but not required for
exposure — a browser tool would otherwise never be listed until first used.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from app.browser import service

_CACHE_TTL = 30.0
_cache = {"ts": 0.0, "ok": False, "report": {}}


def _fresh_report() -> dict:
    if not service.installed():
        return {
            "playwright_installed": False,
            "chromium_executable_exists": False,
            "worker_running": False,
            "browser_initialized": False,
            "context_alive": False,
            "page_alive": False,
            "health_check_success": False,
            "state": "not_installed",
        }
    # warm() runs in the worker thread; it starts Playwright (idempotent) and
    # checks the Chromium executable WITHOUT opening a visible window.
    warm = service.execute("warm", timeout=30)
    st = service.state()
    exe = warm.get("chromium_executable")
    chromium_ok = bool(warm.get("success")) and bool(exe) and Path(str(exe)).exists()
    return {
        "playwright_installed": True,
        "chromium_executable_exists": chromium_ok,
        "chromium_executable": exe,
        "worker_running": bool(st.get("worker_running")),
        "browser_initialized": bool(st.get("initialized")),
        "context_alive": bool(st.get("context_alive")),
        "page_alive": bool(st.get("page_alive")),
        "health_check_success": bool(warm.get("success")),
        "state": st.get("state"),
        "last_error_type": st.get("last_error_type"),
    }


def report(force: bool = False) -> dict:
    now = time.monotonic()
    if force or (now - _cache["ts"]) > _CACHE_TTL:
        rep = _fresh_report()
        _cache.update(ts=now, report=rep,
                      ok=(rep["playwright_installed"] and rep["chromium_executable_exists"]
                          and rep["worker_running"] and rep["browser_initialized"]
                          and rep["health_check_success"]))
    return _cache["report"]


def capability_ok() -> bool:
    if os.environ.get("XIAOYAN_BROWSER_DISABLE", "").strip().lower() in ("1", "true", "on"):
        return False
    report()
    return bool(_cache["ok"])


def invalidate() -> None:
    _cache["ts"] = 0.0
