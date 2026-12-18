"""「三天後提醒我回王先生」 was booked as a DAILY 09:00 routine.

The archetypal follow-up in this owner's work, and it became a standing order that
would have fired every morning until switched off — with the title 「三天後提醒我回王
先生」, which still says 三天後 on the day it actually goes off.

The code already knows this is wrong; it says so itself:

    A time with no repeat named is ONE moment. 「下午三點提醒我打電話給客戶」 was
    booked as a DAILY job at 15:00 — a standing order the user never asked for,
    firing every afternoon forever.

Only 分鐘 and 小時 counted as a relative time, so 三天後 / 兩週後 / 兩個月後 fell past the
one-off branch into the daily one. A span is a calendar-day offset rather than exact
arithmetic on purpose: 「三天後提醒我」 means that day at a sensible hour, and whatever
clock was named still wins.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agent import one_off_time, routine_intent

TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 9, 6, 11, 0, tzinfo=TZ)   # a Sunday


def _at(message: str) -> datetime | None:
    return one_off_time.resolve(message, now=NOW)["at"]


@pytest.mark.parametrize("message, expected", [
    ("三天後提醒我回王先生", "2026-09-09 09:00"),
    ("10天後提醒我繳費", "2026-09-16 09:00"),
    ("兩週後提醒我追約", "2026-09-20 09:00"),
    ("兩個月後提醒我對帳", "2026-11-06 09:00"),
])
def test_a_span_lands_on_that_day_at_a_sensible_hour(message, expected):
    assert _at(message).strftime("%Y-%m-%d %H:%M") == expected


def test_a_named_clock_still_wins_over_the_default_hour():
    assert _at("三天後下午三點提醒我回王先生").strftime("%Y-%m-%d %H:%M") == "2026-09-09 15:00"


def test_a_month_span_keeps_the_day_or_takes_the_last_one():
    end_of_month = datetime(2026, 1, 31, 11, 0, tzinfo=TZ)
    at = one_off_time.resolve("一個月後提醒我對帳", now=end_of_month)["at"]
    assert at.strftime("%Y-%m-%d") == "2026-02-28", "February has no 31st"


@pytest.mark.parametrize("message", [
    "三天後提醒我回王先生", "兩週後提醒我追約", "兩個月後提醒我對帳", "10天後提醒我繳費",
])
def test_a_follow_up_is_booked_once_not_every_day(message):
    assert routine_intent.classify(message)["kind"] == "create_once", message


@pytest.mark.parametrize("message, kind", [
    ("每天九點提醒我吃藥", "create_daily"),
    ("每週一提醒我開會", "create_weekly"),
    ("每個月一號提醒我繳房租", "create_monthly"),
    ("明天下午三點提醒我看謄本", "create_once"),
    ("五分鐘後提醒我喝水", "create_once"),
])
def test_everything_else_is_unchanged(message, kind):
    assert routine_intent.classify(message)["kind"] == kind, message


@pytest.mark.parametrize("message, title", [
    ("三天後提醒我回王先生", "回王先生"),
    ("兩週後提醒我追約", "追約"),
    ("10天後提醒我繳費", "繳費"),
])
def test_the_span_comes_off_the_title(message, title):
    """A reminder titled 「三天後提醒我回王先生」 still says 三天後 on the day it fires."""
    assert routine_intent.classify(message)["title"] == title


def test_one_place_knows_what_a_span_is():
    """routine_intent had its own idea of a relative time; now it asks."""
    assert one_off_time.names_a_span("三天後提醒我") is True
    assert one_off_time.names_a_span("每天提醒我") is False
    assert routine_intent.names_a_relative_time("三天後提醒我") is True


@pytest.mark.parametrize("message", [
    "大概十分鐘後提醒我",
    "十分鐘左右提醒我",
    "大概十分鐘提醒我",
    "約半小時後提醒我",
    "差不多兩小時提醒我",
])
def test_an_approximate_duration_still_names_a_moment(message):
    """「大概十分鐘」 and 「十分鐘左右」 resolved to nothing, so 小言 asked how
    long about an answer that had just said how long."""
    assert _at(message) is not None, message
    assert routine_intent.classify(message)["kind"] == "create_once", message


@pytest.mark.parametrize("message", [
    "十分鐘的影片",
    "三十分鐘的會議紀錄",
])
def test_an_amount_alone_is_not_a_time(message):
    """An approximator in front or a 後/左右 behind is required, or a duration
    mentioned in passing would book a reminder."""
    assert _at(message) is None, message


def test_one_place_knows_what_a_relative_time_is():
    """routine_intent reached into one_off_time._REL_RE, which held one of the two
    patterns — so 「大概十分鐘提醒我」 resolved to a real instant in one module and
    was booked as a DAILY job in the other."""
    assert one_off_time.names_a_relative("大概十分鐘") is True
    assert one_off_time.names_a_relative("五分鐘後") is True
    assert one_off_time.names_a_relative("每天九點") is False
    assert routine_intent.names_a_relative_time("大概十分鐘") is True
