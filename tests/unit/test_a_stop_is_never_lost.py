"""A stop is never lost, whatever stage the turn is in (P0, 2026-12-04).

The second live Facebook run: the owner-input watch asked to stop 2 s in, and the run went
on for 32 s and six model calls. Three ways one task's stop was lost, all in the one
cancellation registry (app/agent/cancellation.py):

  A. the stop came while the request was being read, before the router registered the
     turn: `request_cancel` found no record and dropped it;
  B. the web preflight ran in a nested `task_scope` that, ending, marked the whole turn
     finished and cleared which task the thread drives;
  C. the loop's own `start` opened a turn already asked to stop as a new RUNNING one.

Every test goes through the real router entry (router.handle_chat), the real web preflight,
the real runtime router and the real agent loop; only Windows, Chrome and the model are
stand-ins (the Desk of test_work_window_before_owner_window and a scripted model).
"""

from __future__ import annotations

import threading
import uuid

import pytest

from app.agent import cancellation, executor, intent_judgment, loop, progress, router, task_complexity, turn_context
from app.agent.providers.base import BaseAgentProvider, ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.browser import job_window, perception_hub, runtime_router as rr, task_binding, work_window
from app.tools import results
from tests.unit.test_work_window_before_owner_window import OURS, TASK, Desk

REAL_LOOP = loop.run_tool_loop


@pytest.fixture(autouse=True)
def _clean():
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    turn_context.set_owner_text("")
    yield
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    turn_context.set_owner_text("")


class Turn:
    """One request through the real route, with a scripted model and recorded tools."""

    def __init__(self, monkeypatch, script, *, tools=None):
        self.conv = "stop-" + uuid.uuid4().hex[:8]
        self.desk = Desk(monkeypatch)
        monkeypatch.setattr("app.agent.loop.run_tool_loop", REAL_LOOP)       # the real loop
        self.model = ScriptedProvider(script)
        monkeypatch.setattr(router, "select_provider", lambda: (self.model, ""))
        monkeypatch.setattr(intent_judgment, "make_caller", lambda provider: (lambda prompt: None))
        self.tools: list[str] = []
        tools = tools or {}

        def run_tool(name, args, **kw):
            self.tools.append(name)
            hook = tools.get(name)
            if hook:
                hook()
            return results.ok("讀到頁面", {"text": "粉絲專頁"}, verified=True)

        monkeypatch.setattr(executor, "run_tool", run_tool)

    def stop(self):
        cancellation.request_cancel(self.conv)

    def run(self) -> dict:
        return router.handle_chat(TASK, self.conv) or {}

    @property
    def model_calls(self) -> int:
        return len(self.model.calls)


def _stopped(env: dict, turn: Turn) -> None:
    assert env.get("status") == progress.CANCELLED, env.get("status")
    assert (env.get("meta") or {}).get("outcome") == "cancelled_by_user"
    st = cancellation.status(turn.conv)
    assert st["state"] in (cancellation.CANCELLED, cancellation.CANCELLING)


def _read(n):
    return ProviderResponse(tool_calls=[ToolCall("browser_read_page", {}, f"r{n}")])


# ── the race of the live run, step by step ─────────────────────────────────────────
def test_the_live_race_a_stop_while_the_work_window_opens_survives_the_loops_start(monkeypatch):
    turn = Turn(monkeypatch, [_read(1), "這些是你的粉專。"])
    real_open = job_window.open_window

    def open_and_stop(**kw):
        out = real_open(**kw)                    # the Desk's stand-in: the window appears
        turn.stop()                              # ... and the owner says stop meanwhile
        return out

    monkeypatch.setattr(job_window, "open_window", open_and_stop)
    seen_at_loop = {}
    real_start = cancellation.start

    def start(task_id, **kw):
        out = real_start(task_id, **kw)
        seen_at_loop.setdefault("states", []).append(cancellation.status(task_id)["state"])
        return out

    monkeypatch.setattr(cancellation, "start", start)
    env = turn.run()
    _stopped(env, turn)
    assert turn.model_calls == 0 and turn.tools == []           # nothing after the stop
    assert ("open_work_window" in [e[0] for e in turn.desk.events])
    assert "running" not in seen_at_loop.get("states", [])[1:]  # never RUNNING again
    assert turn.desk.touched_owner() == []


def test_the_stage_by_stage_order_preflight_ends_then_the_loop_starts(monkeypatch):
    """Steps 3-6 of the owner's list, through cancellation itself: a stop inside the
    preflight's scope, the scope ends, the loop registers - the turn stays stopped."""
    conv = "order-" + uuid.uuid4().hex[:6]
    cancellation.start(conv, accepted_at=0.0)          # the router
    cancellation.set_active(conv)
    gen = cancellation.generation(conv)
    with cancellation.task_scope(conv):                 # the web preflight
        cancellation.request_cancel(conv)
    assert cancellation.status(conv)["state"] == cancellation.CANCELLING   # not finished by the scope
    cancellation.start(conv)                            # the loop
    assert cancellation.generation(conv) == gen and cancellation.is_cancelled(conv)
    cancellation.request_cancel(conv)                   # a second stop changes nothing
    assert cancellation.status(conv)["state"] == cancellation.CANCELLING
    cancellation.finish(conv, generation=gen)
    cancellation.start(conv)                            # the loop again, same turn, after it ended
    assert cancellation.is_cancelled(conv)              # still stopped: not restarted
    cancellation.set_active(None)


