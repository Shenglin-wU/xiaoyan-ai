"""/api/routines/run-due runs the SAME tick the background scheduler runs.

It used to run routines itself, and had missed every lesson the scheduler learned:
it never advanced next_run, never notified, never spoke, had no error handling,
compared 「已完成」 against an English word list, and never marked the turn as
scheduler-originated — so a fired reminder could book another copy of itself,
which is the bug that put eight 喝水 rows in the store.
"""
from __future__ import annotations

from app.routines import runner
from app.runtime import proactive


def _one_due(monkeypatch, routine):
    monkeypatch.setattr(runner.store, "due_routines",
                        lambda **_kw: [dict(routine)])
    monkeypatch.setattr(runner.store, "get_routine", lambda rid: {"id": rid})


def test_runner_executes_due_routine_without_scheduler_confirmation(monkeypatch):
    _one_due(monkeypatch, {"id": 1, "instruction": "幫我整理今天的房市新聞重點",
                           "requires_confirmation": True, "auto_run_allowed": False})
    completed = []
    monkeypatch.setattr(runner.store, "mark_completed",
                        lambda rid, **_kw: completed.append(rid) or {"id": rid})
    monkeypatch.setattr(runner.store, "advance_next_run", lambda rid, **_kw: {"id": rid})

    seen = {}

    def handler(message, conversation_id):
        seen["message"] = message
        seen["conversation_id"] = conversation_id
        # The scheduler must have marked this turn as its own, or the routine's own
        # instruction can create another routine.
        seen["marked_as_routine"] = proactive.executing_routine()
        return {"status": "已完成"}

    result = runner.run_due(handler, owner_confirmed=False)

    assert seen["message"] == "幫我整理今天的房市新聞重點"
    assert seen["conversation_id"] == "routine-1"
    assert seen["marked_as_routine"] is True
    assert result["results"][0]["completed"] is True
    assert completed == [1]


def test_runner_does_not_mark_completed_when_agent_did_not_finish(monkeypatch):
    _one_due(monkeypatch, {"id": 2, "instruction": "幫我整理今天的房市新聞重點",
                           "requires_confirmation": False, "auto_run_allowed": True})
    completed, advanced = [], []
    monkeypatch.setattr(runner.store, "mark_completed",
                        lambda rid, **_kw: completed.append(rid) or {"id": rid})
    monkeypatch.setattr(runner.store, "advance_next_run",
                        lambda rid, **_kw: advanced.append(rid) or {"id": rid})

    result = runner.run_due(lambda _m, _c: {"status": "等待確認"})

    assert result["results"][0]["completed"] is False
    assert completed == []
    # Unfinished is not the same as untouched: without advancing, the routine stays
    # due and re-fires on every call.
    assert advanced == [2]


def test_the_runner_owns_no_execution_of_its_own():
    import inspect

    source = inspect.getsource(runner)
    assert "proactive.tick" in source
    assert "_is_done" not in source
    assert "handler(" not in source          # it does not call the agent itself
