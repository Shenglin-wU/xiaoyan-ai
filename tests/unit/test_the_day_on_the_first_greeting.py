"""The first greeting of the day is answered with the day - facts only, once."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.agent import daily_brief

TZ = timezone(timedelta(hours=8))
MORNING = datetime(2026, 10, 5, 8, 10, tzinfo=TZ)


def _store(**values):
    data = dict(values)
    return data, (lambda k, d: data.get(k, d)), (lambda k, v: data.__setitem__(k, v))


def test_weather_and_reminders_are_said_once_a_day():
    data, get, put = _store(user_default_region="桃園市楊梅區")
    said = daily_brief.brief("早安", now=MORNING, get_setting=get, set_setting=put,
                             weather=lambda r: f"{r}今天（10/5）：陣雨，21–27°C，降雨機率 90%。",
                             reminders=lambda now: ["09:00 開會", "15:00 收衣服"])
    assert said.startswith("早安！") and "楊梅" in said and "90%" in said
    assert "2 個提醒" in said and "09:00 開會" in said
    again = daily_brief.brief("早安", now=MORNING.replace(hour=9), get_setting=get,
                              set_setting=put, weather=lambda r: "x", reminders=lambda n: ["y"])
    assert again is None


def test_nothing_known_means_the_ordinary_greeting():
    _data, get, put = _store()
    assert daily_brief.brief("早安", now=MORNING, get_setting=get, set_setting=put,
                             weather=lambda r: "never asked", reminders=lambda n: []) is None


def test_not_in_the_afternoon_and_not_for_good_night():
    _data, get, put = _store(user_default_region="台北市")
    kw = dict(get_setting=get, set_setting=put, weather=lambda r: "晴", reminders=lambda n: [])
    assert daily_brief.brief("嗨", now=MORNING.replace(hour=15), **kw) is None
    assert daily_brief.brief("晚安", now=MORNING, **kw) is None


def test_switched_off_in_the_offline_suite_and_wired_in_production():
    from pathlib import Path

    assert not daily_brief.enabled()
    assert "daily_brief.brief(" in Path("app/agent/router.py").read_text(encoding="utf-8")
