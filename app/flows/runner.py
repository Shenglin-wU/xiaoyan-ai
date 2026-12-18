"""Run a stored flow: the same steps, in order, through the one agent path.

This is NOT a second execution engine, and the difference matters. The runner owns
no tools, no safety decisions, no planning and no retries. It calls
``router.handle_chat`` once per step — the same entry a typed sentence goes through —
and then does one thing: decides whether to take the next step. A branch, a loop or a
condition here would turn it into the plan runner the project forbids, and the reason
that ban exists is that such a thing can only ever do what someone thought of first.

Three rules, all of them about honesty:

* A step that did not finish stops the flow. Carrying on would run later steps
  against a result that is not there, and then report a flow that "ran".
* A step that is waiting for the owner's confirmation pauses the flow and says so.
  The runner never answers a confirmation on the owner's behalf.
* 停 between steps stops the flow, and what already happened is reported as having
  happened.
"""

from __future__ import annotations

import logging
import threading
import uuid
from typing import Any, Callable, Optional

from app.flows import store

logger = logging.getLogger(__name__)

# Distinctive on purpose: this prefix is how a step knows it is inside a flow, and
# 「flow-」 alone collides with any conversation someone names that way — which it did,
# the first time a run was tested from a conversation called flow-live2.
FLOW_CONVERSATION_PREFIX = "xiaoyan-flow-run-"

COMPLETED = "completed"
STOPPED = "stopped"           # a step did not finish
WAITING = "waiting"           # a step is waiting for the owner
CANCELLED = "cancelled"
FAILED = "failed"             # a step raised

ChatHandler = Callable[..., dict]


def _is_done(result: dict[str, Any]) -> bool:
    from app.runtime import proactive

    return proactive._is_done(result)


def _needs_owner(result: dict[str, Any]) -> bool:
    from app.agent import progress

    if result.get("confirmation"):
        return True
    status = str(result.get("status") or "")
    return status in (progress.WAITING_CONFIRMATION, progress.NEEDS_USER_ATTENTION)


def _cancelled(result: dict[str, Any]) -> bool:
    from app.agent import progress

    return str(result.get("status") or "") == progress.CANCELLED


def _summary(result: dict[str, Any]) -> str:
    text = (result.get("speakable_text") or result.get("display_text")
            or result.get("friendly_message") or "")
    return " ".join(str(text).split())[:160]


# owner conversation id -> the runs going on for it right now. A flow's steps run
# in their own conversation, so a 停 on the owner's conversation reached nothing:
# the step kept going and so did the flow. And reading the owner's cancellation
# STATE instead of listening for a cancel meant a stop left over from an earlier
# task (the orb's last turn ended 「cancelled」) stopped a new flow before step 1.
_RUNS_LOCK = threading.Lock()
_ACTIVE_RUNS: dict[str, list[dict[str, Any]]] = {}
_LISTENING = {"registered": False}


def _on_cancel(task_id: str) -> None:
    """A cancel was requested for ``task_id``: if a flow is running for that owner,
    stop it and cancel the step that is running now."""
    with _RUNS_LOCK:
        runs = list(_ACTIVE_RUNS.get(task_id) or [])
        for run_state in runs:
            run_state["stop"].set()
    if not runs:
        return
    from app.agent import cancellation

    for run_state in runs:
        cancellation.request_cancel(run_state["conversation_id"])


def _begin_run(owner_conversation_id: str, conversation_id: str) -> Optional[dict[str, Any]]:
    if not owner_conversation_id:
        return None
    from app.agent import cancellation

    with _RUNS_LOCK:
        if not _LISTENING["registered"]:
            cancellation.on_cancel(_on_cancel)
            _LISTENING["registered"] = True
        run_state = {"conversation_id": conversation_id, "stop": threading.Event()}
        _ACTIVE_RUNS.setdefault(owner_conversation_id, []).append(run_state)
    return run_state


def _end_run(owner_conversation_id: str, run_state: Optional[dict[str, Any]]) -> None:
    if run_state is None:
        return
    with _RUNS_LOCK:
        runs = _ACTIVE_RUNS.get(owner_conversation_id) or []
        if run_state in runs:
            runs.remove(run_state)
        if not runs:
            _ACTIVE_RUNS.pop(owner_conversation_id, None)


def _stop_requested(run_state: Optional[dict[str, Any]]) -> bool:
    """Did the owner press 停 since THIS run started?"""
    return bool(run_state and run_state["stop"].is_set())


def run(flow: dict[str, Any], *, handler: Optional[ChatHandler] = None,
        owner_conversation_id: str = "") -> dict[str, Any]:
    """Execute one flow. Returns an honest report of how far it got.

    ``handler`` defaults to the single formal entry point; it is injectable so the
    linear-execution rules can be tested without a provider.
    """
    if handler is None:
        from app.agent import router

        handler = router.handle_chat

    steps = list(flow.get("steps") or [])
    # One conversation for the whole run: the steps need to see each other's results
    # (step 2 works on what step 1 produced), and none of it belongs in the owner's
    # own chat history.
    conversation_id = FLOW_CONVERSATION_PREFIX + uuid.uuid4().hex[:12]
    done: list[dict[str, Any]] = []
    outcome = COMPLETED
    stopped_at: dict[str, Any] | None = None
    run_state = _begin_run(owner_conversation_id, conversation_id)
    try:
        for index, instruction in enumerate(steps, 1):
            if _stop_requested(run_state):
                outcome = CANCELLED
                break
            try:
                result = handler(instruction, conversation_id)
            except Exception as e:  # noqa: BLE001 - one bad step must not take the app down
                logger.warning("flow %s step %s raised: %s", flow.get("name"), index, e)
                outcome = FAILED
                stopped_at = {"index": index, "instruction": instruction,
                              "summary": "", "error": str(e)[:200]}
                break
            record = {"index": index, "instruction": instruction,
                      "summary": _summary(result), "status": str(result.get("status") or "")}
            if _needs_owner(result):
                outcome = WAITING
                stopped_at = record
                break
            if _cancelled(result) or (_stop_requested(run_state) and not _is_done(result)):
                # Stopped mid-step: the owner's 停 cancelled the step's own conversation.
                outcome = CANCELLED
                stopped_at = record
                break
            if not _is_done(result):
                outcome = STOPPED
                stopped_at = record
                break
            done.append(record)
    finally:
        _end_run(owner_conversation_id, run_state)

    if flow.get("id"):
        store.record_run(int(flow["id"]), outcome)
    return {
        "flow": flow.get("name") or "",
        "outcome": outcome,
        "total_steps": len(steps),
        "completed_steps": done,
        "stopped_at": stopped_at,
        "conversation_id": conversation_id,
    }
