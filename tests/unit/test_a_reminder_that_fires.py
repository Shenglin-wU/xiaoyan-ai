"""What a live machine showed that no offline test had.

Booking 「兩分鐘後提醒我喝水」 once left eight rows in the store. A fired routine runs
its own instruction back through the same agent path, that instruction still read
like a scheduling request, and a retired one-off no longer blocks a duplicate — so
each firing bred the next.

The reminder did arrive (「收到！該喝口水囉」) and was still recorded as merely
attempted: the envelope reports progress.DONE, which is 「已完成」, and the check
compared it against an English word list. So last_run_at was never set, and
_speak_result — the part that makes a morning briefing actually reach the user —
had never run for any routine.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.agent import progress, router
from app.routines import store
from app.runtime import proactive


def test_a_finished_turn_counts_as_finished():
    assert proactive._is_done({"status": progress.DONE}) is True
    assert proactive._is_done({"status": "done"}) is True
    assert proactive._is_done({"status": progress.PARTIAL}) is False


def test_a_fired_reminder_cannot_book_another_one():
    # The scheduler marks the turn explicitly. A conversation-id prefix was tried
    # first and was too loose: an ordinary conversation named routine-something
    # matched it, and two existing tests stopped being able to create a routine.
    token = proactive._EXECUTING_ROUTINE.set(True)
    try:
        assert router._resolve_routine_command("c-any", "兩分鐘後提醒我喝水") is None
        assert router._resolve_routine_command("c-any", "每天早上八點跟我說天氣") is None
    finally:
        proactive._EXECUTING_ROUTINE.reset(token)
    assert proactive.executing_routine() is False


def test_an_ordinary_conversation_still_books_one():
    booked = router._resolve_routine_command("c-normal", "明天早上九點提醒我看謄本")
    assert booked is not None
    assert booked["meta"]["reason"] == "one_off_created"


def test_the_stored_instruction_is_the_task_not_the_scheduling_sentence():
    booked = router._resolve_routine_command("c-task", "後天下午三點提醒我繳稅")
    assert booked["meta"]["routine"]["instruction"] == "提醒我：繳稅"


def test_one_firing_leaves_one_row():
    run_at = datetime.now(timezone.utc) + timedelta(minutes=1)
    store.create_once(title="喝水", instruction="提醒我：喝水", run_at=run_at)
    seen: list[str] = []

    def handler(message, conversation_id):
        seen.append(conversation_id)
        return {"status": progress.DONE, "friendly_message": "該喝口水囉"}

    after = datetime.now(timezone.utc) + timedelta(minutes=2)
    proactive.tick(handler, now=after)
    proactive.tick(handler, now=after + timedelta(days=1))

    # One firing, one row: on the live machine this became eight.
    drinks = [r for r in store.list_routines(include_disabled=True) if r["title"] == "喝水"]
    assert len(drinks) == 1, [r["title"] for r in drinks]
    assert drinks[0]["enabled"] is False
    assert drinks[0]["last_run_at"] is not None    # completed, not merely attempted
    # A reminder is said directly (proactive._reminder_text): the model is not asked
    # again, so it cannot book it a second time - the old 8-rows bug at its root.
    mine = proactive.ROUTINE_CONVERSATION_PREFIX + str(drinks[0]["id"])
    assert mine not in seen, seen