# ── a stop at every stage ─────────────────────────────────────────────────────────
def test_a_stop_while_the_request_is_being_read_before_the_turn_registers(monkeypatch):
    """What happened in the live run (A): nothing is opened, nothing asked of the model."""
    turn = Turn(monkeypatch, [_read(1), "好了。"])
    real_classify = task_complexity.classify

    def classify(message, *a, **k):
        turn.stop()
        return real_classify(message, *a, **k)

    monkeypatch.setattr(task_complexity, "classify", classify)
    env = turn.run()
    _stopped(env, turn)
    assert (env.get("meta") or {}).get("reason") == "cancelled_before_start"
    assert turn.model_calls == 0 and turn.tools == []
    assert not any(e[0] == "open_work_window" for e in turn.desk.events)


def test_a_stop_said_before_the_request_does_not_stop_it(monkeypatch):
    turn = Turn(monkeypatch, ["沒有讀到粉專。"])
    turn.stop()                                      # before the request came in
    env = turn.run()
    assert env.get("status") != progress.CANCELLED and turn.model_calls == 1


def test_a_stop_before_the_work_window_is_opened(monkeypatch):
    turn = Turn(monkeypatch, [_read(1), "好了。"])
    real = rr.open_in_own_work_window

    def stop_first(url, **kw):
        turn.stop()
        return real(url, **kw)

    monkeypatch.setattr(rr, "open_in_own_work_window", stop_first)
    env = turn.run()
    _stopped(env, turn)
    assert not any(e[0] == "open_work_window" for e in turn.desk.events)   # nothing opened
    assert turn.model_calls == 0 and turn.tools == []


def test_a_stop_while_the_page_loads(monkeypatch):
    turn = Turn(monkeypatch, [_read(1), "好了。"])
    real_observe = perception_hub.observe

    def observe(handle, **kw):
        if str(handle) == OURS:
            turn.stop()
        return real_observe(handle, **kw)

    monkeypatch.setattr(perception_hub, "observe", observe)
    env = turn.run()
    _stopped(env, turn)
    assert turn.model_calls == 0 and turn.tools == []


def test_a_stop_before_the_first_model_call(monkeypatch):
    turn = Turn(monkeypatch, [_read(1), "好了。"])
    real_build = ScriptedProvider.build_initial_messages

    def build(self, system, user, history=None):
        turn.stop()                                  # the loop is about to register and ask
        return real_build(self, system, user, history)

    monkeypatch.setattr(ScriptedProvider, "build_initial_messages", build)
    env = turn.run()
    _stopped(env, turn)
    assert turn.model_calls == 0 and turn.tools == []


def test_a_stop_while_the_model_answers_runs_none_of_its_tools(monkeypatch):
    turn = Turn(monkeypatch, [lambda messages: (turn.stop(), _read(1))[1], "好了。"])
    env = turn.run()
    _stopped(env, turn)
    assert turn.model_calls == 1 and turn.tools == []           # its answer is not acted on


def test_a_stop_while_a_tool_runs_asks_nothing_more(monkeypatch):
    turn = Turn(monkeypatch, [_read(1), _read(2), "好了。"],
                tools={"browser_read_page": lambda: turn.stop()})
    env = turn.run()
    _stopped(env, turn)
    assert turn.tools == ["browser_read_page"] and turn.model_calls == 1


def test_without_a_stop_the_turn_runs_as_before(monkeypatch):
    turn = Turn(monkeypatch, [_read(1), "讀到了粉專清單。"])
    env = turn.run()
    assert env.get("status") == progress.DONE and (env.get("meta") or {}).get("outcome") == "done"
    assert turn.model_calls == 2 and turn.tools == ["browser_read_page"]


# ── the paid-call entry ──────────────────────────────────────────────────────────
def test_a_model_request_on_a_stopped_turns_thread_is_never_sent(monkeypatch):
    conv = "paid-" + uuid.uuid4().hex[:6]
    cancellation.start(conv, accepted_at=0.0)
    cancellation.set_active(conv)
    cancellation.request_cancel(conv)
    try:
        assert BaseAgentProvider.request_cancelled(ScriptedProvider([]))          # every provider's check
        from app.agent.providers import gemini

        monkeypatch.setattr(gemini.urllib.request if hasattr(gemini, "urllib") else __import__("urllib.request"),
                            "urlopen", lambda *a, **k: pytest.fail("a request was sent"), raising=False)
        with pytest.raises(TimeoutError):
            gemini.generate_once("gemini-3.8-flash", b"{}", "key")
    finally:
        cancellation.set_active(None)
    # A thread that drives no task is not stopped by someone else's stop.
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("v", BaseAgentProvider.request_cancelled(ScriptedProvider([]))))
    t.start()
    t.join(5)
    assert out["v"] is False


# ── an honest outcome ────────────────────────────────────────────────────────────
def test_pages_read_without_a_confirmed_account_are_not_a_finished_job(monkeypatch):
    turn = Turn(monkeypatch, [ProviderResponse(tool_calls=[ToolCall("social_accounts", {"action": "list"}, "s1")]),
                              "目前有 2 個粉專：測試專頁 B、範例粉專。"])

    def run_tool(name, args, **kw):
        turn.tools.append(name)
        return results.ok("讀到的粉絲專頁：（清單裡沒有粉絲專頁）。這份清單還沒記成你的粉專。",
                          {"platform": "facebook", "pages_unconfirmed": [], "account": {"status": "unknown"}},
                          executed=True, verified=False)

    monkeypatch.setattr(executor, "run_tool", run_tool)
    env = turn.run()
    assert env.get("status") == progress.PARTIAL
    assert (env.get("meta") or {}).get("outcome") == "account_unconfirmed"
    assert "Facebook 已登入，但尚未確認帳號身分" in env.get("friendly_message", "")
