"""Keyboard-focus navigation fallback (開發指令: 低資源本機瀏覽器 §四).

When neither UIA nor MSAA exposes the page links, we can still enumerate the
focusable elements the way a keyboard user does: Tab through the page and read the
FOCUSED element (UIA GetFocusedElement) at each step, collecting links with real
bounds. This is intrusive (it moves focus) so it is a LAST resort before CPU vision
— but it works on a normal browser with no extension/CDP and no high-end GPU.

Honest available=False when UIA isn't present (we need GetFocusedElement to read the
focused node); we never fabricate a candidate.
"""

from __future__ import annotations

import time
from typing import Any

from app.browser import windows_uia_bridge as uia
from app.desktop.drivers import keyboard


def available() -> bool:
    return uia.full_tree_available() and keyboard.available()


def collect_focusable_links(handle: str, *, max_tabs: int = 40,
                            settle_s: float = 0.05) -> dict[str, Any]:
    """Tab through the page and collect focusable LINKS via the focused element.
    Stops early when focus cycles back (a name+bounds we've already seen twice)."""
    if not available() or not handle:
        return {"available": False, "links": [], "reason": "keyboard_nav_unavailable"}
    try:
        from app.browser import existing_browser_executor as exec_uia

        exec_uia.focus(handle)
        iuia = uia._uia()  # noqa: SLF001 — shared UIA factory
    except Exception as e:  # noqa: BLE001
        return {"available": False, "links": [], "reason": f"focus_error:{type(e).__name__}"}

    links: list[dict] = []
    seen: dict = {}
    repeats = 0
    for i in range(max_tabs):
        keyboard.press_key("Tab")
        time.sleep(settle_s)
        try:
            e = iuia.GetFocusedElement()
        except Exception:  # noqa: BLE001
            continue
        node = uia._node(e, f"kbd:{i}") if e else None  # noqa: SLF001
        if not node:
            continue
        key = (node["name"].strip(), tuple(node["bounds"] or []))
        if key in seen:
            repeats += 1
            if repeats >= 3:        # focus has cycled — stop
                break
            continue
        seen[key] = True
        if node["role"] == "link" and node["name"].strip() and node["clickable_point"] \
                and node["visible"]:
            node["href"] = ""
            links.append(node)
    return {"available": bool(links), "source": "keyboard_focus", "links": links,
            "reason": "keyboard_focus_links" if links else "no_links_via_keyboard"}
