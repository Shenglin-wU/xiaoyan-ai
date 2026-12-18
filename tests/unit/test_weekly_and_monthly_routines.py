"""「每週一提醒我開會」 fired every day.

Found while wiring flow scheduling. The classifier had one recurring shape —
daily — so 「每週一」 and 「每個月一號」 fell into it: a once-a-week request became a
standing 09:00 job firing seven times as often as it was asked for, a monthly one
thirty times, and the title came out mangled as 「每提醒我開會」 because the period
word was half-stripped.

This is the same defect the code already documented for one-off times ("a standing
order the user never asked for, firing every afternoon forever"); the weekly and
monthly cases were simply missed. Both say their period out loud, so both can be
read — and advancing them by a DAY after each firing was the other half of the bug.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agent import routine_intent
from app.routines import store

TZ = timezone(timedelta(hours=8))
SATURDAY_NOON = datetime(2026, 9, 5, 12, 0, tzinfo=TZ)


# ------------------------------------------------------------------ reading it

@pytest.mark.parametrize("message, kind, day, at, title", [
    ("每週一提醒我開會", "create_weekly", 0, "09:00", "開會"),
    ("每周五下午三點提醒我交報表", "create_weekly", 4, "15:00", "交報表"),
    ("每星期日晚上八點提醒我打給媽媽", "create_weekly", 6, "20:00", "打給媽媽"),
    ("每個月一號提醒我繳房租", "create_monthly", 1, "09:00", "繳房租"),
    ("每月15號提醒我對帳", "create_monthly", 15, "09:00", "對帳"),
])
def test_a_period_that_is_said_out_loud_is_read(message, kind, day, at, title):
    d = routine_intent.classify(message)
    assert d["kind"] == kind
    assert d.get("weekday", d.get("day_of_month")) == day
    assert d["time_local"] == at
    assert d["title"] == title, "the period word must come off the title, not half of it"


def test_daily_and_one_off_are_unchanged():
    assert routine_intent.classify("每天九點提醒我吃藥")["kind"] == "create_daily"
    assert routine_intent.classify("下週一提醒我開會")["kind"] == "create_once"


def test_a_daily_habit_is_still_not_a_routine():
    """每天跑步三公里 names a repeat and an activity, but asks 小言 for nothing."""
    assert routine_intent.classify("每天跑步三公里")["kind"] is None


# ------------------------------------------------------------------ when it fires

@pytest.mark.parametrize("weekday, expected", [
    (0, "2026-09-07"),   # Monday, two days on
    (5, "2026-09-12"),   # Saturday: today's 09:00 has passed, so next week
    (6, "2026-09-06"),   # Sunday, tomorrow
])
def test_a_weekly_routine_lands_on_that_weekday(weekday, expected):
    at = store._next_weekly_at(weekday, "09:00", "Asia/Taipei", after=SATURDAY_NOON)
    assert at.astimezone(TZ).strftime("%Y-%m-%d") == expected


def test_a_monthly_routine_lands_on_that_day():
    at = store._next_monthly_at(1, "09:00", "Asia/Taipei", after=SATURDAY_NOON)
    assert at.astimezone(TZ).strftime("%Y-%m-%d") == "2026-10-01"


def test_a_short_month_uses_its_last_day_rather_than_slipping_a_month():
    """The 31st in February is the 28th, not the 3rd of March: monthly stays monthly."""
    after = datetime(2027, 1, 31, 12, 0, tzinfo=TZ)
    at = store._next_monthly_at(31, "09:00", "Asia/Taipei", after=after)
    assert at.astimezone(TZ).strftime("%Y-%m-%d") == "2027-02-28"


# ------------------------------------------------------------------ after it fires

def _utc(value: str) -> datetime:
    """next_run_at comes back as a naive UTC string; make it explicit."""
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def test_a_weekly_routine_advances_by_a_week_not_a_day():
    """The half of the bug that survived booking: both firing paths advanced daily."""
    r = store.create_weekly(weekday=0, title="週會", instruction="每週一提醒我開會",
                            time_local="09:00")
    first = _utc(r["next_run_at"])
    after = store.advance_next_run(r["id"], after=first + timedelta(minutes=1))
    moved = _utc(after["next_run_at"]) - first
    assert moved == timedelta(days=7)
    assert after["schedule_type"] == "weekly"


def test_a_monthly_routine_advances_by_a_month():
    r = store.create_monthly(day_of_month=1, title="房租", instruction="每個月一號提醒我繳房租")
    first = _utc(r["next_run_at"])
    after = store.advance_next_run(r["id"], after=first + timedelta(minutes=1))
    second = _utc(after["next_run_at"])
    assert 27 <= (second - first).days <= 32
    assert second.astimezone(TZ).day == 1


def test_a_daily_routine_still_advances_by_a_day():
    r = store.create_daily(title="吃藥", instruction="每天九點提醒我吃藥", time_local="09:00")
    first = _utc(r["next_run_at"])
    after = store.advance_next_run(r["id"], after=first + timedelta(minutes=1))
    assert _utc(after["next_run_at"]) - first == timedelta(days=1)


def test_two_periods_at_the_same_time_are_different_routines():
    """Dedupe keyed on the clock alone would fold 每週一 into 每天."""
    daily = store.create_daily(title="同名", instruction="每天九點做這件事", time_local="09:00")
    weekly = store.create_weekly(weekday=0, title="同名", instruction="每週一九點做這件事",
                                 time_local="09:00")
    assert weekly.get("already_exists") is False
    assert weekly["id"] != daily["id"]


# ------------------------------------------------------------------ what it says

def test_a_weekly_routine_is_never_described_as_daily():
    from app.agent import router

    assert router._routine_when({"schedule_type": "weekly", "schedule_day": 0,
                                 "time_local": "09:00"}) == "每週一 09:00"
    assert router._routine_when({"schedule_type": "monthly", "schedule_day": 15,
                                 "time_local": "09:00"}) == "每月 15 號 09:00"
    assert router._routine_when({"schedule_type": "daily",
                                 "time_local": "09:00"}) == "每天 09:00"


def test_booking_one_says_which_days_it_is_not():
    from app.agent import router

    env = router._resolve_routine_command("conv-weekly", "每週一早上九點提醒我開會")
    assert env is not None
    assert "每週一" in env["friendly_message"]
    assert "不是每天" in env["friendly_message"]
    assert env["meta"]["routine"]["schedule_type"] == "weekly"
