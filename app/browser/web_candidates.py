"""Web candidate_pool builder (開發指令: 低資源本機瀏覽器 §一/§三/§五).

Turns the LIVE web page in the user's normal browser into a REAL, ranked
candidate_pool of clickable result links — never a mock. Backend priority
(low-resource, local-first, no extension / CDP / Chrome-for-Testing, no high-end
GPU):

    1. UIA document subtree   (windows_uia_bridge.web_content_links)
    2. MSAA / IAccessible     (msaa_reader.web_content_links)
    3. keyboard focus walk    (keyboard_focus_nav.collect_focusable_links)
    4. CPU vision (last)       (vision_observer — honest if no provider)

Each candidate carries a real clickable_point (screen px, centre of its bounds) so
the local controller can click it by coordinate — site-agnostic, no hard-coded
YouTube coordinates. Ad / Shorts / nav links are excluded generically.
"""

from __future__ import annotations

from typing import Any

from app.agent import candidate_ranker

# Generic exclusions (not per-site): Shorts and obvious ad/sponsored chrome.
_SHORTS_MARKERS = ("/shorts/", " shorts", "shorts ")
_AD_NAME_MARKERS = ("廣告", "贊助")
_AD_LOW_MARKERS = ("sponsored", " ad ", "· ad", "ad ·")


def _window_rect(handle: str):
    try:
        import ctypes
        from ctypes import wintypes

        r = wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(int(handle), ctypes.byref(r))
        if r.right > r.left and r.bottom > r.top:
            return [r.left, r.top, r.right, r.bottom]
    except Exception:  # noqa: BLE001
        pass
    return None


def _in_rect(point, rect) -> bool:
    if not rect or not point:
        return True
    x, y = point
    return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]


def _classify(name: str, href: str) -> dict:
    low = (name or "").lower()
    hl = (href or "").lower()
    is_shorts = any(m in hl for m in _SHORTS_MARKERS) or any(m in (" " + low + " ")
                                                             for m in _SHORTS_MARKERS)
    is_ad = any(m in name for m in _AD_NAME_MARKERS) or any(m in (" " + low + " ")
                                                            for m in _AD_LOW_MARKERS)
    return {"is_shorts": is_shorts, "is_ad_like": is_ad, "is_sponsored_like": is_ad}


def links_to_candidates(links: list[dict], *, window_rect=None) -> list[dict]:
    """Pure: normalise raw accessibility links into ranked-ready candidates with a
    candidate_id + in_viewport flag. Excludes Shorts up front (never a music task's
    target); ads are flagged for the ranker to exclude."""
    out = []
    for i, l in enumerate(links):
        name = (l.get("name") or "").strip()
        if not name:
            continue
        pt = l.get("clickable_point")
        if not pt:
            continue
        cls = _classify(name, l.get("href", ""))
        if cls["is_shorts"]:
            continue
        out.append({
            "candidate_id": f"wc{i + 1}", "ref": l.get("ref") or f"wc{i + 1}",
            "name": name, "text": name, "href": l.get("href", ""), "role": "link",
            "visible": bool(l.get("visible", True)),
            "in_viewport": _in_rect(pt, window_rect),
            "enabled": True, "bounds": l.get("bounds"), "clickable_point": pt,
            **cls,
        })
    return out


def _goal(query: str) -> dict:
    return {"goal_type": "play_relevant_media", "search_query": query or "",
            "selection_policy": {"exclude_ads": True, "exclude_sponsored": True,
                                 "prefer_visible": True, "prefer_video": True,
                                 "prefer_watch_page": True, "choose_best_relevant": True}}


def _gather_links(handle: str) -> dict[str, Any]:
    """Accessibility chain (UIA → MSAA → IAccessible2) then keyboard focus. The first
    backend that yields links wins; honest empty otherwise (caller uses visual)."""
    from app.browser import accessibility_backends, focus_navigator

    a = accessibility_backends.read_links(handle)
    if a.get("available") and a.get("links"):
        return a
    f = focus_navigator.collect(handle)
    if f.get("available") and f.get("links"):
        return f
    return {"available": False, "links": [], "reason": "no_accessibility_links",
            "source": ""}


def build_pool(handle: str, *, query: str = "", intent: str = "play_media") -> dict[str, Any]:
    """Build a REAL ranked candidate_pool from the live page. Returns
    {available, source, candidates, ranked, count, confidence, reason}. available=
    False (honest) only when NO backend exposed any link — the caller then uses CPU
    vision; it never returns a fabricated pool."""
    raw = _gather_links(handle)
    if not raw.get("available"):
        return {"available": False, "source": "", "candidates": [], "ranked": [],
                "count": 0, "reason": raw.get("reason", "no_accessibility_links")}
    cands = links_to_candidates(raw["links"], window_rect=_window_rect(handle))
    if not cands:
        return {"available": False, "source": raw.get("source", ""), "candidates": [],
                "ranked": [], "count": 0, "reason": "links_found_but_none_eligible"}
    ranking = candidate_ranker.rank(_goal(query), cands)
    # keep the clickable_point on each ranked entry (ranker drops it)
    by_id = {c["candidate_id"]: c for c in cands}
    ranked = []
    for r in ranking["ranked_candidates"]:
        c = by_id.get(r.get("candidate_id"), {})
        ranked.append({**r, "clickable_point": c.get("clickable_point"),
                       "bounds": c.get("bounds")})
    return {"available": True, "source": raw.get("source", ""), "candidates": cands,
            "ranked": ranked, "count": len(cands),
            "confidence": ranking["confidence"],
            "excluded_count": ranking["excluded_count"],
            "needs_clarification": ranking["needs_clarification"],
            "reason": "ok"}
