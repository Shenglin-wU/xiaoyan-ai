"""「記住我平常都用 Excel 不用 Word」 -> 「我沒有找到符合的例行任務；它沒有被改動。」

Found on the live path. 記住 is a routine CREATE cue and 不用 is a routine STOP cue,
so a thing to remember was read as a routine to switch off. The 不用 was part of the
CONTENT — it is how you say what you do not use — not a command about a routine.

The fact was stored anyway, because capture runs before routing; only the reply was
wrong. Which is its own kind of bad: it did the right thing and reported the wrong
one.
"""

from __future__ import annotations

import pytest

from app.agent import routine_intent


@pytest.mark.parametrize("message", [
    "記住我平常都用 Excel 不用 Word",
    "記住我不吃辣",
    "幫我記住這個案子不用追了",
    "記住我不要接陌生電話",
])
def test_a_remember_request_is_not_a_routine_command(message):
    assert routine_intent.classify(message)["kind"] is None, message


@pytest.mark.parametrize("message", [
    "那個吃藥的提醒不用做了",
    "晨報不用做了",
    "取消每天的整理收件匣",
    # Still a cancellation: it opens with 記住 but names a routine, so the 不用 is
    # about that routine rather than about what to remember.
    "記住的那個任務不用做了",
])
def test_cancelling_a_routine_still_works(message):
    assert routine_intent.classify(message)["kind"] == "disable", message


def test_booking_one_still_works():
    assert routine_intent.classify("每天九點提醒我吃藥")["kind"] == "create_daily"
    assert routine_intent.classify("每週一提醒我開會")["kind"] == "create_weekly"


def test_the_test_is_where_the_message_starts():
    """A remember verb buried in the middle is not what the message is asking for."""
    assert routine_intent._opens_with_a_remember_request("記住我不吃辣") is True
    assert routine_intent._opens_with_a_remember_request("幫我記住我不吃辣") is True
    assert routine_intent._opens_with_a_remember_request(
        "那個每天要我記住喝水的提醒不用做了") is False
