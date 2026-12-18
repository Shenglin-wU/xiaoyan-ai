"""The chat's way into standing social assignments (Phase 3, 2026-12-09).

「每天幫我的 Facebook 粉絲專頁發布一篇…」 said in the chat used to be read by the routine
reader and booked as an ordinary routine: a second system beside the assignment engine,
with no account check, no scope, no record of what was authorised and no verification of
what went out. A long-running social hand-over now has ONE home - app/assignments - whoever
hears it: this route for the chat, the same commands for the assignments page.

  * the sentence is read by app/assignments/intent, carried out by commands (never the
    simulated kind: what the chat makes acts on the visible screen, and only once its
    destination is bound);
  * a question 小言 asks here - the missing Page or subject, the ONE authorisation, a
    permanent stop - is answered by the owner's very next message in THIS conversation,
    while that question is still the last thing 小言 said, within ASK_VALID_S. Any other
    message drops it: a 「好」 said later, or to something else, authorises nothing;
  * pausing, resuming, changing, stopping and asking how it goes are taken here only when
    the sentence names an assignment that exists (or says 「長期任務」) - a bare 「暫停」
    is still the music's.

Nothing here publishes. It starts nothing in a browser and asks no model.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Optional

from app.assignments import commands, intent, store

logger = logging.getLogger(__name__)

ASK_VALID_S = 300
DETAILS_ROUNDS = 2
_PENDING: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()
_YES = ("確定", "授權", "同意", "核准", "好授權", "可以發", "就這樣發")
_NO = ("先不要", "不授權", "不同意", "再想想", "不要發")
_MANAGES = ("pause", "resume", "stop", "approve", "revoke", "modify", "status", "bind", "unbind")


def forget_all() -> None:
    with _LOCK:
        _PENDING.clear()


def waiting(conversation_id: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        p = _PENDING.get(conversation_id or "")
        return dict(p) if p else None


def _ask(conversation_id: str, kind: str, parsed: dict, question: str, **more: Any) -> None:
    with _LOCK:
        _PENDING[conversation_id or ""] = {"kind": kind, "parsed": parsed, "question": question,
                                           "asked_at": time.time(), **more}


def _take(conversation_id: str) -> Optional[dict[str, Any]]:
    """The question waiting in this conversation - handed out once. Whatever the owner says
    next either answers it or drops it."""
    with _LOCK:
        return _PENDING.pop(conversation_id or "", None)


def _still_the_last_thing_said(conversation_id: str, question: str) -> bool:
    """Is that question still 小言's last message here? Something else said in between -
    another answer, another question - and a yes is no longer a yes to it."""
    try:
        from app.db import database

        rows = list(database.recent_messages(conversation_id, limit=3) or [])
    except Exception:  # noqa: BLE001 - not known: the yes does not count
        return False
    if rows and rows[-1].get("role") == "user":       # this turn's own message, saved first
        rows.pop()
    last = rows[-1] if rows else None
    return bool(last and last.get("role") == "assistant"
                and str(last.get("content") or "").strip() == str(question or "").strip())


def _reply(conversation_id: str, message: str, text: str, reason: str, *, save_user: bool = True,
           assignment: Optional[dict] = None) -> dict:
    from app.agent import progress, router

    if save_user:
        router._save_message(conversation_id, "user", message)
    router._save_message(conversation_id, "assistant", text)
    meta: dict[str, Any] = {"reason": reason, "tool_loop": False}
    if assignment:
        meta["assignment_id"] = assignment.get("id")
    return router._with_conv({"status": progress.DONE, "friendly_message": text, "steps": [],
                              "confirmation": None, "context_update": {}, "meta": meta}, conversation_id)


def _names_an_assignment(text: str) -> bool:
    if "長期任務" in text:
        return True
    for a in store.all_assignments():
        if a.get("status") == store.STOPPED:
            continue
        for name in (a.get("title"), (a.get("spec") or {}).get("account")):
            if name and str(name) in text:
                return True
    return False


def _claims(parsed: dict, text: str) -> bool:
    action = parsed.get("action") or ""
    if action == "create":
        return True
    return action in _MANAGES and _names_an_assignment(text)


def _carry(parsed: dict, message: str, conversation_id: str, *, save_user: bool = True, rounds: int = 0) -> dict:
    out = commands.apply(parsed, confirm=False, simulate=False)
    action = parsed.get("action") or ""
    text = str(out.get("message") or "")
    if out.get("needs_details"):
        if rounds < DETAILS_ROUNDS:
            _ask(conversation_id, "details", parsed, text, rounds=rounds + 1)
        return _reply(conversation_id, message, text, "assignment_needs_details", save_user=save_user)
    if out.get("needs_confirmation"):
        _ask(conversation_id, "confirm", parsed, text)
        return _reply(conversation_id, message, text,
                      "assignment_authorization_asked" if action == "create" else "assignment_confirmation_asked",
                      save_user=save_user)
    reason = {"create": "assignment_created", "status": "assignment_status"}.get(action, "assignment_changed")
    return _reply(conversation_id, message, text, reason if out.get("ok") else "assignment_not_changed",
                  save_user=save_user, assignment=out.get("assignment"))


def _answer(pending: dict, message: str, conversation_id: str) -> Optional[dict]:
    """The owner's next message, against the question that was waiting. None = it was not an
    answer to it (the question is gone; the message is read as itself)."""
    if time.time() - float(pending.get("asked_at") or 0) > ASK_VALID_S:
        return None
    if not _still_the_last_thing_said(conversation_id, pending.get("question") or ""):
        return None
    from app.agent import confirmation_resolver

    parsed = pending["parsed"]
    if pending["kind"] == "confirm":
        said = confirmation_resolver.short_answer(message, yes=_YES, no=_NO)
        if said == "yes":
            out = commands.apply(parsed, confirm=True, simulate=False)
            a = out.get("assignment") or {}
            if a.get("id"):
                # What was asked and that it was answered, kept with the assignment.
                store.note(a["id"], "approval", ("你回答「好」：" + str(pending.get("question") or ""))[:300])
            action = parsed.get("action") or ""
            reason = ("assignment_not_changed" if not out.get("ok") else
                      "assignment_created" if action == "create" else "assignment_changed")
            return _reply(conversation_id, message, str(out.get("message") or ""), reason, assignment=a)
        if said == "no":
            what = {"create": "沒有建立，也沒有授權", "bind": "沒有綁定"}.get(parsed.get("action") or "", "沒有變更")
            return _reply(conversation_id, message, f"好，{what}。", "assignment_declined")
        return None
    if pending["kind"] == "details":
        fresh = intent.parse(message)
        if fresh.get("action"):
            return None                               # a command of its own: read as itself
        if len(message) > 80 or any(q in message for q in ("?", "？", "嗎")):
            return None
        joined = str(parsed.get("text") or "").rstrip("。.！! ") + "，" + message.strip()
        again = intent.create_for(joined, platform=str(parsed.get("platform") or ""))
        return _carry(again, message, conversation_id, rounds=int(pending.get("rounds") or 1))
    return None


def resolve(message: str, conversation_id: str, *, fixed_ok: bool = True) -> Optional[dict]:
    """The chat turn, when it is about a standing assignment; None otherwise."""
    try:
        from app.runtime import proactive

        if proactive.executing_routine():
            return None                               # a booked run sets nothing up
    except Exception:  # noqa: BLE001
        pass
    text = (message or "").strip()
    if not text:
        return None
    pending = _take(conversation_id)
    if pending is not None:
        answered = _answer(pending, text, conversation_id)
        if answered is not None:
            return answered
    parsed = intent.parse(text)
    if not _claims(parsed, text):
        return None
    if not fixed_ok:
        # `fixed_ok` is also false for 「a short reply right after 小言 asked something」. A
        # sentence that hands an account over, or names an assignment, is not such a reply;
        # one that asks for a second thing as well still goes to the model.
        from app.agent import claim_gate

        if not claim_gate.may_claim(text):
            return None
    return _carry(parsed, text, conversation_id)


def hand_over(conversation_id: str, message: str, platform: str, *, save_user: bool = False) -> Optional[dict]:
    """From the routine reader: a REPEATING job that posts to a social platform is a standing
    assignment, not a routine. `platform` is where it posts (said now or a moment ago)."""
    text = (message or "").strip()
    if not text or not platform:
        return None
    return _carry(intent.create_for(text, platform=platform), text, conversation_id, save_user=save_user)
