from app.agent import router, task_complexity
from app.db import database


def test_unresolved_l1_escalates_to_the_loop_instead_of_dead_ending(monkeypatch):
    """An L1 owner that cannot deliver is OUR misrouting, not a user mistake.

    This used to answer 「這個簡單操作缺少必要資訊」 and stop. 「打開 LINE」 with no
    deterministic owner is still a task the loop can do with desktop_open_app, so
    the turn rejoins the one loop rather than being refused.
    """
    monkeypatch.setattr(router.direct_local_tasks, "maybe_handle", lambda *a, **k: None)
    fake_provider = type("Provider", (), {"name": "fake", "model": "fake"})()
    monkeypatch.setattr(router, "select_provider", lambda: (fake_provider, "ok"))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router, "_web_preflight",
                        lambda *a, **k: {"stop": False, "note_addition": ""})
    monkeypatch.setattr(router.loop, "run_tool_loop", lambda *a, **k: {
        "status": "done", "friendly_message": "LINE 開好了。", "steps": [],
        "confirmation": None, "context_update": {}, "meta": {"tool_loop": True},
    })

    result = router.handle_chat("打開 LINE", "complexity-l1-gate")

    assert result["meta"].get("reason") != "deterministic_owner_unresolved"
    assert result["meta"]["tool_loop"] is True
    assert result["meta"]["task_complexity"]["escalated_from"] == "direct_local_tasks"


def test_l0_conversation_still_never_buys_an_llm_call(monkeypatch):
    """L0 has nothing to execute, so it keeps its local answer and its cost of zero."""
    monkeypatch.setattr(router, "select_provider", lambda: (_ for _ in ()).throw(
        AssertionError("L0 must not select provider")))
    monkeypatch.setattr(router.loop, "run_tool_loop", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("L0 must not enter agent loop")))

    decision = task_complexity.classify("早安")
    assert decision.level == task_complexity.TaskComplexity.L0
    assert task_complexity.escalate_unresolved(decision) is decision


def test_escalation_happens_at_most_once():
    once = task_complexity.escalate_unresolved(
        task_complexity.classify("打開 LINE"))
    assert once.level == task_complexity.TaskComplexity.L2
    assert once.owner == "agent_loop"
    assert once.escalated_from == "direct_local_tasks"
    assert task_complexity.escalate_unresolved(once) is once


def test_l2_can_reach_single_provider_loop(monkeypatch):
    fake_provider = type("Provider", (), {"name": "fake", "model": "fake"})()
    monkeypatch.setattr(router, "select_provider", lambda: (fake_provider, "ok"))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    monkeypatch.setattr(router, "_prepare_turn", lambda *a, **k: (
        {"intent": "chat_or_unknown", "goal": "解釋這個概念",
         "task_complexity": {"level": "L2_bounded_multi_step"}},
        {"task_id": "l2-task"}, ""
    ))
    monkeypatch.setattr(router.loop, "run_tool_loop", lambda *a, **k: {
        "status": "done", "friendly_message": "完成", "steps": [],
        "confirmation": None, "context_update": {}, "meta": {"tool_loop": True},
    })
    monkeypatch.setattr(router, "_finish_turn", lambda *a, **k: None)
    monkeypatch.setattr(router, "_save_message", lambda *a, **k: None)
    monkeypatch.setattr(router, "_web_preflight", lambda *a, **k: {"stop": False, "note_addition": ""})
    monkeypatch.setattr(router, "_run_real_price_if_ready", lambda *a, **k: None)

    result = router.handle_chat("請解釋這個概念", "complexity-l2-loop")
    assert result["meta"]["tool_loop"] is True
    assert result["meta"]["task_complexity"]["level"].startswith("L2_")


def test_early_l2_result_gets_persistent_graph_and_requires_verification():
    conversation_id = "complexity-early-l2-graph"
    decision = task_complexity.classify("本機資料整理成 PDF")
    result = {
        "conversation_id": conversation_id,
        "status": "done",
        "steps": [{"tool": "document_create_pdf", "success": True}],
        "meta": {"reason": "document_output"},
    }

    router._attach_complex_task_graph("本機資料整理成 PDF", decision, result)

    graph = result["meta"]["task_graph"]
    assert graph["status"] == "blocked"
    assert graph["failure_reason"] == "post_execution_verification_failed"
    assert database.get_task_state(conversation_id)["task_graph"]["task_id"] == graph["task_id"]
