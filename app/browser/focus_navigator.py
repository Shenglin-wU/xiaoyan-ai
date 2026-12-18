"""Keyboard focus navigator (開發指令: 低資源本機瀏覽器 §八).

Canonical focus-traversal backend: Tab/Shift+Tab through the page's focusable
elements, reading each focused element's accessible name / role / bounds, and
collect the ones that look like real result links — skipping ads, Shorts, the
search box, filters and the nav bar. Bounded by a max-steps budget so it can't run
away. Works with no DOM and no Vision. The low-level Tab+read is in
keyboard_focus_nav; this adds the §八 filtering + budget and is the name the
controller/extractor use.
"""

from __future__ import annotations

from typing import Any

from app.browser import keyboard_focus_nav as _kbd

_SKIP_NAME_MARKERS = ("搜尋", "search", "篩選", "filter", "登入", "sign in", "shorts",
                      "廣告", "贊助", "sponsored", "首頁", "home", "訂閱", "subscribe",
                      "設定", "settings", "選單", "menu")


def available() -> bool:
    return _kbd.available()


def _keep(link: dict) -> bool:
    name = (link.get("name") or "").strip().lower()
    if not name or not link.get("clickable_point"):
        return False
    if (link.get("href") or "").lower().find("/shorts/") >= 0:
        return False
    return not any(m in name for m in _SKIP_NAME_MARKERS)


def collect(handle: str, *, max_steps: int = 30) -> dict[str, Any]:
    """Return {available, source, links} of result-like focusable links (§八)."""
    r = _kbd.collect_focusable_links(handle, max_tabs=max_steps)
    if not r.get("available"):
        return {"available": False, "source": "focus", "links": [],
                "reason": r.get("reason", "keyboard_nav_unavailable")}
    links = [dict(link, source="focus") for link in r.get("links", []) if _keep(link)]
    return {"available": bool(links), "source": "focus", "links": links,
            "reason": "focus_links" if links else "no_eligible_focus_links"}
