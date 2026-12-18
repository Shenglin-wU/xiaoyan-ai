"""Browser discovery API (開發指令 §二) — read-only view of the user's normal
installed/running browsers and which session 小言 would take over. No launch, no
secrets; used by the UI/diagnostics to confirm 小言 uses the real browser, not the
bundled test Chromium.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.browser import service as browser_service
from app.logging_setup import get_logger

logger = get_logger("app.api.browser")
api = APIRouter(prefix="/api")


@api.get("/browser/discover")
def browser_discover() -> dict:
    try:
        r = browser_service.execute("detect_browser", {}, timeout=15)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}
    if not r.get("success"):
        return {"ok": False, "reason": r.get("error_type", "detect_failed")}
    return {"ok": True, "discovery": r.get("discovery"), "session": r.get("session"),
            "connection": r.get("connection")}
