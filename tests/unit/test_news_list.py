"""News listing: a 『列新聞』 query → a structured per-article clickable list from Google
News RSS (each headline links to THAT article) — generic across topics, never faked.
"""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from app import paths
from app.agent import response_formatter as rf
from app.agent import router

_NODE = shutil.which("node")
_UTIL = paths.PROJECT_ROOT / "app" / "static" / "render_util.js"

_ITEMS = [
    {"title": "信貸利率高，但房市仍有潛力", "url": "https://news.google.com/rss/articles/AAA",
     "source": "經濟日報", "published_at": "2026-06-25"},
    {"title": "都更新制上路", "url": "https://news.google.com/rss/articles/BBB",
     "source": "自由時報", "published_at": "2026-06-24"},
]


# ── formatter: news → news_list block ─────────────────────────────────────────
def test_format_reply_emits_news_list_block():
    news = [{"headline": i["title"], "url": i["url"], "source": i["source"],
             "date": i["published_at"]} for i in _ITEMS]
    fmt = rf.format_reply("幫你找到 2 則新聞：", news=news)
    nl = [b for b in fmt["content_blocks"] if b["type"] == "news_list"]
    assert len(nl) == 1
    assert nl[0]["items"][0] == {"headline": "信貸利率高，但房市仍有潛力",
                                 "url": "https://news.google.com/rss/articles/AAA",
                                 "source": "經濟日報", "date": "2026-06-25"}
    # headline appears in display_text; raw google url does not clutter the prose
    assert "信貸利率高" in fmt["display_text"]
    assert "https://" not in fmt["display_text"]


def test_normalize_news_drops_items_without_headline_or_http_url_and_dedups():
    items = rf._normalize_news([
        {"headline": "A", "url": "https://n/a"},
        {"headline": "", "url": "https://n/b"},          # no headline → drop
        {"headline": "C", "url": "javascript:x"},        # non-http → drop
        {"title": "D", "url": "https://n/d", "published_at": "2026-01-01"},  # title alias + date
        {"headline": "A2", "url": "https://n/a"},         # dup url → drop
    ])
    assert [i["headline"] for i in items] == ["A", "D"]
    assert items[1]["date"] == "2026-01-01"


# ── router resolver: builds the list from news_research, honest on empty ─────
def test_resolve_news_list_builds_clickable_items(monkeypatch):
    monkeypatch.setattr("app.agent.news_research.recent_news",
                        lambda topic, **k: {"ok": True, "items": _ITEMS, "query": f"台灣 {topic} 最新 新聞"})
    env = router._resolve_news_list("c1", "今天的房市新聞有哪些", {})
    assert env is not None and env["meta"]["reason"] == "news_list"
    assert env["news"][0]["url"].startswith("https://news.google.com/")
    assert env["news"][0]["headline"] and env["news"][0]["source"] == "經濟日報"
    assert env["meta"]["tool_loop"] is False


def test_resolve_news_list_none_for_non_news():
    assert router._resolve_news_list("c1", "幫我想一句房市標語", {}) is None
    assert router._resolve_news_list("c1", "解釋什麼是通膨", {}) is None


def test_resolve_news_list_defaults_to_today_even_without_time_word(monkeypatch):
    # 預設今天: a news query with NO time word still defaults to today (strict). When today
    # is empty → honest 「今天沒有…要找近期嗎?」, never None/padded.
    seen = {}

    def fake_recent(topic, **k):
        seen.update(k)
        return {"ok": False, "items": []}

    monkeypatch.setattr("app.agent.news_research.recent_news", fake_recent)
    env = router._resolve_news_list("c1", "科技新聞有哪些", {})
    assert seen["max_age_days"] == 2 and seen["strict"] is True       # defaulted to today
    assert env["meta"]["reason"] == "news_none_in_range" and "今天" in env["friendly_message"]


