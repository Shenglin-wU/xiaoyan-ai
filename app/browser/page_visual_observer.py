"""Page visual observer (開發指令 §三) — capture the current browser screen and turn
it into structured clickable targets via Vision, carrying the capture geometry so
the action executor can map target bounds back to real screen coordinates.

This is the real Vision path for a normal browser (no extension/CDP). Honest when
no vision provider is configured.
"""

from __future__ import annotations

from typing import Any

from app.browser import vision_observer
from app.desktop import window_capture


_MARKABLE = {"button", "link", "edit", "list", "listbox", "combobox", "checkbox", "radio", "menuitem",
             "tab", "tabitem", "image", "listitem", "treeitem", "hyperlink", "splitbutton"}


def marks_for(handle: str, cap: dict) -> list[dict]:
    """The page's operable controls as boxes in screenshot pixels, for numbered marks
    (vision_observer.observe(marks=)). Accessibility only; [] when nothing is readable
    (a canvas page keeps the plain look)."""
    try:
        from app.browser import windows_uia_bridge as bridge

        els = bridge.page_elements_for_window(str(handle), attempts=1).get("elements") or []
    except Exception:  # noqa: BLE001
        return []
    try:
        (ox, oy), (w, h), (iw, ih) = cap["origin"], cap["size"], cap["image_size"]
        sx, sy = iw / float(w), ih / float(h)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return []
    out = []
    for e in els:
        b = e.get("bounds")
        if not b or not e.get("visible", True) or str(e.get("role") or "").lower() not in _MARKABLE:
            continue
        x1, y1 = (b[0] - ox) * sx, (b[1] - oy) * sy
        x2, y2 = (b[2] - ox) * sx, (b[3] - oy) * sy
        x1, y1, x2, y2 = max(0, x1), max(0, y1), min(iw - 1, x2), min(ih - 1, y2)
        if x2 - x1 < 8 or y2 - y1 < 8:
            continue
        out.append({"bounds": [int(x1), int(y1), int(x2), int(y2)], "name": str(e.get("name") or ""),
                    "role": str(e.get("role") or "")})
    out.sort(key=lambda m: (m["bounds"][1] // 20, m["bounds"][0]))
    return out


def observe(goal: str = "", handle: str = "") -> dict[str, Any]:
    """Only the target browser window is captured. This took the whole PRIMARY screen:
    with the owner's Chrome on the left-hand monitor the model looked at another
    window entirely (a canvas button on the page was 「not there」), and the primary
    screen can hold 小言's own chat."""
    if handle:
        cap = window_capture.capture_window(handle)
    else:
        from app.browser import scoped_capture

        cap = scoped_capture.capture_target_window()
    if not cap.get("ok"):
        return {"available": False, "reason": cap.get("reason", "capture_failed"),
                "clickable_targets": []}
    obs = vision_observer.observe(cap["path"], goal=goal,
                                  marks=marks_for(handle or cap.get("handle", ""), cap))
    if not obs.get("available") or not obs.get("clickable_targets"):
        try:
            from app.browser import visual_template_locator as vtl
            tpl = vtl.locate(cap["path"], goal=goal)
            if tpl.get("clickable_targets"):
                obs = {**obs, "available": True, "reason": "cpu_template",
                       "page_type": obs.get("page_type", "unknown"),
                       "clickable_targets": tpl["clickable_targets"]}
        except Exception:  # noqa: BLE001
            pass
    obs["capture"] = {"origin": cap["origin"], "size": cap["size"],
                      "image_size": cap["image_size"], "path": cap["path"]}
    return obs
