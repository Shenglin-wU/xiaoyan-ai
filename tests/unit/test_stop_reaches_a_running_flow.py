"""停 during a flow stops it, and a stop left over from an earlier task does not.

The panel runs flows with owner conversation 「orb」. If the orb's last task had been
stopped, its state stayed 「cancelled」 and the next flow stopped before step 1. And a
停 during a flow did nothing: the steps run in their own conversation, and the stop
only touched 「orb」.
"""
from __future__ import annotations

from app.agent import cancellation, progress
from app.flows import runner


def _flow(*steps):
    return {"name": "測試流程", "steps": list(steps)}


def _done():
    return {"status": progress.DONE, "friendly_message": "好了"}


def test_a_stale_stop_from_an_earlier_task_does_not_stop_a_new_flow():
    owner = "orb-stale-test"
    cancellation.start(owner)
    cancellation.request_cancel(owner)
    cancellation.finish(owner)                      # the earlier task ended 「cancelled」
    assert cancellation.is_cancelled(owner)

    calls = []
    report = runner.run(_flow("第一步", "第二步"),
                        handler=lambda i, c, **kw: calls.append(i) or _done(),
                        owner_conversation_id=owner)
    assert calls == ["第一步", "第二步"]
    assert report["outcome"] == runner.COMPLETED


def test_stop_during_a_step_cancels_that_step_and_ends_the_flow():
    owner = "orb-live-stop-test"
    calls, step_cancelled = [], []

    def handler(instruction, conversation_id, **kw):
        calls.append(instruction)
        cancellation.start(conversation_id)          # the step's own turn is running
        if instruction == "第一步":
            cancellation.request_cancel(owner)      # the owner says 停 on the orb
            step_cancelled.append(cancellation.is_cancelled(conversation_id))
            cancellation.finish(conversation_id)
            return {"status": progress.CANCELLED, "friendly_message": "已停止"}
        cancellation.finish(conversation_id)
        return _done()

    report = runner.run(_flow("第一步", "第二步", "第三步"), handler=handler,
                        owner_conversation_id=owner)
    assert step_cancelled == [True], "the stop reached the step running in its own conversation"
    assert calls == ["第一步"], "no later step ran"
    assert report["outcome"] == runner.CANCELLED


def test_stop_between_steps_ends_the_flow():
    owner = "orb-between-test"
    calls = []

    def handler(instruction, conversation_id, **kw):
        calls.append(instruction)
        if instruction == "第一步":
            # finished, and then the owner said 停 before the next step began
            cancellation.request_cancel(owner)
        return _done()

    report = runner.run(_flow("第一步", "第二步"), handler=handler,
                        owner_conversation_id=owner)
    assert calls == ["第一步"]
    assert report["outcome"] == runner.CANCELLED
    assert len(report["completed_steps"]) == 1, "what already happened is reported"


def test_a_stop_after_the_run_touches_nothing():
    owner = "orb-after-test"
    runner.run(_flow("第一步"), handler=lambda i, c, **kw: _done(),
               owner_conversation_id=owner)
    assert runner._ACTIVE_RUNS.get(owner) is None
    cancellation.request_cancel(owner)              # nothing listening, nothing raised


def test_cancel_listeners_are_told_even_for_an_unregistered_task():
    heard = []
    remove = cancellation.on_cancel(heard.append)
    try:
        cancellation.request_cancel("never-started-task")
        cancellation.revoke_publish("never-started-publish")
    finally:
        remove()
    assert heard == ["never-started-task", "never-started-publish"]
