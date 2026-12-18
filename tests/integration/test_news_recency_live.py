"""Live news recency — GENERIC across domains (小言 is a universal assistant; 房市 was just a
test topic). 「今天的{任何領域}新聞」 must return a REASONABLE number of genuinely recent items
(not starved to 0/1 by an over-strict filter or a relevance-ranked query), while clearly-old
items stay blocked. Skips when Google News RSS is unreachable (offline CI).

Root cause this locks: the query 「{topic} 最新 新聞」 ranked by relevance (weeks-old);
「{topic} 新聞」 + a 2-day window returns today's news — for ANY topic, not just real estate.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from app.agent import news_research as nr
from app.agent import time_scope as ts


def _reachable() -> bool:
    try:
        return nr.recent_news("房市", limit=2).get("ok") is True
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _reachable(), reason="Google News RSS unreachable (offline)")


# CROSS-DOMAIN: a universal assistant, not real-estate-specific.
@pytest.mark.parametrize("topic", ["國際", "科技", "財經", "體育", "房市"])
def test_today_news_not_starved_and_recent_across_domains(topic):
    scope = ts.parse(f"今天的{topic}新聞")          # → days=2, strict
    res = nr.recent_news(topic, limit=8, max_age_days=scope["days"], strict=scope["strict"])
    items = res.get("items") or []
    # a daily-high-volume topic must not be starved to 0/1 by over-filtering
    assert len(items) >= 2, f"{topic}: only {len(items)} — too strict / bad query"
    # and every returned item is genuinely recent (within a few days), never months old
    cutoff = (datetime.now(timezone.utc) - timedelta(days=4)).date()
    for it in items:
        try:
            d = date.fromisoformat(it["published_at"])
        except Exception:  # noqa: BLE001
            continue
        assert d >= cutoff, f"{topic}: stale item {it['published_at']} surfaced as 今天"


def test_clean_query_beats_relevance_keywords_for_recency():
    # the fix: the query must not carry 「最新 新聞」 (relevance-ranked, old). Newest item of a
    # clean topic query should be within the last few days.
    res = nr.recent_news("房地產", limit=8)
    items = res.get("items") or []
    assert items, "expected房地產 news"
    newest = max(date.fromisoformat(i["published_at"]) for i in items
                 if _isdate(i.get("published_at")))
    assert newest >= (datetime.now(timezone.utc) - timedelta(days=4)).date()


def _isdate(s) -> bool:
    try:
        date.fromisoformat(s or "")
        return True
    except Exception:  # noqa: BLE001
        return False
