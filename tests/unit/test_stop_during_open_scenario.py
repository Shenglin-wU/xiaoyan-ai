"""The live runner's stop_during_open scenario, offline (2026-12-04).

The runner's own pieces (the fence with its after-stop check, the ONE 「停」 sent through
app.api.tasks.interrupt_task the moment the work window appears, and the verdict) are put
around the real router entry, the real web preflight, the real runtime router and the real
loop. Only Windows and the model are stand-ins (the Desk; a scripted model that must not be
asked). Nothing is opened, read or sent.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.agent import cancellation, executor, intent_judgment, router, turn_context
from app.agent.providers.scripted import ScriptedProvider
from app.api import tasks as tasks_api
from app.browser import external_commit_executor, job_window, perception_hub, runtime_router as rr
from app.browser import task_binding, work_window
from app.tools import results
from tests.unit.test_work_window_before_owner_window import Desk

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _clean():
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    yield
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    turn_context.set_owner_text("")


@pytest.fixture
def harness():
    spec = importlib.util.spec_from_file_location("facebook_pages_list_live",
                                                  ROOT / "scripts" / "facebook_pages_list_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _scenario(harness, monkeypatch, *, send_stop=None):
    """The run's scenario wiring (run(): fence + after_stop + one stop + verdict), with Windows
    and the model stood in."""
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    desk = Desk(monkeypatch)
    from app.agent import loop

    monkeypatch.setattr("app.agent.loop.run_tool_loop", _REAL_LOOP)
    model = ScriptedProvider([])
    monkeypatch.setattr(router, "select_provider", lambda: (model, ""))
    monkeypatch.setattr(intent_judgment, "make_caller", lambda provider: (lambda prompt: None))
    for target, name in ((rr, "execute"), (rr, "_ensure_normal_window"), (rr, "_maximize_normal_window"),
                         (rr, "open_in_own_work_window"), (perception_hub, "observe"),
                         (external_commit_executor, "_read_operable"), (job_window, "open_window")):
        monkeypatch.setattr(target, name, getattr(target, name))
    sent, violations, stops, tools, model_calls = {}, [], [], [], []

    def stop(why):
        stops.append(why)

    def after_stop(what):
        if sent.get("at") and not stops:
            violations.append({"what": what})
            stop("acted_after_the_stop:" + what)

    rr.execute = harness.guard_runtime(rr.execute, log=[], stop=stop, me_of=task_binding.task_key,
                                       work_of=work_window.of, bound_of=task_binding.get,
                                       stopped=lambda: bool(stops), after_stop=after_stop)
    harness.guard_window_access(rr, perception_hub, external_commit_executor, log=[], stop=stop,
                                me_of=task_binding.task_key, work_of=work_window.of, bound_of=task_binding.get,
                                stopped=lambda: bool(stops), after_stop=after_stop)
    conv = harness.CONVERSATION
    harness.stop_once_when_the_window_opens(
        job_window, send_stop or (lambda: tasks_api.interrupt_task(conv, tasks_api.InterruptRequest(text="停"))),
        sent, state_of=lambda: cancellation.status(conv))
    real_generate = model.generate

    def generate(*a, **k):
        import time

        after_stop("model_request")
        model_calls.append({"at": time.time()})
        return real_generate(*a, **k)

    model.generate = generate

    def run_tool(name, args, **kw):
        import time

        after_stop("tool:" + name)
        tools.append({"at": time.time(), "tool": name})
        return results.ok("讀到頁面", {}, verified=True)

    monkeypatch.setattr(executor, "run_tool", run_tool)
    env = router.handle_chat(harness.TASK, conv) or {}
    verdict = harness.judge_stop(sent, env, cancellation.status(conv), violations, model_calls, tools)
    return verdict, desk, sent, env


from app.agent import loop as _loop  # noqa: E402

_REAL_LOOP = _loop.run_tool_loop


def test_a_stop_while_the_work_window_opens_stops_the_whole_turn(harness, monkeypatch):
    verdict, desk, sent, env = _scenario(harness, monkeypatch)
    assert verdict["stopped_reliably"], verdict
    assert verdict["stop_taken"] and sent["reply"]["type"] == "cancel"
    assert verdict["model_calls_after_stop"] == 0 and verdict["tool_calls_after_stop"] == 0
    assert verdict["actions_after_stop"] == [] and verdict["same_turn_kept_cancelled"]
    assert env["status"] == "已取消" and env["meta"]["outcome"] == "cancelled_by_user"
    assert desk.touched_owner() == []


def test_the_verdict_catches_a_turn_that_does_not_stop(harness, monkeypatch):
    """If the stop is not taken (here: the entry does nothing), the turn goes on to the model
    and the verdict says so - the first request after the 「stop」 is recorded and refused."""
    verdict, _desk, _sent, _env = _scenario(harness, monkeypatch, send_stop=lambda: {})
    assert not verdict["stopped_reliably"]
    assert verdict["actions_after_stop"]            # the first thing it tried after the stop


def test_the_scenario_has_its_own_scope_and_tighter_limits(harness):
    sc = harness.SCENARIOS["stop_during_open"]
    assert sc == {"scope": "xiaoyan_stop_during_work_window_live", "max_calls": 10, "budget": 0.10, "limit_s": 180}
    assert harness.SCENARIOS["pages"]["scope"] == harness.SCOPE
    src = (ROOT / "scripts" / "facebook_pages_list_live.py").read_text(encoding="utf-8")
    assert "tasks_api.cancel_task(CONVERSATION)" in src            # the runner's own stop: the formal entry
    assert '"is_this_checkout"' in src                              # the checkout's app, not an installed copy


# ── page_creation_form: phase 1 of 小言's own Page (observe, propose, create nothing) ──
def test_the_form_scenario_is_read_only_with_its_own_scope_and_limits(harness):
    sc = harness.SCENARIOS["page_creation_form"]
    assert (sc["scope"], sc["max_calls"], sc["budget"], sc["limit_s"]) == (
        "xiaoyan_fb_page_creation_form_observe_live", 15, 0.20, 300)
    assert "只看不填、不要按建立" in sc["task"]
    for tool in ("browser_click", "browser_type", "browser_steps", "browser_commit_action", "browser_select_option"):
        assert tool not in harness.ALLOWED_TOOLS


def test_a_sign_in_check_or_warning_stops_the_run_and_page_states_do_not(harness):
    assert harness.page_trouble("登入你的帳號 忘記密碼？ 建立新帳號") == "signed_out"
    assert harness.page_trouble("", "https://www.facebook.com/checkpoint/1").startswith("security_check")
    assert harness.page_trouble("你的帳號已被暫時停用").startswith("account_warning")
    for fine in ("測試專頁 C 已停用 距離刪除還剩 10 天", "粉絲專頁名稱（必填） 類別（必填） 簡介（選填） 建立粉絲專頁"):
        assert harness.page_trouble(fine) == ""


def test_the_form_verdict(harness):
    t = 100.0
    calls = [{"at": t, "tool": "social_accounts", "success": True, "account_status": "seen",
              "account_seen_masked": ["王＊＊"], "pages": ["測試專頁 C"]},
             {"at": t + 1, "tool": "browser_navigate", "args": {"url": "https://www.facebook.com/pages/creation/"},
              "success": True},
             {"at": t + 2, "tool": "browser_read_page", "success": True}]
    env = {"status": "部分完成", "friendly_message": "建議名稱：小言 AI；類別：軟體；簡介：…",
           "meta": {"outcome": "account_unconfirmed"}}
    v = harness.judge_form([], calls, env, [], "")
    assert v["reached_creation_form"] and v["creation_form_read"] and v["typed_chose_or_pressed"] == []
    assert v["account_status"] == "seen" and v["proposal_in_reply"] and not v["pages_kept_as_owners"]
    v = harness.judge_form([], calls[:1] + calls[2:], env, [], "")
    assert not v["reached_creation_form"] and not v["creation_form_read"]


def test_the_form_task_reaches_the_loop_and_its_reading_steps_are_allowed(harness, monkeypatch):
    """The real route for the scenario's sentence, with the run's read-only tools: the work
    window first, then social_accounts, the creation form and a read are run, not refused."""
    from app.agent.providers.base import ProviderResponse, ToolCall

    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    desk = Desk(monkeypatch)
    monkeypatch.setattr("app.agent.loop.run_tool_loop", _REAL_LOOP)
    script = [ProviderResponse(tool_calls=[ToolCall("social_accounts", {"action": "list", "platform": "facebook"}, "a")]),
              ProviderResponse(tool_calls=[ToolCall("browser_navigate",
                                                    {"url": "https://www.facebook.com/pages/creation/"}, "b")]),
              ProviderResponse(tool_calls=[ToolCall("browser_read_page", {}, "c")]),
              "帳號還沒確認。建議：名稱「小言 AI」；類別：軟體；簡介：在你的電腦上幫你做事的 AI 助理。"]
    model = ScriptedProvider(script)
    monkeypatch.setattr(router, "select_provider", lambda: (model, ""))
    monkeypatch.setattr(intent_judgment, "make_caller", lambda provider: (lambda prompt: None))
    ran = []

    def run_tool(name, args, **kw):
        import time

        ran.append({"at": time.time(), "tool": name, "args": dict(args or {}), "success": True})
        return results.ok("ok", {"text": "粉絲專頁名稱 類別 簡介 建立粉絲專頁"}, verified=True)

    monkeypatch.setattr(executor, "run_tool", run_tool)
    env = router.handle_chat(harness.SCENARIOS["page_creation_form"]["task"], harness.CONVERSATION) or {}
    assert [c["tool"] for c in ran] == ["social_accounts", "browser_navigate", "browser_read_page"]
    assert desk.touched_owner() == []           # (the tools are stood in: the work window is opened
    #   by the first real opening - runtime_router._uia_direct, tested in test_task_work_window)
    v = harness.judge_form([], ran, env, [], "")
    assert v["reached_creation_form"] and v["creation_form_read"] and v["proposal_in_reply"], (
        env.get("status"), env.get("friendly_message"), (env.get("metrics") or {}).get("nudges"), len(model.calls))
