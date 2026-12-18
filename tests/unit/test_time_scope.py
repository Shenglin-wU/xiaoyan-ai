"""Time-range honesty (通用鐵則): a named range returns ONLY in-range data; nothing in
range → honest 「沒有」 + offer to widen; never pad with older data faked as 「今天」.
"""

from __future__ import annotations

import pytest

from app.agent import news_research as nr
from app.agent import router
from app.agent import time_scope as ts


# ── window classification ────────────────────────────────────────────────────
@pytest.mark.parametrize("text,label,days,strict", [
    ("今天的房市新聞", "今天", 2, True),     # today+yesterday window (TZ/boundary safe)
    ("最新的台積電消息", "最新", 2, True),
    ("這週有什麼大事", "這週", 7, True),
    ("這個月的房市", "這個月", 31, True),
    ("近期的AI發展", "近期", 14, False),
])
def test_parse_named_ranges(text, label, days, strict):
    s = ts.parse(text)
    assert s["requested"] and s["label"] == label and s["days"] == days and s["strict"] is strict


def test_parse_no_range():
    s = ts.parse("房市新聞有哪些")
    assert s["requested"] is False and s["days"] is None


def test_default_today_is_strict_2day():
    d = ts.default_today()
    assert d["requested"] and d["days"] == 2 and d["strict"] and d["label"] == "今天"


def test_news_defaults_today_but_explicit_week_widens(monkeypatch):
    seen = {}

    def fake_recent(topic, **k):
        seen[topic] = (k.get("max_age_days"), k.get("strict"))
        return {"ok": True, "items": [{"title": f"{topic}新聞", "url": "https://n/1",
                                       "source": "A", "published_at": "2026-06-26"}]}

    monkeypatch.setattr("app.agent.news_research.recent_news", fake_recent)
    monkeypatch.setattr("app.agent.news_topic.normalize", lambda term, **k: term)
    router._resolve_news_list("c1", "科技新聞", {})            # no time → default today
    assert seen.get("科技") == (2, True)
    router._resolve_news_list("c2", "這週的科技新聞", {})       # explicit 這週 → widen
    assert seen.get("科技") == (7, True)


def test_directive_only_for_named_range():
    d = ts.directive(ts.parse("今天的股價"))
    assert "今天" in d and "假裝" in d and "騙人" in d
    assert ts.directive(ts.parse("房市新聞")) == ""


@pytest.mark.parametrize("text,expect", [
    ("好", True), ("要", True), ("找近期的", True), ("可以", True),
    ("不用", False), ("不要", False), ("算了", False), ("", False), ("查天氣", False),
])
def test_is_widen_yes(text, expect):
    assert ts.is_widen_yes(text) is expect


# ── parse_feed strict: nothing in range → EMPTY (no old padding) ─────────────
def test_parse_feed_strict_empty_when_all_old():
    xml = ("""<?xml version="1.0"?><rss><channel>
<item><title>很舊</title><link>http://a/1</link><pubDate>Mon, 06 Jan 2020 10:00:00 GMT</pubDate></item>
</channel></rss>""").encode("utf-8")
    assert nr.parse_feed(xml, limit=5, max_age_days=1, strict=True) == []      # strict → empty
    assert len(nr.parse_feed(xml, limit=5, max_age_days=1, strict=False)) == 1  # loose → fallback


# ── news_list: 今天 with nothing in range → honest, not padded ───────────────
def test_news_today_empty_is_honest_and_offers_widen(monkeypatch):
    def fake_recent(topic, **k):
        # strict 今天 query → no items; a loose query would have old ones
        return {"ok": False, "items": []} if k.get("strict") else {"ok": True, "items": [
            {"title": "一月舊聞", "url": "https://o/1", "source": "X", "published_at": "2026-01-05"}]}

    monkeypatch.setattr("app.agent.news_research.recent_news", fake_recent)
    router._PENDING_WIDEN.pop("hk", None)
    env = router._resolve_news_list("hk", "今天的房市新聞", {})
    assert env["meta"]["reason"] == "news_none_in_range"
    assert "今天沒有找到" in env["friendly_message"] and "近期" in env["friendly_message"]
    assert "news" not in env                                   # NOT padded with old items
    assert router._PENDING_WIDEN.get("hk", {}).get("label") == "今天"


def test_news_today_with_items_lists_them_with_label(monkeypatch):
    monkeypatch.setattr("app.agent.news_research.recent_news",
                        lambda topic, **k: {"ok": True, "items": [
                            {"title": "今日房市", "url": "https://n/1", "source": "A",
                             "published_at": "2026-06-26"}]})
    env = router._resolve_news_list("hk2", "今天的房市新聞", {})
    assert env["meta"]["reason"] == "news_list"
    assert "今天" in env["friendly_message"] and env["news"][0]["headline"] == "今日房市"


# ── widen follow-up: yes → near window; no → drop ────────────────────────────
def test_widen_yes_lists_near(monkeypatch):
    router._PENDING_WIDEN["w1"] = {"topic": "房市", "label": "今天"}
    monkeypatch.setattr("app.agent.news_research.recent_news",
                        lambda topic, **k: {"ok": True, "items": [
                            {"title": "近期房市", "url": "https://n/2", "source": "B",
                             "published_at": "2026-06-20"}]})
    env = router._resolve_widen_news("w1", "好，找近期的")
    assert env["meta"]["reason"] == "news_list" and "近期" in env["friendly_message"]
    assert "w1" not in router._PENDING_WIDEN                   # pending cleared


def test_widen_no_clears_and_returns_none():
    router._PENDING_WIDEN["w2"] = {"topic": "房市", "label": "今天"}
    assert router._resolve_widen_news("w2", "不用了") is None
    assert "w2" not in router._PENDING_WIDEN                   # cleared, falls through


def test_widen_yes_but_still_empty_is_honest(monkeypatch):
    router._PENDING_WIDEN["w3"] = {"topic": "冷門主題", "label": "今天"}
    monkeypatch.setattr("app.agent.news_research.recent_news",
                        lambda topic, **k: {"ok": False, "items": []})
    env = router._resolve_widen_news("w3", "好")
    assert env["meta"]["reason"] == "news_none_in_range" and "也沒有找到" in env["friendly_message"]
