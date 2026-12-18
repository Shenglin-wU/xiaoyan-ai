"""Tab strip reader (開發指令 §四) — read the normal browser's tab strip via UIA so
existing tabs can be reused WITHOUT an extension. With the COM backend it reads the
real tab strip; without it, it honestly reports the active tab (from the window
title) so the caller still protects the control tab and can open a new tab.
"""

from __future__ import annotations

import re
from typing import Any

from app.browser import tab_matcher, windows_uia_bridge as uia


_CHROME_BAND_RATIO = 0.10


def _in_the_tab_strip(handle: str, elements: list) -> list:
    """Keep only tab items sitting in the window's top chrome band.

    Generic: no site knows about this, and a page's own tab widget sits inside the
    document area, well below the browser's own strip.
    """
    try:
        from app.desktop.drivers import windows_uia as win

        box = (win.window_info(int(handle)) or {}).get("bounds") or {}
        top, height = int(box.get("top", 0)), int(box.get("height", 0))
    except Exception:  # noqa: BLE001
        return elements
    if height <= 0:
        return elements
    limit = top + max(48, int(height * _CHROME_BAND_RATIO))
    kept = []
    for e in elements:
        bounds = e.get("bounds")
        if not bounds:
            continue
        element_top = bounds[1] if isinstance(bounds, (list, tuple)) else bounds.get("top")
        if element_top is None or int(element_top) <= limit:
            kept.append(e)
    return kept


def read_tabs(handle: str) -> dict[str, Any]:
    """Return {available, full, tabs:[{tab_ref,title,selected,bounds,probable_domain,
    protected}]}. full=False means only the active tab is known (no UIA tab tree)."""
    try:
        res = uia.tab_items_for_window(handle) if handle else {"elements": []}
    except Exception:  # noqa: BLE001 - the general walk below still finds a short strip
        res = {"elements": []}
    if not res.get("elements"):
        res = uia.elements_for_window(handle) if handle else {"elements": []}
    tab_els = [e for e in res.get("elements", []) if (e.get("role") or "").lower() in ("tab", "tabitem", "50019")]
    # A web page can have tabs of its own. On the 實價登錄 site they were read as the
    # browser's tabs - 買賣查詢 / 租賃查詢 / 預售屋查詢 - none of them selected, so the
    # active tab could not be identified at all. The browser's tab strip is part of
    # the browser chrome, at the very top of the window, above the page.
    tab_els = _in_the_tab_strip(handle, tab_els)
    if res.get("full_tree") and tab_els:
        tabs = []
        active_title = _active_tab_title(handle)
        # The tab's own word first (SelectionItem.IsSelected); the title comparison only
        # when no tab says it is selected - a tab named 「Google」 is inside the title of
        # every Google page's window.
        told = any(e.get("selected") for e in tab_els)
        for i, e in enumerate(tab_els):
            title = e.get("name", "")
            selected = bool(e.get("selected")) if told else _title_matches_window(title, active_title)
            tabs.append({"tab_ref": f"uia-tab:{i}", "title": title, "tab_id": e.get("tab_id", ""),
                         "selected": selected, "bounds": e.get("bounds"),
                         "probable_domain": _domain_from_title(title),
                         "protected": _is_control(title)})
        return {"available": True, "full": True, "tabs": tabs}
    # No UIA tab tree — honest: report the active tab from the window title only.
    active = _active_tab_title(handle)
    if not active:
        return {"available": False, "full": False, "tabs": []}
    return {"available": True, "full": False, "tabs": [{
        "tab_ref": "uia-tab:active", "title": active, "selected": True,
        "bounds": None, "probable_domain": _domain_from_title(active),
        "protected": _is_control(active)}]}


def _active_tab_title(handle: str) -> str:
    try:
        from app.desktop.drivers import windows_uia as win
        return (win.window_info(int(handle)) or {}).get("title", "")
    except Exception:  # noqa: BLE001
        return ""


def _is_control(title: str) -> bool:
    from app.browser import tab_policy
    return tab_policy.classify_title(title) == tab_policy.CONTROL


# What the browser itself appends to a tab's NAME (never to the window's title): that the
# tab is making sound, muted, heavy on memory, put to sleep, or failed to load.
_TAB_NOTE_RE = re.compile(
    r"(?:\s+[-–—]\s+(?:音訊播放中|播放音訊|音訊已靜音|已靜音|高記憶體用量|閒置分頁|已釋出\s*[\d.,]+\s*[KMG]B|"
    r"[\d.,]+\s*[KMG]B(?:\s*freed)?|網路錯誤|當機|audio playing|playing audio|audio muted|"
    r"high memory usage|inactive tab|network error|crashed))+\s*$", re.I)


def without_tab_notes(title: str) -> str:
    return _TAB_NOTE_RE.sub("", title or "").strip()


def tab_notes(title: str) -> str:
    """Only what the browser added after the page's own title (「 - 音訊播放中」)."""
    found = _TAB_NOTE_RE.search(title or "")
    return found.group(0) if found else ""


def _title_matches_window(tab_title: str, window_title: str) -> bool:
    t = without_tab_notes(tab_title).lower()
    w = (window_title or "").strip().lower()
    if not t or not w:
        return False
    return t in w or w.startswith(t)


_BROWSER_SUFFIXES = ("google chrome", "microsoft​ edge", "microsoft edge", "brave",
                     "firefox", "mozilla firefox", "chromium", "opera")


def _without_browser_name(title: str) -> str:
    """Drop the browser's own name from a window title.

    Every Chrome window ends in 「 - Google Chrome」, so matching site names against
    the raw title reported google.com for whatever page was open - which would let a
    task believe it had reached Google when it had not.
    """
    t = (title or "").strip()
    low = t.lower()
    for suffix in _BROWSER_SUFFIXES:
        for dash in (" - ", " – ", " — "):
            tail = dash + suffix
            if low.endswith(tail):
                return t[: len(t) - len(tail)].strip()
    return t


def _domain_from_title(title: str) -> str:
    t = _without_browser_name(title).lower()
    for d in ("youtube", "facebook", "google", "maps", "gmail", "lvr.land", "591"):
        if d in t:
            return d + (".com" if "." not in d else "")
    return ""
