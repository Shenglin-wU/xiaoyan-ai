"""「下午三點提醒我打電話給客戶」 booked a DAILY job at 15:00.

A standing order the user never asked for, firing every afternoon forever. The
one-off detector knew about date words — 明天, 後天, 8月30日 — but not a bare time
of day, so a message with a clock and no repeat fell through to the daily branch.

Every phrasing that must stay daily says so out loud (每天/每週), which is what
makes requiring it safe as well as right.

These used to be declined outright, because nothing could schedule a single future
reminder. Now they are booked as one-offs that retire after firing (see
test_a_reminder_for_one_moment). The invariant here is unchanged: a moment named
once must never become a standing order.
"""

from __future__ import annotations

import pytest

from app.agent import routine_intent


@pytest.mark.parametrize("message", [
    "下午三點提醒我打電話給客戶",
    "三點提醒我開會",
    "15:30 提醒我出門",
])
def test_a_time_with_no_repeat_is_one_moment(message):
    decision = routine_intent.classify(message)
    assert decision["kind"] == "create_once", message
    assert decision["run_at"] is not None, message


@pytest.mark.parametrize("message,kind,hhmm", [
    ("每天早上八點跟我說天氣", "create_daily", "08:00"),
    ("每天9點提醒我吃藥", "create_daily", "09:00"),
    # This one used to expect create_daily, which WAS the bug: a once-a-week
    # request booked as a standing daily job fires seven times as often as it
    # was asked for. It is a routine either way - that is what this test is
    # about - but it is a weekly one.
    ("每週一提醒我交報表", "create_weekly", "09:00"),
    ("從明天開始每天早上提醒我量血壓", "create_daily", "09:00"),
])
def test_an_explicit_repeat_is_still_a_routine(message, kind, hhmm):
    decision = routine_intent.classify(message)
    assert decision["kind"] == kind, message
    assert decision["time_local"] == hhmm


@pytest.mark.parametrize("message", ["明天提醒我繳費", "後天提醒我回診"])
def test_date_words_are_still_one_offs(message):
    assert routine_intent.classify(message)["kind"] == "create_once"


def test_a_moment_it_cannot_place_is_still_declined():
    """待會 names no amount and no clock. A reminder at a guessed time is worse than
    a question, so this one stays declined - with a reason that says which it is."""
    decision = routine_intent.classify("待會提醒我倒垃圾")
    assert decision["kind"] is None
    assert decision["reason"] == "vague_time"


def test_a_clock_time_is_detected_where_extract_time_cannot_help():
    """extract_time returns 09:00 for a message with no time at all — a sensible
    default for a routine and useless as a test of whether one was written."""
    assert routine_intent.names_a_clock_time("下午三點提醒我") is True
    assert routine_intent.names_a_clock_time("幫我整理收件匣") is False
    assert routine_intent.extract_time("幫我整理收件匣") == "09:00"
