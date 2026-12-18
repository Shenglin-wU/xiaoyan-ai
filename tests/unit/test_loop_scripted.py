"""Loop behaviour with a scripted (offline) provider — never a real-machine proof."""

from app.agent import loop
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools.results import ToolResult


def test_plain_reply_completes():
    provider = ScriptedProvider([ProviderResponse(text="你好，我可以幫你操作電腦。")])
    res = loop.run_tool_loop(provider, "嗨")
    assert res["status"] == "已完成"
    assert "操作電腦" in res["friendly_message"]
    assert res["meta"]["provider"] == "scripted"


def test_unknown_tool_call_is_handled_then_model_finishes():
    # Model calls a non-existent tool; loop returns unknown_tool result, model then
    # gives a final text answer.
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("no_such_tool", {}, "c1")]),
        ProviderResponse(text="抱歉，我沒有這個能力。"),
    ])
    res = loop.run_tool_loop(provider, "做點什麼")
    # unknown_tool is NOT a local contract error (it's a model mistake), so the loop
    # continues and the model finishes.
    assert res["status"] in ("已完成", "部分完成")
    assert any(s["tool"] == "no_such_tool" and not s["success"] for s in res["steps"])


def test_repeated_failed_action_switches_strategy_before_stopping():
    repeated = ProviderResponse(tool_calls=[ToolCall("no_such_tool", {"target": "x"}, "c")])
    provider = ScriptedProvider([
        repeated,
        repeated,
        repeated,
        ProviderResponse(text="我已改用另一條路完成。"),
    ])
    profile = {
        "task_type": "general",
        "strategy_plan": {
            "primary_strategy": "browser_dom",
            "fallback_strategies": ["desktop_uia"],
            "max_strategy_switches": 1,
        },
    }

    res = loop.run_tool_loop(
        provider,
        "完成這個任務",
        conversation_id="strategy-switch-loop",
        max_steps=5,
        task_profile=profile,
    )

    assert res["status"] == "部分完成"
    assert res["friendly_message"] == "我已改用另一條路完成。"
    runtime = res["context_update"]["strategy_runtime"]
    assert runtime["active_strategy"] == "desktop_uia"
    assert runtime["switches_done"] == 1
    assert res["metrics"]["strategy_switches"] == 1
    assert any("不可再用相同工具與參數" in str(m.get("content"))
               for m in provider.calls[-1] if m.get("role") == "user")


def test_verified_action_is_not_executed_twice(monkeypatch):
    repeated = ProviderResponse(
        tool_calls=[ToolCall("desktop_open_app", {"app_name": "LINE"}, "open")]
    )
    provider = ScriptedProvider([
        repeated,
        repeated,
        ProviderResponse(text="LINE 已經開啟。"),
    ])
    calls = []

    def fake_run_tool(name, arguments, **kwargs):
        calls.append((name, arguments))
        return ToolResult(
            success=True,
            summary="已開啟 LINE。",
            executed=True,
            verified=True,
            verification_evidence={"foreground": True},
        )

    monkeypatch.setattr(loop.executor, "run_tool", fake_run_tool)

    res = loop.run_tool_loop(
        provider,
        "打開 LINE",
        conversation_id="verified-action-dedup",
        max_steps=4,
    )

    assert res["status"] == "已完成"
    assert calls == [("desktop_open_app", {"app_name": "LINE"})]
    assert any(
        "未重複執行" in step.get("summary", "")
        for step in res["steps"]
    )


def test_verified_observation_can_run_again_for_post_action_verification(monkeypatch):
    observe = ProviderResponse(
        tool_calls=[ToolCall("browser_snapshot", {}, "observe")]
    )
    provider = ScriptedProvider([
        observe,
        observe,
        ProviderResponse(text="畫面已重新確認。"),
    ])
    calls = []

    def fake_run_tool(name, arguments, **kwargs):
        calls.append((name, arguments))
        return ToolResult(
            success=True,
            summary="已讀取目前畫面。",
            executed=True,
            verified=True,
        )

    monkeypatch.setattr(loop.executor, "run_tool", fake_run_tool)

    res = loop.run_tool_loop(
        provider,
        "重新確認畫面",
        conversation_id="verified-observation-repeat",
        max_steps=4,
    )

    assert res["status"] == "已完成"
    assert calls == [
        ("browser_snapshot", {}),
        ("browser_snapshot", {}),
    ]