def test_parse_feed_sorts_newest_first():
    xml = ("""<?xml version="1.0"?><rss><channel>
<item><title>舊聞</title><link>http://a/1</link><pubDate>Thu, 14 May 2026 10:00:00 GMT</pubDate><source url="x">A</source></item>
<item><title>最新</title><link>http://a/2</link><pubDate>Wed, 24 Jun 2026 10:00:00 GMT</pubDate><source url="y">B</source></item>
<item><title>中間</title><link>http://a/3</link><pubDate>Wed, 10 Jun 2026 10:00:00 GMT</pubDate><source url="z">C</source></item>
</channel></rss>""").encode("utf-8")
    from app.agent import news_research as nr
    items = nr.parse_feed(xml, limit=5)
    assert [i["title"] for i in items] == ["最新", "中間", "舊聞"]          # newest first
    # published_at is the LOCAL date — compute it the same way so the test is tz-robust
    from datetime import datetime, timezone
    exp = datetime(2026, 6, 24, 10, 0, 0, tzinfo=timezone.utc).astimezone().date().isoformat()
    assert items[0]["published_at"] == exp


def test_parse_feed_all_old_falls_back_not_empty():
    from app.agent import news_research as nr
    xml = ("""<?xml version="1.0"?><rss><channel>
<item><title>很舊</title><link>http://a/1</link><pubDate>Mon, 06 Jan 2020 10:00:00 GMT</pubDate></item>
</channel></rss>""").encode("utf-8")
    items = nr.parse_feed(xml, limit=5, max_age_days=1)
    assert len(items) == 1                                                # never empty on all-old


def test_topic_extraction_generic_domains():
    assert router._extract_news_topic("今天的房市新聞有哪些") == "房市"
    assert router._extract_news_topic("幫我列出一些國際新聞") == "國際"
    assert "台積電" in router._extract_news_topic("台積電的最新新聞")


# ── count is a PARAMETER, not a search term (the 「找10則」 bug) ───────────────
@pytest.mark.parametrize("msg,count", [
    ("今天的經濟新聞，幫我找10則", 10),
    ("列5則國際新聞", 5),
    ("科技新聞二十條", 20),
    ("十則體育新聞", 10),
    ("給我100則財經新聞", 30),          # capped at _NEWS_COUNT_MAX
    ("房市新聞", None),                  # unspecified
    ("財經新聞我要10折", 10),            # 「折」= STT mishears 「則」, but only with a count verb
    ("列5折國際新聞", 5),
    ("打10折新聞", None),                # 折扣 (discount), NOT a count — must not parse as 10
    ("10折優惠新聞", None),
    ("百貨打10折的新聞", None),
])
def test_parse_news_count(msg, count):
    assert router._parse_news_count(msg) == count


def test_resolve_news_list_today_passes_today_only(monkeypatch):
    """『今天的新聞』 must drive recent_news with today_only=True (local calendar day)."""
    from app.agent import freshness, news_research

    seen = {}

    def fake_recent(topic, **k):
        seen.update(k)
        return {"ok": True, "items": [{"title": "T", "url": "https://n/1", "source": "S",
                                       "published_at": "2026-06-28"}]}

    monkeypatch.setattr(news_research, "recent_news", fake_recent)
    monkeypatch.setattr(freshness, "classify", lambda *a, **k: {"kind": "news"})
    router._resolve_news_list("c-today", "今天的財經新聞", {})
    assert seen.get("today_only") is True


def test_today_only_keeps_local_calendar_day_not_yesterday():
    """『今天的新聞』 must be the local calendar day (since local midnight) — yesterday's
    items (which the old days=2 window let through) are excluded."""
    from datetime import datetime, timedelta, timezone

    from app.agent import news_research as nr

    now = datetime.now().astimezone()
    yest = now - timedelta(days=1)

    def _rss(items):
        rows = "".join(
            f"<item><title>{t}</title><link>http://n/{i}</link>"
            f"<pubDate>{d.astimezone(timezone.utc).strftime('%a, %d %b %Y %H:%M:%S GMT')}</pubDate>"
            f"</item>" for i, (t, d) in enumerate(items))
        return ("<rss><channel>" + rows + "</channel></rss>").encode()

    raw = _rss([("今天", now), ("昨天", yest)])
    titles = [i["title"] for i in nr.parse_feed(raw, limit=5, today_only=True, strict=True)]
    assert titles == ["今天"]                       # yesterday dropped
    # the old rolling window would have kept both — that was the bug
    both = [i["title"] for i in nr.parse_feed(raw, limit=5, max_age_days=2, strict=True)]
    assert "昨天" in both


