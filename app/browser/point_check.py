"""Is the control a page read found at a point STILL what lies there, right before a click?

A mouse event lands on whatever is at the point when the button goes down, and a point was
read some time before: a row deleted brings the next row's button to the same spot, a dialog
covers the page, a 「儲存」 is redrawn as a 「刪除」. Every route that clicks at a point taken
from a read asks this first (UIA identity fix, 2026-11-28). It answers yes only when Windows'
own hit test at that place reaches a control of the same box and name; a control with no
name cannot be confirmed by it and is not clicked.
"""

from __future__ import annotations

from typing import Any


def still_there(handle, target: dict) -> dict[str, Any]:
    """{ok, reason, on_top}. Reading only: nothing is clicked or moved."""
    from app.browser import page_element

    name = page_element.name_of(target or {})
    bounds = (target or {}).get("bounds")
    if not name:
        return {"ok": False, "reason": "no_name_to_confirm"}
    if not (isinstance(bounds, (list, tuple)) and len(bounds) == 4):
        return {"ok": False, "reason": "no_place_to_confirm"}
    if not handle:
        return {"ok": False, "reason": "no_window"}
    try:
        from app.browser import windows_uia_bridge as bridge

        top = bridge.what_is_on_top(handle, list(bounds), name)
    except Exception as exc:  # noqa: BLE001 - not knowing is not 「still there」
        return {"ok": False, "reason": f"error:{type(exc).__name__}"}
    if top.get("state") == "clear":
        return {"ok": True, "reason": "", "on_top": top}
    return {"ok": False, "reason": top.get("reason") or top.get("state") or "unknown", "on_top": top}
