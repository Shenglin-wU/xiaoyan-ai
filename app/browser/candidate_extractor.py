"""Candidate extractor (開發指令: 低資源本機瀏覽器 §六).

Canonical builder of the REAL candidate_pool (§六 schema) from the live page, using
the full low-resource chain: accessibility (UIA → MSAA → IA2) → keyboard focus →
lightweight CPU visual. Never a mock; honest empty only when EVERY local tier fails.

The accessibility/focus tiers come from web_candidates (the proven extractor); this
module adds the §六 schema fields (source / is_live / attempted / rejected /
confidence / page_state / revision) and the visual tier so the controller has one
canonical entry point.
"""

from __future__ import annotations

from typing import Any

from app.browser import web_candidates

_rev = {"n": 0}
_LIVE_MARKERS = ("直播", "live now", " live ", "premiere", "首播")


def _is_live(name: str) -> bool:
    low = (" " + (name or "").lower() + " ")
    return any(m in low for m in _LIVE_MARKERS)


def _schema(c: dict, *, source: str) -> dict:
    return {
        "candidate_id": c.get("candidate_id") or c.get("ref"),
        "source": c.get("source") or source,
        "role": c.get("role", "link"),
        "label": c.get("name") or c.get("label", ""),
        "name": c.get("name") or c.get("label", ""),
        "text": c.get("text") or c.get("name", ""),
        "bounds": c.get("bounds"),
        "clickable_point": c.get("clickable_point"),
        "href": c.get("href"),
        "visible": bool(c.get("visible", True)),
        "enabled": bool(c.get("enabled", True)),
        "is_ad": bool(c.get("is_ad_like") or c.get("is_ad")),
        "is_shorts": bool(c.get("is_shorts")),
        "is_live": _is_live(c.get("name") or c.get("label", "")),
        "attempted": False,
        "rejected": False,
        "confidence": float(c.get("score", c.get("confidence", 0.0)) or 0.0),
    }


def extract(handle: str, *, query: str = "", intent: str = "play_media") -> dict[str, Any]:
    """Return {available, page_state, revision, source, candidates, ranked, count,
    reason}. candidates/ranked follow the §六 schema; clickable_point is preserved so
    the action loop can click by Invoke or by bounds."""
    _rev["n"] += 1
    rev = _rev["n"]
    pool = web_candidates.build_pool(handle, query=query, intent=intent)
    if pool.get("available") and pool.get("ranked"):
        src = pool.get("source", "")
        raw_candidates = pool.get("candidates") or pool.get("ranked") or []
        by_id = {c.get("candidate_id"): c for c in raw_candidates}
        ranked = [_schema({**by_id.get(r.get("candidate_id"), {}), **r}, source=src)
                  for r in pool["ranked"]]
        cands = [_schema(c, source=src) for c in raw_candidates]
        return {"available": True, "page_state": "results_visible", "revision": rev,
                "source": src, "candidates": cands, "ranked": ranked,
                "count": len(cands), "reason": "ok"}

    # Last local tier: lightweight CPU visual regions (no GPU, no remote API).
    from app.browser import lightweight_visual_locator as visual

    vr = visual.locate_clickable_regions()
    if vr.get("available") and vr.get("regions"):
        cands = []
        for i, reg in enumerate(vr["regions"][:8]):
            cands.append(_schema({"candidate_id": f"vis{i + 1}", "role": "video_result",
                                  "name": f"畫面候選 {i + 1}", "bounds": reg["bounds"],
                                  "clickable_point": reg["clickable_point"],
                                  "confidence": reg["confidence"], "source": "visual"},
                                 source="visual"))
        return {"available": True, "page_state": "results_visible", "revision": rev,
                "source": "visual", "candidates": cands, "ranked": cands,
                "count": len(cands), "reason": "visual_fallback"}

    return {"available": False, "page_state": "query_submitted", "revision": rev,
            "source": "", "candidates": [], "ranked": [], "count": 0,
            "reason": pool.get("reason", "no_candidates")}