def test_count_phrase_stripped_from_topic_so_query_not_polluted():
    # 「找10則」 must NOT end up in the topic/search query (the actual bug).
    assert router._extract_news_topic("今天的經濟新聞，幫我找10則") == "經濟"
    assert router._extract_news_topic("列5則國際新聞") == "國際"
    assert router._extract_news_topic("科技新聞二十條") == "科技"
    # the count phrase + its leading 我/幫我 politeness word must not pollute the topic
    assert router._extract_news_topic("財經新聞我要10折").strip() == "財經"
    assert router._extract_news_topic("國際新聞我要5則").strip() == "國際"


def test_command_verb_stripped_but_safe_topics_preserved():
    """「幫我找…」 command verbs are stripped, but ONLY as multi-char phrases — bare
    「找」/「搜」 must NOT be stripped or they mangle legit topics (搜救→救, 搜尋引擎→引擎)."""
    assert router._extract_news_topic("幫我找財經新聞").strip() == "財經"
    assert router._extract_news_topic("找一下台積電新聞").strip() == "台積電"
    # legit topics that contain 搜/找 stay intact
    assert router._extract_news_topic("搜救新聞").strip() == "搜救"
    assert router._extract_news_topic("搜尋引擎新聞").strip() == "搜尋引擎"


def test_pending_widen_not_swallowed_by_new_counted_request(monkeypatch):
    """A pending 「要不要找近期的?」 must NOT swallow a brand-new 「幫我找財經新聞10則」 as a
    widen-yes (it contains 找/幫我找). An explicit count → fresh search, not a widen."""
    from app.agent import router_news, router_state

    cid = "widen-new"
    router_state.PENDING_WIDEN[cid] = {"topic": "財經使者", "label": "今天"}
    # new request with an explicit count → widen resolver declines, pending dropped
    assert router_news._resolve_widen_news(cid, "幫我找財經新聞10則") is None
    assert cid not in router_state.PENDING_WIDEN


def test_news_list_returns_requested_count(monkeypatch):
    seen = {}

    def fake_recent(topic, **k):
        seen["topic"], seen["limit"] = topic, k.get("limit")
        return {"ok": True, "items": [{"title": f"新聞{i}", "url": f"https://n/{i}",
                                       "source": "A", "published_at": "2026-06-26"}
                                      for i in range(k.get("limit", 8))]}

    monkeypatch.setattr("app.agent.news_research.recent_news", fake_recent)
    monkeypatch.setattr("app.agent.news_rank.rank_headlines", lambda topic, items, **k: items)
    env = router._resolve_news_list("c1", "經濟新聞 找10則", {})
    assert "10則" not in seen["topic"] and "找" not in seen["topic"]   # query NOT polluted
    assert seen["limit"] >= 10 and len(env["news"]) == 10              # fetch buffer ≥ N; trim to N

    env2 = router._resolve_news_list("c2", "經濟新聞", {})              # no count → default 8
    assert len(env2["news"]) == router._NEWS_COUNT_DEFAULT


def test_news_fewer_than_requested_is_honest_not_not_found(monkeypatch):
    # asked 10 but only 6 exist → give 6 + say so honestly, never 「找不到」.
    monkeypatch.setattr("app.agent.news_research.recent_news",
                        lambda topic, **k: {"ok": True, "items": [
                            {"title": f"新聞{i}", "url": f"https://n/{i}", "source": "A",
                             "published_at": "2026-06-26"} for i in range(6)]})
    env = router._resolve_news_list("c3", "經濟新聞 找10則", {})
    assert env["meta"]["reason"] == "news_list" and len(env["news"]) == 6
    assert "6 則" in env["friendly_message"] and "10" in env["friendly_message"]
    assert "找不到" not in env["friendly_message"]


