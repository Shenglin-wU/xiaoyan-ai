"""Task control API (開發指令 §6) — stop / status for an in-flight task.

A task id is the conversation id (one in-flight task per conversation). These are
thin wrappers over app.agent.cancellation; the running agent loop polls the token
and stops cleanly, preserving safely-completed progress and never continuing to
publish in the background after the front-end stopped.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.agent import cancellation, interrupt_controller
from app.logging_setup import get_logger

logger = get_logger("app.api.tasks")
api = APIRouter(prefix="/api")


class InterruptRequest(BaseModel):
    text: str
    modality: str = "text"
    confidence: float = 1.0
    # "among_others": the owner's voice, no name said, someone else talking in the room
    # (app/agent/addressed.py). Set only by this computer's microphone.
    heard: str = ""


def _said_to_someone_else(task_id: str, req: InterruptRequest) -> dict | None:
    """A sentence heard among other people's talk while a task runs: before it may stop
    or replace that task, whom was it for? A phone call taken mid-task cancelled the task
    with its first sentence and was then answered aloud. Words that stop something are
    never asked about. Returns the reply that leaves the task alone, or None to go on."""
    from app.agent import addressed, interrupt_intent

    if (req.heard or "").strip().lower() != addressed.AMONG_OTHERS:
        return None
    # Every word interrupt_controller.handle takes as a stop: 停 / 取消 / 算了 by the
    # classifier, 暫停 / 不要動 / 夠了 / 先這樣 by the reading made while a task runs.
    if (interrupt_intent.classify(req.text).get("kind") in (interrupt_intent.CANCEL,
                                                              interrupt_intent.PAUSE)
            or interrupt_intent.stops_work_in_flight(req.text)):
        return None
    from app.agent import confirmation_resolver, router

    left = {"is_interrupt": False, "handled": False, "type": None, "interrupt": None,
            "task_running": True, "needs_followup_turn": False, "not_for_me": True}
    name = router._assistant_name()
    if confirmation_resolver.reply_kind(req.text, "") == confirmation_resolver.YES:
        # A bare 「好」 / 「可以」 while a task runs answers nothing yet - and must not wait
        # in the queue to answer the question the task ends on (it was said BEFORE that
        # question, perhaps to the caller).
        return {**left, "unsure": True, "reply": addressed.unsure_yes_line(req.text, name)}
    try:
        running, age = interrupt_controller._last_user_message(task_id)
        if age > 900:                  # an old message is not what is being worked on
            running = ""
        if not router.said_to_someone_else(req.text, task_id, doing_now=running):
            return None
    except Exception:  # noqa: BLE001 - a reading that fails leaves the interrupt as it was
        return None
    return {**left, "reply": addressed.quiet_line(name)}


@api.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: str) -> dict:
    res = cancellation.request_cancel(task_id)
    logger.info("task cancel requested id=%s found=%s state=%s",
                task_id, res.get("found"), res.get("state"))
    return {"ok": True, "task_id": task_id, "found": res["found"], "state": res["state"]}


@api.post("/tasks/{task_id}/interrupt")
def interrupt_task(task_id: str, req: InterruptRequest) -> dict:
    """High-priority interrupt channel (§1): a 停 / 先不要發 / 是楊梅不是台北 typed or
    spoken WHILE a task runs is handled immediately, never queued behind it.

    cancel / abort_publish / pause take effect now (the running loop polls the
    token and stops). correct / constrain / redirect return needs_followup_turn so
    the caller runs one corrected turn via /api/chat — the goal is preserved."""
    # The newest substantive instruction always wins, regardless of modality.
    # Voice fragment/repeat protection belongs to the capture and transcript
    # layers; blocking takeover here makes a valid spoken command wait behind a
    # stale task and contradicts the single-loop cancellation contract.
    quiet = _said_to_someone_else(task_id, req)
    if quiet is not None:
        logger.info("task interrupt id=%s left alone: said to someone else", task_id)
        return {"ok": True, "task_id": task_id, **quiet}
    intr = interrupt_controller.handle(task_id, req.text, modality=req.modality,
                                       confidence=req.confidence, allow_new_task=True)
    logger.info("task interrupt id=%s handled=%s type=%s followup=%s",
                task_id, intr.get("handled"), intr.get("type"),
                intr.get("needs_followup_turn"))
    return {"ok": True, "task_id": task_id, **intr}


@api.get("/tasks/{task_id}/status")
def task_status(task_id: str) -> dict:
    st = cancellation.status(task_id)
    return {"ok": True, **st}
