"""Searching a NEWS feed for the word 「新聞」 only narrows it.

「今天的房地產新聞」 answered 「今天沒有找到」 three times in a row while five of
today's stories were sitting in the feed. The query was built as topic + 「新聞」,
and in a Google News feed that word adds no relevance — every item is news — it
only adds a keyword each article must also match.

Measured at 2026-08-22 17:20 local, same minute, 100 items per feed:
    房地產 → 5 items from today   |  房地產 新聞 → 0
    房市   → 15                   |  房市 新聞   → 6
An earlier fix cut 「最新 新聞」 down to 「新聞」; the remaining half cost the same
thing and was never measured.
"""

from __future__ import annotations

import inspect

from app.agent import news_research


def test_the_topic_is_not_padded_with_the_word_news():
    source = inspect.getsource(news_research.recent_news)
    assert '[topic, "新聞"]' not in source
    assert 'query = (topic or "").strip()' in source


def test_an_empty_topic_still_asks_for_top_headlines():
    """A general request has no topic to search, and the feed picker handles that."""
    assert news_research._feed_url("", "") == "https://news.google.com/rss" + news_research._GN_TAIL


def test_a_specific_topic_searches_for_exactly_that_topic():
    url = news_research._feed_url("房地產", "房地產")
    assert "search?q=" in url
    assert "hl=zh-TW" in url and "gl=TW" in url
    # The '新聞' keyword must not reappear in the query portion.
    query_part = url.split("search?q=", 1)[1].split("&", 1)[0]
    assert "%E6%96%B0%E8%81%9E" not in query_part, "the word 新聞 is back in the query"