def test_news_digest_followup_uses_previous_five_candidates_not_new_search(monkeypatch):
    from app.agent import router_state

    cid = "news-digest-five"
    router_state.LAST_CANDIDATES[cid] = [
        {"index": i, "name": f"房地產新聞{i}", "url": f"https://news.google.com/rss/articles/{i}",
         "source": "測試媒體", "date": "2026-07-16"}
        for i in range(1, 6)
    ]
    monkeypatch.setattr("app.agent.news_research.resolve_article_url",
                        lambda title, source="": f"https://publisher.example/{title}")
    monkeypatch.setattr("app.browser.web_read.read",
                        lambda url: {"ok": True, "title": "T",
                                     "text": f"{url} 的內文，這是房地產市場新聞內容。"})
    monkeypatch.setattr("app.agent.skills.read_webpage._summarize",
                        lambda title, text: text[:32])
    monkeypatch.setattr(
        "app.agent.news_research.recent_news",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not re-search")),
    )

    env = router._resolve_news_digest_from_last_list(cid, "我只想知道標題、以及內容")

    assert env is not None
    assert env["meta"]["reason"] == "news_digest_from_last_list"
    assert env["meta"]["count"] == 5
    assert env["metrics"]["tool_calls"] == 5
    assert "上一輪列出的 5 則" in env["friendly_message"]
    assert "房地產新聞5" in env["friendly_message"]
    assert "找到 2 則" not in env["friendly_message"]


def test_news_initial_title_and_content_request_digest_without_followup(monkeypatch):
    def fake_recent(topic, **k):
        return {"ok": True, "items": [
            {"title": f"房地產新聞{i}", "url": f"https://news.google.com/rss/articles/{i}",
             "source": "測試媒體", "published_at": "2026-07-16"}
            for i in range(1, 6)
        ]}

    monkeypatch.setattr("app.agent.news_research.recent_news", fake_recent)
    monkeypatch.setattr("app.agent.news_rank.rank_headlines", lambda topic, items, **k: items)
    monkeypatch.setattr("app.agent.news_research.resolve_article_url",
                        lambda title, source="": f"https://publisher.example/{title}")
    monkeypatch.setattr("app.browser.web_read.read",
                        lambda url: {"ok": True, "title": "T",
                                     "text": f"{url} 的房地產新聞內容。"})
    monkeypatch.setattr("app.agent.skills.read_webpage._summarize",
                        lambda title, text: text[:36])

    env = router._resolve_news_list("initial-digest", "我想知道今天房地產新聞5則標題和內容", {})

    assert env is not None
    assert env["meta"]["reason"] == "news_digest_from_last_list"
    assert env["meta"]["tool_loop"] is False
    assert env["meta"]["count"] == 5
    assert env["metrics"]["tool_calls"] == 5
    assert "整理標題與內容摘要" in env["friendly_message"]
    assert "1. 房地產新聞1" in env["friendly_message"]
    assert "5. 房地產新聞5" in env["friendly_message"]


def test_news_digest_followup_is_not_triggered_without_previous_list():
    assert router._resolve_news_digest_from_last_list("empty-news", "我只想知道標題、以及內容") is None


# ── frontend: newsItemsHtml renders clickable headline + meta (node) ─────────
@pytest.mark.skipif(_NODE is None, reason="node not available")
def test_news_items_render_clickable_headline_not_object_object():
    items = [{"headline": "信貸利率高，但房市仍有潛力",
              "url": "https://news.google.com/rss/articles/AAA",
              "source": "經濟日報", "date": "2026-06-25"}]
    js = (f"const R=require({json.dumps(str(_UTIL))});"
          f"console.log(R.newsItemsHtml({json.dumps(items, ensure_ascii=False)}));")
    out = subprocess.check_output([_NODE, "-e", js], text=True, encoding="utf-8")
    assert '<a href="https://news.google.com/rss/articles/AAA"' in out
    assert "信貸利率高，但房市仍有潛力</a>" in out
    assert "經濟日報 · 2026-06-25" in out
    assert "[object Object]" not in out
    assert 'target="_blank"' in out
