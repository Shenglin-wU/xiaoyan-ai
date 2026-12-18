"""Candidate Ranker — score objective candidates against a normalized goal.

Site-agnostic. The local app provides structured, ranked candidate data; the LLM
stays the final decision maker. Inputs are plain dicts (testable offline).
"""

from __future__ import annotations

from typing import Any, Optional

from app.agent import goal_normalizer
from app.agent.text_match import relevance

# href hints (generic patterns, not a single site).
_MEDIA_HREF = ("watch", "video", "/v/", "v=", "play", "episode", "track", "listen", "mv")
_NONCONTENT_HREF = ("login", "signin", "sign_in", "account", "/user", "/channel", "about",
                    "policy", "terms", "help", "settings", "cart", "checkout", "ads")


def _score_one(goal: dict, c: dict) -> dict[str, Any]:
    policy = goal.get("selection_policy", {})
    query = goal.get("search_query", "")
    name = c.get("name", "") or ""
    text = c.get("text", "") or ""
    href = (c.get("href", "") or "").lower()
    role = c.get("role", "")
    reasons = []

    rel = max(relevance(query, name), relevance(query, text))
    score = 0.5 * rel
    if rel >= 0.5:
        reasons.append("標題高度相關")
    elif rel > 0:
        reasons.append("標題部分相關")

    # ad / sponsored
    if c.get("is_ad_like") or c.get("is_sponsored_like"):
        if policy.get("exclude_ads") or policy.get("exclude_sponsored"):
            return {"ref": c.get("ref"), "candidate_id": c.get("candidate_id"),
                    "score": 0.0, "reason": "疑似廣告/贊助，已排除", "excluded": True}
        score -= 0.4
        reasons.append("疑似廣告")

    if c.get("visible"):
        score += 0.1
    if c.get("in_viewport"):
        score += 0.05
        reasons.append("在可視範圍")
    if c.get("enabled") is False:
        score -= 0.2
        reasons.append("不可點")

    if policy.get("prefer_video") and role == "link":
        score += 0.05
    if policy.get("prefer_watch_page") and any(h in href for h in _MEDIA_HREF):
        score += 0.2
        reasons.append("會前往播放/內容頁")
    if any(h in href for h in _NONCONTENT_HREF):
        score -= 0.2
        reasons.append("看起來是導覽/帳號連結")

    score = max(0.0, min(1.0, score))
    return {"ref": c.get("ref"), "candidate_id": c.get("candidate_id"),
            "name": name, "href": c.get("href", ""), "score": round(score, 3),
            "reason": "、".join(reasons) or "一般候選", "excluded": False}


def rank(goal: dict, candidates: list[dict], page_state: Optional[dict] = None) -> dict[str, Any]:
    scored = []
    seen_href: dict[str, int] = {}
    for c in candidates:
        s = _score_one(goal, c)
        href = (c.get("href") or "").strip()
        if href:
            if href in seen_href:
                s["score"] = round(max(0.0, s["score"] - 0.1), 3)  # duplicate penalty
                s["reason"] += "、重複連結"
            seen_href[href] = seen_href.get(href, 0) + 1
        scored.append(s)

    ranked = [s for s in scored if not s.get("excluded")]
    ranked.sort(key=lambda s: s["score"], reverse=True)
    confidence = ranked[0]["score"] if ranked else 0.0
    decision = goal_normalizer.should_clarify(goal, ranked, risk=_risk_of(goal))
    return {
        "ranked_candidates": ranked,
        "excluded_count": sum(1 for s in scored if s.get("excluded")),
        "confidence": confidence,
        "needs_clarification": decision["clarify"],
        "clarify_reason": decision["reason"],
    }


def _risk_of(goal: dict) -> str:
    if goal.get("goal_type") in ("delete_files",) or goal.get("clarification_required"):
        return "high"
    return "low"
