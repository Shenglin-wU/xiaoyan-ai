"""News topic normalization (理解詞義,不靠死表): the user's word → the best search keyword,
generic across domains, with a graceful literal fallback when no AI is available.
"""

from __future__ import annotations

import pytest

from app.agent import news_topic
from app.agent import router


@pytest.fixture(autouse=True)
def _clear_cache():
    news_topic._CACHE.clear()
    yield
    news_topic._CACHE.clear()


# ── normalize: LLM understands the term (房地→房地產, 科技→科技, 幣圈→加密貨幣) ──
@pytest.mark.parametrize("term,model_out,expect", [
    ("房地", "房地產", "房地產"),
    ("高科技", "科技", "科技"),
    ("幣圈", "加密貨幣", "加密貨幣"),
    ("科技", "科技", "科技"),                 # already standard → unchanged
    ("台積電", "台積電", "台積電"),            # proper noun preserved
])
def test_normalize_uses_llm(term, model_out, expect):
    assert news_topic.normalize(term, llm_call=lambda t: model_out) == expect


def test_normalize_literal_fallback_without_llm():
    # no AI key → llm_call returns None → keep the user's word (never breaks, just no upgrade)
    assert news_topic.normalize("房地", llm_call=lambda t: None) == "房地"


def test_normalize_rejects_junk_and_keeps_first_keyword():
    # model rambles → take the first clean keyword, drop explanation/punctuation/quotes
    assert news_topic.normalize("房地", llm_call=lambda t: "「房地產」，這是不動產主題") == "房地產"
    # absurdly long output → not a keyword → literal fallback
    assert news_topic.normalize("X", llm_call=lambda t: "這是一段很長的解釋不是關鍵詞所以要被丟掉") == "X"


def test_normalize_caches_second_call(monkeypatch):
    calls = {"n": 0}

    def once(t):
        calls["n"] += 1
        return "房地產"

    assert news_topic.normalize("房地", llm_call=once) == "房地產"
    assert news_topic.normalize("房地", llm_call=once) == "房地產"   # cached
    assert calls["n"] == 1


# ── _resolve_news_list uses the normalized term as the search query ──────────
def test_news_list_searches_normalized_topic(monkeypatch):
    seen = {}

    def fake_recent(topic, **k):
        seen["topic"] = topic
        return {"ok": True, "items": [{"title": "房地產新聞", "url": "https://n/1",
                                       "source": "A", "published_at": "2026-06-26"}]}

    monkeypatch.setattr("app.agent.news_research.recent_news", fake_recent)
    monkeypatch.setattr("app.agent.news_topic.normalize",
                        lambda term, **k: "房地產" if "房地" in term else term)
    env = router._resolve_news_list("c1", "今天的房地新聞", {})
    assert seen["topic"] == "房地產"                     # searched 房地產, not 房地
    assert "房地產" in env["friendly_message"]
