from __future__ import annotations

import json

import pytest

from app.agent import router
from app.db import database


def _final(frames):
    events = [json.loads(f[6:].strip()) for f in frames if f.startswith("data: ")]
    return next(e["result"] for e in events if e.get("event") == "result")


@pytest.fixture(autouse=True)
def _isolate_db():
    database.init_db()


@pytest.fixture
def fake_news(monkeypatch):
    from app.agent import freshness, news_rank, news_research

    monkeypatch.setattr(freshness, "classify", lambda *a, **k: {"kind": "news"})
    monkeypatch.setattr(news_research, "recent_news", lambda topic, **k: {
        "ok": True,
        "items": [{"title": "房市新聞一", "url": "https://news.example/1",
                   "source": "測試新聞", "published_at": "2026-07-17"}],
    })
    monkeypatch.setattr(news_rank, "rank_headlines", lambda topic, items, **k: items)


def test_handle_chat_news_list_routes_before_provider(monkeypatch, fake_news):
    monkeypatch.setattr(router, "select_provider",
                        lambda: pytest.fail("news list should not select a provider"))

    res = router.handle_chat("今天房地產新聞列出1則", "news-pre-provider")

    assert res["meta"]["reason"] == "news_list"
    assert res["meta"]["tool_loop"] is False
    assert res["meta"]["pre_provider_route"] is True
    assert res["news"][0]["headline"] == "房市新聞一"


def test_handle_chat_stream_news_list_routes_before_provider(monkeypatch, fake_news):
    monkeypatch.setattr(router, "select_provider",
                        lambda: pytest.fail("stream news list should not select a provider"))

    res = _final(list(router.handle_chat_stream("今天房地產新聞列出1則", "stream-news-pre-provider")))

    assert res["meta"]["reason"] == "news_list"
    assert res["meta"]["tool_loop"] is False
    assert res["meta"]["pre_provider_route"] is True
    assert res["news"][0]["headline"] == "房市新聞一"


def test_followup_digest_reuses_previous_five_news_without_new_search(monkeypatch):
    from app.agent import freshness, news_rank, news_research
    from app.agent.skills import read_webpage
    from app.browser import web_read

    conversation_id = "news-digest-reuse-five"
    database.init_db()
    calls = {"recent_news": 0}

    def _recent_news(topic, **kwargs):
        calls["recent_news"] += 1
        return {
            "ok": True,
            "items": [
                {"title": f"房地產新聞{i}", "url": f"https://news.example/{i}",
                 "source": "新聞來源", "published_at": "2026-07-17"}
                for i in range(1, 6)
            ],
        }

    monkeypatch.setattr(freshness, "classify", lambda *a, **k: {"kind": "news"})
    monkeypatch.setattr(news_research, "recent_news", _recent_news)
    monkeypatch.setattr(news_rank, "rank_headlines", lambda topic, items, **k: items)
    monkeypatch.setattr(web_read, "read", lambda url, **k: {
        "ok": True, "title": url.rsplit("/", 1)[-1],
        "text": f"{url} 的內容摘要資料。", "final_url": url, "truncated": False,
    })
    monkeypatch.setattr(read_webpage, "_summarize",
                        lambda title, text: f"{title} 摘要。")
    monkeypatch.setattr(router, "select_provider",
                        lambda: pytest.fail("news digest should not select a provider"))

    first = router.handle_chat("今天房地產新聞列出5則", conversation_id)
    second = router.handle_chat("我只想知道標題、以及內容", conversation_id)

    assert first["meta"]["reason"] == "news_list"
    assert len(first["news"]) == 5
    assert second["meta"]["reason"] == "news_digest_from_last_list"
    assert second["meta"]["count"] == 5
    assert second["friendly_message"].count("\n內容摘要：") == 5
    assert "上一輪列出的 5 則新聞" in second["friendly_message"]
    assert calls["recent_news"] == 1
