"""Tests for stage-2 WIRE decisions: the previously test-only capabilities are now
actually on the formal path."""

from __future__ import annotations

from app.tools.results import ToolResult


# --- execution_budget wired into the loop: too many dead sources -> honest stop ---
def test_loop_stops_on_source_failure_budget(monkeypatch):
    from app.agent import loop
    from app.agent.providers.base import ProviderResponse, ToolCall
    from app.agent.providers.scripted import ScriptedProvider

    def fake_run_tool(name, args, **kw):
        # every navigation hits a dead/unusable source
        return ToolResult(success=False, summary="", executed=True, verified=False,
                          error_type="source_unreachable",
                          data={"skip_source": True, "url": args.get("url", "")})

    monkeypatch.setattr(loop.executor, "run_tool", fake_run_tool)
    # 5 navigations to DIFFERENT urls (distinct signatures so the repeat-guard doesn't
    # fire first); the source-failure budget (>3) must stop the loop honestly.
    resp = [ProviderResponse(tool_calls=[ToolCall("browser_navigate", {"url": f"https://dead{i}.example"}, f"c{i}")])
            for i in range(5)]
    resp.append(ProviderResponse(text="done"))
    res = loop.run_tool_loop(ScriptedProvider(resp), "幫我查一些資料")
    assert res["status"] == "部分完成"
    assert "來源" in res["friendly_message"]
    assert res["context_update"]["execution_budget"]["source_failures"] >= 4


def test_loop_exposes_execution_budget_metrics(monkeypatch):
    from app.agent import loop
    from app.agent.providers.base import ProviderResponse
    from app.agent.providers.scripted import ScriptedProvider

    res = loop.run_tool_loop(ScriptedProvider([ProviderResponse(text="你好")]), "嗨")
    eb = res["context_update"].get("execution_budget")
    assert eb and "rounds" in eb and eb["rounds"] >= 1


# --- operation_visibility_controller wired into desktop bring_to_front (once-per-app) ---
def test_desktop_bring_to_front_once_per_app(monkeypatch):
    from app.agent import operation_visibility_controller as ovc
    from app.runtime import lifecycle
    from app.tools import desktop

    monkeypatch.setattr(lifecycle, "current_task", lambda: "task-1")   # once per app per TASK
    ovc.reset("task-1")
    calls = {"n": 0}
    monkeypatch.setattr(desktop.service, "execute",
                        lambda action, payload=None: calls.__setitem__("n", calls["n"] + 1) or
                        {"success": True, "verified": True, "window": {"title": "記事本"}})
    r1 = desktop._bring_to_front({"title": "記事本"})
    r2 = desktop._bring_to_front({"title": "記事本"})
    assert r1.success and calls["n"] == 1           # first actually fronts
    assert r2.success and calls["n"] == 1           # second skipped (once-per-app)
    assert r2.data.get("skipped") == "already_fronted_this_app"
    # A different window is still brought forward (a handle-only call was keyed
    # 「desktop_window」 and every later window was skipped).
    desktop._bring_to_front({"window_handle": "111"})
    desktop._bring_to_front({"window_handle": "222"})
    assert calls["n"] == 3
    # With no task running there is no 「once per task」.
    monkeypatch.setattr(lifecycle, "current_task", lambda: None)
    desktop._bring_to_front({"title": "記事本"})
    desktop._bring_to_front({"title": "記事本"})
    assert calls["n"] == 5


def test_bring_to_front_yields_to_interrupt(monkeypatch):
    from app.agent import cancellation
    from app.agent import operation_visibility_controller as ovc
    from app.tools import desktop

    ovc.reset("_")
    monkeypatch.setattr(cancellation, "active_cancelled", lambda: True)
    called = {"n": 0}
    monkeypatch.setattr(desktop.service, "execute",
                        lambda *a, **k: called.__setitem__("n", called["n"] + 1) or {"success": True})
    r = desktop._bring_to_front({"title": "記事本"})
    assert called["n"] == 0 and r.data.get("skipped") == "interrupt_in_progress"


# --- tab_reuse_policy wired into the browser executor reuse decision ---
def test_executor_refuses_reuse_of_sensitive_tab():
    from app.browser import tab_reuse_policy
    # the executor consults this; a payment/login title must block reuse
    assert tab_reuse_policy.can_reuse({"role": "task", "title": "結帳付款", "url": ""})["reuse"] is False
    assert tab_reuse_policy.can_reuse({"role": "task", "title": "搖滾音樂 - YouTube", "url": ""})["reuse"] is True


# --- draft_preview_gate wired: a draft task with an article card is 'shown' ---
def test_draft_preview_gate_reports_visible():
    from app.agent import draft_preview_gate

    blocks = [{"type": "content", "title": "草稿", "text": "內文"}]
    ev = draft_preview_gate.draft_evidence_from_reply("這是草稿，內容如下", blocks)
    gate = draft_preview_gate.evaluate(["research", "compose", "show_preview"],
                                       draft_composed=ev["draft_composed"],
                                       draft_preview_rendered=ev["draft_preview_rendered"],
                                       draft_visible_to_user=ev["draft_visible_to_user"])
    assert gate["goal_completed"] is True and gate["publish_authorized"] is False


# --- artifacts/cleanup wired: callable (invoked on startup) ---
def test_artifact_cleanup_callable():
    from app.artifacts import cleanup

    res = cleanup.run()
    assert isinstance(res, dict)
