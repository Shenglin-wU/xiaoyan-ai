"""CDP connector (通用 Agent 核心 §三) — connect 小言 to a debuggable Chrome over CDP via
Playwright `connect_over_cdp`, so it can read the real DOM and act on it. Site-agnostic.

Each operation is self-contained (open Playwright → connect_over_cdp → use the active
page → close), serialized by a lock, so it is thread-safe under FastAPI's threadpool and
never fights the bundled worker's Playwright. Honest by construction: if Playwright or a
debuggable Chrome is unavailable, every call returns a `{available: False, reason}` and
the caller falls through to UIA/Vision. No fabrication.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from app.browser import chrome_profile_manager as cpm

_LOCK = threading.RLock()
_AUTO_LAUNCH = False   # set True to allow ensure() to launch the dedicated Chrome


def set_auto_launch(enabled: bool) -> None:
    global _AUTO_LAUNCH
    _AUTO_LAUNCH = bool(enabled)


# 「No debuggable browser」 is remembered for a moment: one page read asked several times
# (the DOM layer, then the fallbacks), and every read of a long job asked again.
_NONE_FOR_S = 20.0
_NONE_UNTIL: dict[int, float] = {}


def endpoint(port: int = cpm.DEFAULT_DEBUG_PORT) -> Optional[str]:
    import time

    from app.browser import user_profile_connector as upc

    if time.monotonic() < _NONE_UNTIL.get(int(port), 0.0):
        return None
    found = upc.detect_cdp_endpoint(port)
    if not found:
        _NONE_UNTIL[int(port)] = time.monotonic() + _NONE_FOR_S
    return found


def forget_no_endpoint(port: int = cpm.DEFAULT_DEBUG_PORT) -> None:
    """A debuggable browser was just started: look again at once."""
    _NONE_UNTIL.pop(int(port), None)


def available(port: int = cpm.DEFAULT_DEBUG_PORT) -> bool:
    """A debuggable Chrome is reachable AND Playwright is importable."""
    if not endpoint(port):
        return False
    try:
        import playwright  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _auto_launch_enabled() -> bool:
    if _AUTO_LAUNCH:
        return True
    try:
        from app.db import database
        return bool(database.get_setting("dom_cdp_enabled", False))
    except Exception:  # noqa: BLE001
        return False


def ensure(port: int = cpm.DEFAULT_DEBUG_PORT) -> dict[str, Any]:
    """Ensure a debuggable Chrome exists (launch the dedicated profile if the user opted
    in via the dom_cdp_enabled setting / auto-launch). Returns {ok, endpoint, reason}."""
    ep = endpoint(port)
    if ep:
        return {"ok": True, "endpoint": ep, "reason": "already_debuggable"}
    if _auto_launch_enabled():
        r = cpm.ensure_launched(port=port)
        forget_no_endpoint(port)
        return {"ok": r["ok"], "endpoint": r["endpoint"], "reason": r["reason"]}
    return {"ok": False, "endpoint": None, "reason": "no_cdp"}


def _active_page(browser):
    """Pick the active, real page (skip about:blank / devtools when possible)."""
    pages = []
    for ctx in browser.contexts:
        pages.extend(ctx.pages)
    if not pages:
        return None
    real = [p for p in pages if not (p.url or "").startswith(("about:", "devtools://", "chrome://"))]
    return (real or pages)[-1]


def with_page(fn: Callable[[Any], Any], *, port: int = cpm.DEFAULT_DEBUG_PORT) -> dict[str, Any]:
    """Connect over CDP, run fn(page) on the active page, return {available, result,
    reason}. Self-contained + lock-serialized; never raises."""
    ep = endpoint(port)
    if not ep:
        e = ensure(port)
        ep = e.get("endpoint")
        if not ep:
            return {"available": False, "result": None, "reason": e.get("reason", "no_cdp")}
    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001
        return {"available": False, "result": None, "reason": "playwright_unavailable"}

    with _LOCK:
        pw = None
        browser = None
        try:
            pw = sync_playwright().start()
            browser = pw.chromium.connect_over_cdp(ep)
            page = _active_page(browser)
            if page is None:
                return {"available": False, "result": None, "reason": "no_active_page"}
            result = fn(page)
            return {"available": True, "result": result, "reason": ""}
        except Exception as ex:  # noqa: BLE001
            return {"available": False, "result": None,
                    "reason": f"cdp_error:{type(ex).__name__}"}
        finally:
            try:
                if browser is not None:
                    browser.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                if pw is not None:
                    pw.stop()
            except Exception:  # noqa: BLE001
                pass
