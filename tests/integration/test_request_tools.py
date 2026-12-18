"""request_tools through the real executor and the real loop.

A turn starts with the tools there is evidence for; when the model needs a family it
was not handed it asks, and the next round has it. A request can never reach past
the turn's own policy.
"""
from __future__ import annotations

from app.agent import executor, loop, tool_selection
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools import manifest, registry, results


def test_request_tools_grants_known_families_and_refuses_unknown_ones():
    registry.ensure_loaded()
    ok = executor.run_tool("request_tools", {"families": ["browser", "files"], "reason": "要開網頁"})
    assert ok.success and ok.verified
    assert ok.data["families"] == ["browser", "files"]

    bad = executor.run_tool("request_tools", {"families": ["spaceship"]})
    assert not bad.success and bad.error_type == "unknown_tool_family"

    code = executor.run_tool("request_tools", {"families": ["code"]})
    assert not code.success, "code execution cannot be asked for through here"

    manifest.record([{"tool_name": "request_tools",
                      "test_name": "test_request_tools_grants_known_families_and_refuses_unknown_ones",
                      "passed": True}])


def test_a_plain_question_starts_small_and_a_request_widens_the_next_round(monkeypatch):
    registry.ensure_loaded()
    monkeypatch.setattr(executor, "run_tool",
                        lambda name, args, **kw: (registry.dispatch(name, args)
                                                  if name == "request_tools"
                                                  else results.ok("ok", verified=True)))
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("request_tools", {"families": ["browser"]}, "r1")]),
        ProviderResponse(tool_calls=[ToolCall("browser_navigate", {"url": "https://example.com"}, "n1")]),
        ProviderResponse(text="好了。"),
    ])
    loop.run_tool_loop(provider, "你覺得這個怎麼樣", conversation_id="rt-1")

    first, second = provider.schema_names_per_call[0], provider.schema_names_per_call[1]
    assert "request_tools" in first and "browser_navigate" not in first
    assert len(first) < 40
    assert "browser_navigate" in second


def test_the_everyday_phrasings_that_used_to_cost_an_extra_round_pick_their_tools():
    """Measured on real Gemini: these made the model ask for tools first."""
    cases = {
        "我現在最前面的是哪個程式": "desktop",
        "我的電腦最近很卡，幫我檢查一下": "system",
        "把我們剛剛聊的內容整理成一份會議紀錄檔給我": "documents",
        "幫我把目前剪下來的那段文字唸給我聽": "system",
        "幫我做一份這個月的記帳表": "files",
    }
    for message, family in cases.items():
        assert family in tool_selection.select_families(message, {}, ""), message
    for chat in ("你覺得早上喝咖啡還是喝茶比較好", "市場如何"):
        assert tool_selection.select_families(chat, {}, "") == set(), chat
