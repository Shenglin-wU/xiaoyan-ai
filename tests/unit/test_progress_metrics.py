"""Loop progress events (§11) + metrics (§17), via the offline scripted provider."""

from app.agent import loop
from app.agent.progress_bus import Emitter
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider


def test_loop_emits_events_and_collects_metrics():
    events = []
    em = Emitter(lambda ev: events.append(ev))
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("no_such_tool", {}, "c1")]),
        ProviderResponse(text="處理完成。"),
    ])
    res = loop.run_tool_loop(provider, "幫我做點事", emitter=em)
    etypes = [e["event"] for e in events]
    assert "planning" in etypes
    assert "executing" in etypes
    assert etypes[-1] in ("completed", "failed")
    # executing event carries the (raw) tool name for the detail panel only
    exec_ev = next(e for e in events if e["event"] == "executing")
    assert exec_ev["tool"] == "no_such_tool"
    assert exec_ev["message"]  # human-phrased

    m = res["metrics"]
    assert m["llm_rounds"] == 2
    assert m["tool_calls"] == 1
    assert m["total_elapsed_ms"] >= 0


def test_metrics_present_on_plain_reply():
    provider = ScriptedProvider([ProviderResponse(text="你好。")])
    res = loop.run_tool_loop(provider, "嗨")
    assert "metrics" in res and res["metrics"]["llm_rounds"] == 1
    assert res["metrics"]["tool_calls"] == 0


def test_null_emitter_is_safe():
    # default (no emitter) must not raise
    provider = ScriptedProvider([ProviderResponse(text="ok")])
    res = loop.run_tool_loop(provider, "嗨")
    assert res["status"] == "已完成"


def test_metrics_expose_canonical_end_to_end_milestone_names():
    provider = ScriptedProvider([ProviderResponse(text="完成。")])
    result = loop.run_tool_loop(provider, "請回答")
    milestones = result["metrics"]["milestones_ms"]
    assert "input_received" in milestones
    assert "provider_started" in milestones
    assert "provider_first_token" in milestones
    assert "response_displayed" in milestones
    assert "task_completed" in milestones
    assert milestones["input_received"] <= milestones["task_completed"]
