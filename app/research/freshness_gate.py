"""Freshness Gate (任務-FB §七) — "最新新聞" must be VERIFIED live, not recalled.

The model's training data is stale by construction, so a "latest news" task may
not be answered from background knowledge. This gate decides, from the collected
citations, whether the freshness requirement is met:

  - at least one usable source with a URL,
  - cross-validated by ≥2 reliable sources (§七.3) for a factual news claim,
  - preferably an official source,
  - and (when the topic is time-sensitive) a recent published_at.

It returns a decision the loop injects as a hint and the completion gate can
check, so 小言 either cites real fresh sources or honestly says it could not
verify — never dresses up old knowledge as today's news. Pure + offline.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from app.research import source_citation as sc

# Words that mark a request as time-sensitive ("最新/今天/近期…").
_LATEST_CUES = ("最新", "近期", "今天", "今日", "本週", "這週", "這個月", "目前",
                "現在", "即時", "最近", "新聞", "latest", "today", "現況")

# How old (days) a "latest news" source may be before we flag it as possibly stale.
DEFAULT_MAX_AGE_DAYS = 45


def is_latest_request(text: str) -> bool:
    t = text or ""
    return any(c in t for c in _LATEST_CUES)


def _age_days(published_at: str, today: date) -> Optional[int]:
    if not published_at:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            d = datetime.strptime(published_at[:10], fmt).date()
            return (today - d).days
        except Exception:  # noqa: BLE001
            continue
    return None


def assess(citations: list, *, is_latest: bool = True, today: Optional[date] = None,
           max_age_days: int = DEFAULT_MAX_AGE_DAYS) -> dict[str, Any]:
    """Return {fresh, verified, needs_live_lookup, reasons, usable_count,
    official_count, stale}.

    fresh=True means the freshness requirement is satisfied. needs_live_lookup=True
    tells the loop to actually go and read sources before writing the claim."""
    today = today or date.today()
    usable = sc.usable_sources(citations)
    official = [c for c in usable if c.is_official]
    reasons: list[str] = []

    if not is_latest:
        # Not a time-sensitive request: a single usable source is enough.
        ok = len(usable) >= 1
        if not ok:
            reasons.append("no_source")
        return {"fresh": ok, "verified": ok, "needs_live_lookup": not ok,
                "reasons": reasons, "usable_count": len(usable),
                "official_count": len(official), "stale": []}

    if not usable:
        return {"fresh": False, "verified": False, "needs_live_lookup": True,
                "reasons": ["no_live_source_for_latest_claim"], "usable_count": 0,
                "official_count": 0, "stale": []}

    if len(usable) < 2 and not official:
        reasons.append("needs_cross_validation_two_sources")

    stale = []
    dated = 0
    for c in usable:
        age = _age_days(c.published_at, today)
        if age is None:
            continue
        dated += 1
        if age > max_age_days:
            stale.append({"url": c.url, "age_days": age})
    if dated == 0:
        reasons.append("no_published_date_to_confirm_freshness")
    if stale:
        reasons.append("some_sources_older_than_window")

    # Fresh when we have cross-validation (≥2 usable OR ≥1 official) and at least
    # one dated, in-window source.
    cross_ok = len(usable) >= 2 or len(official) >= 1
    recent_ok = dated > 0 and len(stale) < dated
    fresh = cross_ok and recent_ok
    return {"fresh": bool(fresh), "verified": bool(fresh),
            "needs_live_lookup": not fresh, "reasons": reasons,
            "usable_count": len(usable), "official_count": len(official),
            "stale": stale}
