"""Freshness GATE in the loop: a Tier-A volatile-fact query may not end without a real
web_search (no 打太極, no fabricating) — but a missing-subject clarification is allowed,
and Tier-B/C are never gated. Bounded nudges → always finishes (no infinite retry).
"""

from __future__ import annotations

from app.agent import executor, freshness as fr, loop
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools import results


def _profile(text: str) -> dict:
    return {"freshness": fr.classify(text)}


def _was_nudged(provider: ScriptedProvider) -> bool:
    needle = loop._FRESHNESS_NUDGE[:10]
    return any(needle in (m.get("content") or "")
               for call in provider.calls for m in call if m.get("role") == "user")


def test_tier_A_without_search_is_nudged_then_finishes_honestly():
    text = "今天的房市新聞有哪些"
    # model keeps hedging from memory (no web_search) — the gate must push it to search,
    # then (bounded) let it finish honestly rather than loop forever.
    provider = ScriptedProvider([
        ProviderResponse(text="你想看哪個媒體？"),
        ProviderResponse(text="你想看哪個媒體？"),
        ProviderResponse(text="先給你已知的背景。"),
    ])
    res = loop.run_tool_loop(provider, text, conversation_id="frg-1", task_profile=_profile(text))
    assert _was_nudged(provider)
    assert len(provider.calls) >= 2
    assert res["status"] in ("已完成", "部分完成")          # finishes — no infinite retry


def test_tier_A_with_real_search_not_nudged(monkeypatch):
    text = "今天的房市新聞有哪些"

    def fake_run_tool(name, args, **kw):
        if name == "web_search":
            return results.ok("找到", data={"results": [
                {"title": "房市新聞A", "url": "https://n.example/a"}]}, verified=True)
        return results.fail("unknown_tool")

    monkeypatch.setattr(executor, "run_tool", fake_run_tool)
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("web_search", {"query": "房市新聞"}, "s1")]),
        ProviderResponse(text="幫你找到三則房市新聞，重點如下。"),
    ])
    res = loop.run_tool_loop(provider, text, conversation_id="frg-2", task_profile=_profile(text))
    assert not _was_nudged(provider)                       # searched → gate satisfied
    assert res["status"] == "已完成"


def test_market_without_subject_allows_clarification_not_nudged():
    text = "股價多少"                                       # no company → a legit question
    assert not fr.should_enforce(fr.classify(text))
    provider = ScriptedProvider([ProviderResponse(text="你想查哪一家公司的股價呢？")])
    res = loop.run_tool_loop(provider, text, conversation_id="frg-3", task_profile=_profile(text))
    assert not _was_nudged(provider)
    assert res["status"] == "已完成"


def test_tier_C_never_nudged():
    text = "解釋一下量子糾纏的原理"
    provider = ScriptedProvider([ProviderResponse(text="量子糾纏是指…")])
    res = loop.run_tool_loop(provider, text, conversation_id="frg-4", task_profile=_profile(text))
    assert not _was_nudged(provider)
    assert res["status"] == "已完成"


def test_a_real_weather_lookup_is_fresh_and_its_answer_stands(monkeypatch):
    """「今天天氣怎麼樣」: the weather tool returned the forecast, the gate still asked
    for web_search twice, and the last reply (「還需要查什麼嗎？」) replaced it."""
    text = "今天天氣怎麼樣"
    assert fr.should_enforce(fr.classify(text))

    def fake_run_tool(name, args, **kw):
        if name == "weather":
            return results.ok("台北今天陰天 23–29°C", data={"days": [{}]}, verified=True)
        return results.fail("unknown_tool")

    monkeypatch.setattr(executor, "run_tool", fake_run_tool)
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("weather", {"location": "台北"}, "w1")]),
        ProviderResponse(text="今天台北陰天，23 到 29 度，不用帶傘。"),
        ProviderResponse(text="還需要我查什麼嗎？"),
    ])
    res = loop.run_tool_loop(provider, text, conversation_id="frg-5", task_profile=_profile(text))
    assert not _was_nudged(provider)
    assert "23 到 29 度" in res["friendly_message"]


def test_a_failed_weather_lookup_is_not_fresh(monkeypatch):
    text = "今天天氣怎麼樣"
    monkeypatch.setattr(executor, "run_tool",
                        lambda name, args, **kw: results.fail("network_error"))
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("weather", {"location": "台北"}, "w1")]),
        ProviderResponse(text="應該是晴天吧。"),
        ProviderResponse(text="查不到即時天氣。"),
        ProviderResponse(text="查不到即時天氣。"),
    ])
    loop.run_tool_loop(provider, text, conversation_id="frg-6", task_profile=_profile(text))
    assert _was_nudged(provider)


def test_an_opinion_question_is_a_conversation_not_a_report():
    """「我問他的想法 他給我搜尋資料 我是要他能夠思考跟我對話」"""
    text = "你覺得明年的房地產會好嗎"
    f = fr.classify(text)
    assert not fr.should_enforce(f), "no search is forced on an opinion"
    d = fr.directive(f)
    assert "你的看法" in d and "不要列清單" in d and "不要貼來源" in d
