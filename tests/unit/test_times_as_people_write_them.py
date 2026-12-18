"""Times as people type them: a period before a colon clock, a range, a 民國 date.

All found 2026-11-09 by putting written times to the parser:
- 「晚上8:30」 → 08:30 and 「下午2:00」 → 02:00 (the colon clock ignored the period word), so
  「每天晚上8:30提醒我吃藥」 would ring in the morning;
- 「下午2-4點」 → 04:00, 「早上9-11點」 → 11:00 (the clock reader took the number next to 點);
- 「115/12/1 15:00」 → TOMORROW 15:00 (the 民國 date was not read and the bare clock took over).
"""

from __future__ import annotations

from datetime import datetime

import pytest

from app.agent import one_off_time, routine_intent
from app.routines import calendar_events as ce

NOW = datetime(2026, 11, 9, 19, 30, tzinfo=one_off_time._tz(one_off_time.DEFAULT_TZ))


@pytest.mark.parametrize("text,clock", [
    ("下午2:00", "14:00"), ("晚上8:30", "20:30"), ("上午10:30", "10:30"), ("下午14:00", "14:00"),
    ("晚上12:30", "00:30"), ("凌晨1:00", "01:00"), ("中午12:30", "12:30"), ("15:30", "15:30"),
    ("每天晚上8:30提醒我吃藥", "20:30"),
])
def test_the_period_counts_before_a_colon_clock(text, clock):
    assert routine_intent.extract_time(text) == clock


@pytest.mark.parametrize("text,hour", [
    ("下午2-4點", 14), ("下午2~4點", 14), ("早上9-11點", 9), ("明天下午2-4點開會", 14), ("下午2:00-4:00", 14),
    ("下午2到4點", 14), ("下午兩點到四點", 14),
])
def test_a_range_starts_at_its_first_time(text, hour):
    assert ce.parse_when(text, now=NOW)["at"].hour == hour


@pytest.mark.parametrize("text", ["115/12/1 15:00", "民國115/12/1 15:00", "115-12-1 15:00", "2026/12/1 15:00",
                                  "民國115年12月1日下午三點"])
def test_a_roc_or_western_date_keeps_its_day(text):
    at = ce.parse_when(text, now=NOW)["at"]
    assert (at.year, at.month, at.day, at.hour) == (2026, 12, 1, 15)


def test_a_date_that_cannot_be_read_is_said_not_moved_to_tomorrow():
    assert ce.parse_when("1/2/3 15:00", now=NOW).get("error") == "time_not_understood"
    assert ce.parse_when("下午三點", now=NOW)["at"].day == 10        # a bare clock is still the next one


@pytest.mark.parametrize("text,minutes", [
    ("一個半小時後", 90), ("1.5小時後", 90), ("兩個半鐘頭後", 150), ("半個小時後", 30), ("半小時後", 30),
    ("90分鐘後", 90), ("兩個小時後", 120), ("大概十分鐘", 10),
])
def test_a_relative_amount_is_counted_whole(text, minutes):
    """「一個半小時後」 was 30 minutes and 「1.5小時後」 five hours."""
    at = ce.parse_when(text, now=NOW)["at"]
    assert (at - NOW).total_seconds() == minutes * 60


@pytest.mark.parametrize("text,ymd", [
    ("月底下午三點", (2026, 11, 30)), ("下個月底", (2026, 12, 31)), ("下個月月底", (2026, 12, 31)),
    ("本月底", (2026, 11, 30)), ("月初早上九點", (2026, 12, 1)), ("下個月初", (2026, 12, 1)),
    ("月中", (2026, 11, 15)), ("年底", (2026, 12, 31)), ("下下個月底", (2027, 1, 31)),
])
def test_month_end_start_and_middle_are_days(text, ymd):
    """「月底下午三點」 was booked for tomorrow."""
    at = ce.parse_when(text, now=NOW)["at"]
    assert (at.year, at.month, at.day) == ymd


@pytest.mark.parametrize("text,title", [
    ("一個半小時後提醒我關火", "關火"), ("月底下午三點提醒我繳房租", "繳房租"), ("明天晚上8:30提醒我吃藥", "吃藥"),
    ("1.5小時後提醒我拿衣服", "拿衣服"), ("民國115年12月1日下午三點提醒我繳稅", "繳稅"), ("115/12/1 15:00提醒我繳稅", "繳稅"),
    ("提醒我明天下午三點交報告", "交報告"), ("明天下午三點開會，提早 30 分鐘提醒我", "開會"), ("每天早上八點提醒我看天氣", "看天氣"),
])
def test_the_reminder_is_named_by_what_follows_remind_me(text, title):
    """「一個半小時後提醒我關火」 was named 「一個提醒我關火」 and read out like that."""
    assert routine_intent._title_from_text(text) == title
