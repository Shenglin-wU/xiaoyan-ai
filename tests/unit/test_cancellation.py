"""Task cancellation registry tests (work-package E, §6)."""

import pytest

from app.agent import cancellation
from app.agent.cancel_token import CancelToken


def test_lifecycle_running_to_completed():
    tid = "conv-cancel-1"
    cancellation.start(tid)
    assert cancellation.status(tid)["state"] == cancellation.RUNNING
    assert cancellation.is_cancelled(tid) is False
    cancellation.finish(tid)
    assert cancellation.status(tid)["state"] == cancellation.COMPLETED


def test_request_cancel_flips_token_then_finishes_cancelled():
    tid = "conv-cancel-2"
    cancellation.start(tid)
    res = cancellation.request_cancel(tid)
    assert res["found"] and res["state"] == cancellation.CANCELLING
    assert cancellation.is_cancelled(tid) is True
    cancellation.finish(tid)  # a task asked to cancel finishes as cancelled
    assert cancellation.status(tid)["state"] == cancellation.CANCELLED


def test_cancel_unknown_task_is_not_found():
    res = cancellation.request_cancel("never-started")
    assert res["found"] is False


def test_empty_task_id_is_safe():
    assert cancellation.start("") is None
    assert cancellation.is_cancelled("") is False
    assert cancellation.request_cancel("")["found"] is False


def test_task_scope_finishes_and_clears_active_task():
    tid = "conv-scope-complete"
    with cancellation.task_scope(tid):
        assert cancellation.active() == tid
        assert cancellation.status(tid)["state"] == cancellation.RUNNING
    assert cancellation.active() is None
    assert cancellation.status(tid)["state"] == cancellation.COMPLETED


def test_task_scope_marks_exception_as_failed():
    tid = "conv-scope-failed"
    with pytest.raises(RuntimeError):
        with cancellation.task_scope(tid):
            raise RuntimeError("boom")
    assert cancellation.active() is None
    assert cancellation.status(tid)["state"] == cancellation.FAILED
def test_new_generation_cancels_old_worker_without_cancelling_new_worker():
    cancellation.start("same-conversation")
    old = CancelToken("same-conversation")
    cancellation.start("same-conversation")
    new = CancelToken("same-conversation")

    assert old.is_cancelled() is True
    assert new.is_cancelled() is False
