"""Saying 「明天九點」 once is not asking for something every day.

「幫我排一個明天早上九點的提醒」 was answered 「記住了。每天 09:00 我會直接執行：排一個
明天的提醒。」 — a recurring job the user never asked for, whose instruction was the
request itself. The create cue list contains the bare word 提醒, so any sentence
mentioning one became a daily routine.

Declining used to be the honest outcome, because nothing could schedule a single
future reminder. Now something can (see test_a_reminder_for_one_moment), so these
sentences are booked as one-offs. The invariant this file protects is unchanged and
is the one that matters: a moment named once must never become a standing order.
"""

from __future__ import annotations

from app.agent import routine_intent
from app.agent.skills import routine_reminder


def test_a_single_moment_is_never_a_daily_job():
    for text in ("幫我排一個明天早上九點的提醒", "明天下午三點提醒我開會",
                 "後天提醒我繳費", "8 月 30 日提醒我回診"):
        assert routine_intent.names_a_one_off_time(text), text
        assert routine_intent.classify(text)["kind"] == "create_once", text


def test_a_moment_with_no_time_in_it_is_still_declined():
    # 待會 names no amount and no clock. Guessing ten minutes would be inventing the
    # user's intent, and a reminder at the wrong time is worse than a question.
    decision = routine_intent.classify("待會提醒我倒垃圾")
    assert decision["kind"] is None
    assert decision["reason"] == "vague_time"
    # It stays OURS to answer, though. Handing it to the model produced
    # 「沒問題，待會提醒你倒垃圾」 with no reminder behind it, seen on a live machine.
    assert routine_reminder._eligible("待會提醒我倒垃圾") is True


def test_a_real_routine_is_still_created():
    for text in ("每天9點提醒我吃藥", "每天早上幫我整理收件匣"):
        assert routine_intent.classify(text)["kind"] == "create_daily", text
    # A weekly request is a routine too, and keeps its own period: booking it as
    # daily is what made 「每週一提醒我交報表」 arrive every morning.
    assert routine_intent.classify("每週一提醒我交報表")["kind"] == "create_weekly"


def test_an_explicit_repeat_beats_a_date_word():
    """「從明天開始每天…」 names a start date AND a recurrence; it is a routine."""
    decision = routine_intent.classify("從明天開始每天早上提醒我量血壓")
    assert decision["kind"] == "create_daily"


def test_a_written_date_is_a_date_however_it_is_punctuated():
    """Found by review: only the 月/日 form was recognised, so 2026/8/24 and
    2026-08-24 were still booked as daily jobs."""
    for text in ("2026/8/24 提醒我開會", "2026-08-24 提醒我回診", "8/24 提醒我繳費"):
        assert routine_intent.names_a_one_off_time(text), text
        assert routine_intent.classify(text)["kind"] != "create_daily", text


def test_a_time_of_day_is_not_a_date():
    """每天早上7:30 must stay a routine — the slash rule must not catch a clock."""
    assert routine_intent.classify("每天早上7:30提醒我出門")["kind"] == "create_daily"
