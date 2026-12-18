from concurrent.futures import ThreadPoolExecutor
import threading
import time

import pytest

from app.agent import executor
from app.tools import results


def test_same_task_step_and_signature_dispatches_once(monkeypatch):
    calls = []
    monkeypatch.setattr(executor.registry, "get", lambda name: type(
        "Spec", (), {"risk_level": "low"})())
    monkeypatch.setattr(executor.safety, "evaluate", lambda *a, **k: {
        "allow": True, "requires_confirmation": False, "risk": "low", "reason": ""
    })
    monkeypatch.setattr(executor.registry, "dispatch", lambda name, args: (
        calls.append((name, args)) or results.ok(
            "done", verified=True, verification_evidence=[{"source": "test"}]
        )
    ))

    first = executor.run_tool("desktop_open_app", {"app_name": "LINE"},
                              task_id="idem-task", step_id="step-1")
    second = executor.run_tool("desktop_open_app", {"app_name": "LINE"},
                               task_id="idem-task", step_id="step-1")
    assert first.success and second.success
    assert len(calls) == 1
    assert second.executed is False
    assert second.data["deduplicated"] is True


def test_failed_signature_is_blocked_and_returns_recovery_ladder(monkeypatch):
    calls = []
    monkeypatch.setattr(executor.registry, "get", lambda name: type(
        "Spec", (), {"risk_level": "low"})())
    monkeypatch.setattr(executor.safety, "evaluate", lambda *a, **k: {
        "allow": True, "requires_confirmation": False, "risk": "low", "reason": ""
    })
    monkeypatch.setattr(executor.registry, "dispatch", lambda name, args: (
        calls.append((name, args)) or results.fail("not_found", "missing")
    ))

    first = executor.run_tool("desktop_open_path", {"path": "missing"},
                              task_id="failed-task", step_id="step-1")
    second = executor.run_tool("desktop_open_path", {"path": "missing"},
                               task_id="failed-task", step_id="step-1")
    assert first.success is False and second.success is False
    assert len(calls) == 1
    assert second.error_type == "strategy_repeat_blocked"
    assert second.data["recovery_ladder"] == [
        "refresh_state", "switch_tool", "ask_missing_information", "honest_stop"
    ]


def test_concurrent_same_step_signature_dispatches_exactly_once(monkeypatch):
    calls = []
    lock = threading.Lock()
    monkeypatch.setattr(executor.registry, "get", lambda name: type(
        "Spec", (), {"risk_level": "low"})())
    monkeypatch.setattr(executor.safety, "evaluate", lambda *a, **k: {
        "allow": True, "requires_confirmation": False, "risk": "low", "reason": ""
    })

    def dispatch(name, args):
        with lock:
            calls.append((name, args))
        time.sleep(0.05)
        return results.ok("done", verified=True,
                          verification_evidence=[{"source": "test"}])

    monkeypatch.setattr(executor.registry, "dispatch", dispatch)
    with ThreadPoolExecutor(max_workers=5) as pool:
        rows = list(pool.map(
            lambda _: executor.run_tool(
                "desktop_open_app", {"app_name": "LINE"},
                task_id="concurrent-task", step_id="step-1",
            ),
            range(5),
        ))

    assert len(calls) == 1
    assert sum(bool(row.executed) for row in rows) == 1
    deduplicated = [row for row in rows if not row.executed]
    assert len(deduplicated) == 4
    assert all((row.data or {}).get("deduplicated") is True for row in deduplicated)
    assert all(
        row.error_type == "operation_in_progress" or (row.success and row.verified)
        for row in deduplicated
    )


def test_a_database_failure_does_not_become_a_second_dispatch(monkeypatch):
    """A lock timeout is not evidence that someone else owns the step.

    If claim_step_execution reported False on any error, the caller would look for
    the owner's record, find none, and dispatch — turning a database hiccup into a
    duplicated side effect. It must fail towards not acting.

    The failure is injected at COMMIT, not by replacing claim_step_execution: a
    mock of the function under test would have passed equally before the change,
    proving nothing about it.
    """
    from sqlalchemy.exc import OperationalError

    from app.agent import step_idempotency
    from app.db import database

    rolled_back = []

    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def add(self, _obj):
            return None

        def commit(self):
            raise OperationalError("claim", {}, Exception("database is locked"))

        def rollback(self):
            rolled_back.append(True)

        def get(self, _model, _key):
            # The claim never committed, so there is no owner record to find. With
            # the old shape this is what let reserve() return None — 「nobody owns
            # it, go ahead」 — and the tool ran a second time.
            return None

    monkeypatch.setattr(database, "get_session", _Session)

    with pytest.raises(OperationalError):
        step_idempotency.reserve("task-1", "step-1", "sig-1")
    assert rolled_back == [True]
