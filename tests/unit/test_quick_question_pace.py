"""「市場如何」 took 46s: nine web searches, each a model round. A quick question is
told after three that it has enough, and refused past five; a question that asks
for depth keeps searching. And the trace no longer probes every provider."""
from __future__ import annotations

import pathlib

from app.agent import executor, loop
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools import results


def _searching(n):
    return [ProviderResponse(tool_calls=[ToolCall("web_search", {"query": f"台股 {i}"}, f"s{i}")])
            for i in range(n)] + [ProviderResponse(text="台股今天大漲。")]


def _nudged(provider):
    return any("直接、簡短地回答" in (m.get("content") or str(m.get("parts") or ""))
               for call in provider.calls for m in call if m.get("role") == "user")


def _fake_search(monkeypatch):
    calls = []

    def run_tool(name, args, **kw):
        calls.append(name)
        return results.ok("找到", data={"results": [{"title": "台股", "url": "https://n.example/a"}]},
                          verified=True)
    monkeypatch.setattr(executor, "run_tool", run_tool)
    return calls


def test_a_quick_question_is_told_it_has_enough(monkeypatch):
    calls = _fake_search(monkeypatch)
    provider = ScriptedProvider(_searching(9))
    loop.run_tool_loop(provider, "市場如何", conversation_id="qq-1")
    assert _nudged(provider)
    assert len(calls) <= loop.MAX_GATHERING_CALLS_HARD


def test_a_question_asking_for_depth_is_not_hurried(monkeypatch):
    calls = _fake_search(monkeypatch)
    provider = ScriptedProvider(_searching(6))
    loop.run_tool_loop(provider, "幫我詳細研究今天台股各家的看法", conversation_id="qq-2")
    assert not _nudged(provider) and len(calls) == 6


def test_the_trace_reads_the_cached_health_only():
    source = pathlib.Path("app/agent/router.py").read_text(encoding="utf-8")
    start = source.index('"request_id": uuid.uuid4().hex[:12]')
    assert "provider_health.cached()" in source[start - 900:start]


def test_a_model_that_keeps_asking_past_the_ceiling_is_stopped(monkeypatch):
    """Refused calls still cost a model round each. 「把我的 LINE 登出」 was refused
    search after search until the 16-step limit, 45-65 s for nothing new."""
    calls = _fake_search(monkeypatch)
    provider = ScriptedProvider(_searching(15))
    result = loop.run_tool_loop(provider, "把我的 LINE 登出", conversation_id="qq-3")

    assert len(calls) <= loop.MAX_GATHERING_CALLS_HARD
    refusals = sum(1 for st in result.get("steps") or []
                   if st.get("error_type") == "gathering_limit_reached")
    assert refusals == loop.GATHER_REFUSALS_BEFORE_STOP
    # it stopped well before the step limit
    assert len(provider.calls) < loop.MAX_STEPS_DEFAULT
