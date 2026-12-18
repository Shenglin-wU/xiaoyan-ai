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
                {"title": "台灣 AI 工具整理", "url": "https://example.com/ai-tools",
                 "snippet": "常用 AI 工具清單。"},
                {"title": "AI 工具比較", "url": "https://example.com/compare",
                 "snippet": "不同 AI 工具的差異。"},
            ][:max_results],
        }

    monkeypatch.setattr(web_search, "search", _search)


def test_open_second_search_result_uses_direct_candidate_route(monkeypatch, fake_search):
    from app.tools import registry, results

    calls = []

    def fake_dispatch(name, payload):
        calls.append((name, payload))
        return results.ok("opened", {"url": payload["url"], "title": "opened"}, verified=True)

    monkeypatch.setattr(registry, "dispatch", fake_dispatch)
    monkeypatch.setattr(router, "select_provider",
                        lambda: pytest.fail("opening a listed result should not select a provider"))

    first = router.handle_chat("查詢台灣 AI 工具，列出 2 個結果", "open-web-result")
    second = router.handle_chat("打開第二個", "open-web-result")

    assert first["meta"]["reason"] == "web_search_results"
    assert second["meta"]["reason"] == "list_reference_open"
    assert second["meta"]["tool_loop"] is False
    assert calls == [("browser_navigate", {"url": "https://example.com/compare"})]
    assert second["context_update"]["active_browser_url"] == "https://example.com/compare"


def test_stream_open_listed_result_uses_direct_candidate_route(monkeypatch, fake_search):
    from app.tools import registry, results

    calls = []

    def fake_dispatch(name, payload):
        calls.append((name, payload))
        return results.ok("opened", {"url": payload["url"], "title": "opened"}, verified=True)

    monkeypatch.setattr(registry, "dispatch", fake_dispatch)
    monkeypatch.setattr(router, "select_provider",
                        lambda: pytest.fail("stream opening a listed result should not select a provider"))

    router.handle_chat("查詢台灣 AI 工具，列出 2 個結果", "stream-open-web-result")
    opened = _final(list(router.handle_chat_stream("點開第二個", "stream-open-web-result")))

    assert opened["meta"]["reason"] == "list_reference_open"
    assert opened["meta"]["tool_loop"] is False
    assert calls == [("browser_navigate", {"url": "https://example.com/compare"})]


@pytest.mark.parametrize("followup", [
    "開第2個",
    "前往第二筆",
    "第二個打開",
    "選第二個結果",
    "幫我開第一篇",
    "開第二則新聞",
    "點第一個連結",
    "打開最新那則",
    "打開上面那篇",
])
def test_open_listed_result_accepts_common_short_followups(monkeypatch, fake_search, followup):
    from app.tools import registry, results

    calls = []

    def fake_dispatch(name, payload):
        calls.append((name, payload))
        return results.ok("opened", {"url": payload["url"], "title": "opened"}, verified=True)

    monkeypatch.setattr(registry, "dispatch", fake_dispatch)
    monkeypatch.setattr(router, "select_provider",
                        lambda: pytest.fail("common result follow-up should not select a provider"))

    router.handle_chat("查詢台灣 AI 工具，列出 2 個結果", f"open-web-result-{followup}")
    second = router.handle_chat(followup, f"open-web-result-{followup}")

    assert second["meta"]["reason"] == "list_reference_open"
    assert second["meta"]["tool_loop"] is False
    expected_url = "https://example.com/ai-tools" if any(
        cue in followup for cue in ("第一", "最新", "上面")
    ) else "https://example.com/compare"
    assert calls == [("browser_navigate", {"url": expected_url})]


# 「幫我打開打房的新聞」 meant a list ABOUT 打房; here the list is AI tools, so the
# sentence names one of them (a topic not in the list is a new request - see below).
@pytest.mark.parametrize("followup", ["幫我打開AI工具的文章", "打開上面你給我兩則打房的新聞",
                                      "你直接幫我打開"])
def test_the_whole_list_opens_when_the_sentence_points_at_all_of_it(monkeypatch, fake_search,
                                                                    followup):
    """「我要他打開他給我的連結 他不會」: these three searched the disk, searched the news
    again, and searched until giving up. They mean the links just listed."""
    from app.tools import registry, results

    calls = []
    monkeypatch.setattr(registry, "dispatch",
                        lambda name, payload: calls.append(payload["url"])
                        or results.ok("opened", {"url": payload["url"]}, verified=True))
    router.handle_chat("查詢台灣 AI 工具，列出 2 個結果", f"open-all-{followup}")
    env = router.handle_chat(followup, f"open-all-{followup}")
    assert env["meta"]["reason"] == "list_reference_open" and env["meta"]["tool_loop"] is False
    assert calls == ["https://example.com/ai-tools", "https://example.com/compare"]
    assert "打開了 2 則" in env["friendly_message"]


def test_a_topic_that_is_not_in_the_list_is_a_new_request(monkeypatch, fake_search):
    """Owner's routing review, 2026-10-14: after one list, 「幫我打開聯合新聞網」 and
    「打開我桌面的新聞稿.docx」 opened its first three links."""
    from app.agent import router_news, router_state
    from app.tools import registry

    monkeypatch.setattr(registry, "dispatch", lambda *a, **k: pytest.fail("opened a listed link"))
    router_state.LAST_CANDIDATES["c-topic"] = [{"title": "台灣 AI 工具整理", "url": "https://example.com/ai-tools"},
                                               {"title": "AI 工具比較", "url": "https://example.com/compare"}]
    for text in ("幫我打開打房的新聞", "幫我打開聯合新聞網", "打開我桌面的新聞稿.docx",
                 "打開這個網址 https://www.cna.com.tw", "幫我打開記事本把這些新聞標題貼上"):
        assert router_news._resolve_open_list_reference("c-topic", text) is None, text
    router_state.LAST_CANDIDATES.pop("c-topic", None)
