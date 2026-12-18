"""Repeating reminders as people say them, booked in full.

Each of these was booked as LESS than asked, without a word (2026-11-09): 「每週一三五早上
八點提醒我運動」 for Mondays only, 「平日早上七點叫我起床」 once, 「每天早上八點和晚上八點提醒我
吃藥」 at 08:00 only, 「每年3月5日提醒我老婆生日」 once, 「每週一三點提醒我開會」 on Mondays and
Wednesdays at 09:00, 「每天三點提醒我喝水」 at 03:00 every night.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.agent import routine_intent as ri
from app.routines import reminders, store


@pytest.mark.parametrize("text,kind,days,clock,times,title", [
    ("每週一三五早上八點提醒我運動", "create_weekly", [0, 2, 4], "08:00", [], "運動"),
    ("每週一、三、五晚上七點提醒我運動", "create_weekly", [0, 2, 4], "19:00", [], "運動"),
    ("每週一到五早上七點叫我起床", "create_weekly", [0, 1, 2, 3, 4], "07:00", [], "起床"),
    ("平日早上七點叫我起床", "create_weekly", [0, 1, 2, 3, 4], "07:00", [], "起床"),
    ("工作日早上七點叫我起床", "create_weekly", [0, 1, 2, 3, 4], "07:00", [], "起床"),
    ("每個週末早上九點提醒我澆花", "create_weekly", [5, 6], "09:00", [], "澆花"),
    ("每週六日早上九點提醒我澆花", "create_weekly", [5, 6], "09:00", [], "澆花"),
    ("每週一三點提醒我開會", "create_weekly", [0], "15:00", [], "開會"),
    ("每天早上八點和晚上八點提醒我吃藥", "create_daily", None, "08:00", ["08:00", "20:00"], "吃藥"),
    ("每天三點提醒我喝水", "create_daily", None, "15:00", [], "喝水"),
    ("每天五點叫我起床", "create_daily", None, "05:00", [], "起床"),
    ("每天凌晨三點提醒我", "create_daily", None, "03:00", [], None),
    ("每天下午2-4點提醒我站起來", "create_daily", None, "14:00", [], "站起來"),
])
def test_what_was_said_is_what_is_booked(text, kind, days, clock, times, title):
    c = ri.classify(text)
    assert c["kind"] == kind and c["time_local"] == clock and (c.get("times_local") or []) == times
    if days is not None:
        assert c["weekdays"] == days
    if title:
        assert c["title"] == title


def test_a_year_and_the_last_day_of_the_month():
    y = ri.classify("每年3月5日提醒我老婆生日")
    assert (y["kind"], y["month"], y["day"], y["title"]) == ("create_yearly", 3, 5, "老婆生日")
    m = ri.classify("每月最後一天提醒我對帳")
    assert (m["kind"], m["day_of_month"]) == ("create_monthly", 31)


def test_a_yearly_reminder_comes_round_every_year_and_on_a_leap_day():
    after = datetime(2026, 11, 9, 12, tzinfo=timezone.utc)
    nxt = store.next_run_for(store.YEARLY, 305, "09:00", "Asia/Taipei", after=after)
    assert nxt == datetime(2027, 3, 5, 1, 0, tzinfo=timezone.utc)
    leap = store.next_run_for(store.YEARLY, 229, "09:00", "Asia/Taipei", after=after)
    assert (leap.month, leap.day) == (2, 28)                 # 2027 has no 29 February


def test_one_request_makes_one_routine_per_day_and_time_and_is_cancelled_together():
    common = {"title": "運動測試", "instruction": "提醒我：運動測試", "requires_confirmation": False,
              "auto_run_allowed": True}
    made = reminders.store_repeating(ri.classify("每週一三五早上八點提醒我運動測試"), common)
    assert sorted(m["schedule_day"] for m in made) == [0, 2, 4]
    gone = store.disable_latest()
    assert gone["count"] == 3                                 # 「把剛剛那個提醒取消」 stops all three
    assert not [r for r in store.list_routines() if r["title"] == "運動測試"]


def test_the_models_tool_books_the_same_way():
    r = reminders.book("吃藥測試", "每天早上八點和晚上八點")
    assert r["ok"] and sorted(m["time_local"] for m in r["routines"]) == ["08:00", "20:00"]
    store.disable_matching("吃藥測試")
