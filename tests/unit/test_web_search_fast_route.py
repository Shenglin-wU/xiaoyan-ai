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
    router._LAST_CANDIDATES.clear()


@pytest.fixture
def fake_search(monkeypatch):
    from app.research import web_search

    def _search(query, *, max_results=5, region=None, **kwargs):
        return {
            "ok": True,
            "query": query,
            "count": 2,
            "results": [
                {"title": "台灣 AI 工具清單", "url": "https://example.com/ai-tools",
                 "snippet": "整理台灣常用的 AI 工具與用途。"},
                {"title": "AI 自動化工具比較", "url": "https://example.com/compare",
                 "snippet": "比較文件、影音與客服自動化工具。"},
            ][:max_results],
        }

    monkeypatch.setattr(web_search, "search", _search)


def test_handle_chat_web_search_results_before_provider(monkeypatch, fake_search):
    monkeypatch.setattr(router, "select_provider",
                        lambda: pytest.fail("web search result list should not select a provider"))

    res = router.handle_chat("幫我查詢台灣 AI 工具，列出 5 個結果", "web-pre-provider")

    assert res["meta"]["reason"] == "web_search_results"
    assert res["meta"]["tool_loop"] is False
    assert res["meta"]["pre_provider_route"] is True
    assert "台灣 AI 工具清單" in res["friendly_message"]
    assert res["context_update"]["last_candidates"][0]["url"] == "https://example.com/ai-tools"
    assert router._LAST_CANDIDATES["web-pre-provider"][1]["name"] == "AI 自動化工具比較"


def test_handle_chat_stream_web_search_results_before_provider(monkeypatch, fake_search):
    monkeypatch.setattr(router, "select_provider",
                        lambda: pytest.fail("stream web search result list should not select a provider"))

    res = _final(list(router.handle_chat_stream("請幫我找台灣 AI 工具資料，整理 5 個結果",
                                               "stream-web-pre-provider")))

    assert res["meta"]["reason"] == "web_search_results"
    assert res["meta"]["tool_loop"] is False
    assert res["sources"][0]["url"] == "https://example.com/ai-tools"


def test_fast_web_search_does_not_steal_specialized_tasks(monkeypatch, fake_search):
    assert router._resolve_fast_web_search_route("c", "查詢桃園楊梅實價登錄，列出 5 筆") is None
    assert router._resolve_fast_web_search_route("c", "幫我打開 Google 搜尋台灣 AI 工具") is None
    assert router._resolve_fast_web_search_route("c", "幫我找 YouTube 熱血音樂播放") is None


@pytest.mark.parametrize("message", [
    "我是仲介業務，想在網路上免費推廣物件，FB 有做了，還有哪些人流多、觸及率高的平台？",
    "除了這些還有哪些社群廣告可以做？",
    "推薦幾個適合房仲曝光物件的免費管道",
    "社群平台有哪些方式可以增加觸及？",
])
def test_fast_web_search_does_not_turn_advice_into_raw_result_pages(
        monkeypatch, fake_search, message):
    assert router._resolve_fast_web_search_route("c", message) is None


def test_fast_web_search_still_handles_explicit_page_result_request(fake_search):
    routed = router._resolve_fast_web_search_route(
        "c", "幫我搜尋台灣 AI 工具，列出 5 個網站連結")

    assert routed is not None
    env, route_understanding = routed
    assert env["meta"]["reason"] == "web_search_results"
    assert route_understanding["intent"] == "web_search_results"
