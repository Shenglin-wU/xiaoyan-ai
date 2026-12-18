"""Proactive alerts: off unless switched on; an evening look at tomorrow books an
umbrella reminder only when rain is likely, once a day, from facts it has."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.agent import routine_intent
from app.db import database
from app.runtime import proactive_alerts as pa

TZ = timezone(timedelta(hours=8))
EVENING = datetime(2026, 10, 4, 20, 0, tzinfo=TZ)


def _setup(on=True, region="桃園市楊梅區"):
    database.init_db()
    database.set_setting(pa.SETTING, on)
    database.set_setting("user_default_region", region)
    database.set_setting(pa.LAST_RAIN_CHECK, "")


def _run(days, now=EVENING):
    booked, said = [], []
    out = pa.evening_rain(now, forecast=lambda r: days, book=lambda t: booked.append(t) or True,
                          tell=said.append)
    return out, booked, said


RAINY = [{"rain_prob": 20}, {"rain_prob": 85, "condition": "陣雨"}]


def test_rain_tomorrow_books_an_umbrella_and_says_so_once():
    _setup()
    out, booked, said = _run(RAINY)
    assert booked == ["帶傘"] and "85%" in said[0] and "7:30" in said[0]
    assert _run(RAINY)[0] is None                    # not twice the same evening


def test_dry_tomorrow_or_switched_off_or_daytime_says_nothing():
    _setup()
    assert _run([{"rain_prob": 10}, {"rain_prob": 30}])[0] is None
    _setup(on=False)
    assert _run(RAINY)[0] is None
    _setup()
    assert _run(RAINY, now=EVENING.replace(hour=14))[0] is None
    _setup(region="")
    assert _run(RAINY)[0] is None


def test_the_switch_and_what_it_says():
    assert pa.command("開啟主動提醒") == "on" and pa.command("關閉主動提醒") == "off"
    assert pa.command("提醒我明天開會") is None
    _setup(on=False, region="")
    assert "還不知道你住哪裡" in pa.switch("on") and pa.enabled()
    assert "關掉" in pa.switch("off") and not pa.enabled()


def test_a_reminder_title_does_not_keep_the_lead_in():
    assert routine_intent.classify("那你明天早上提醒我帶傘")["title"] == "帶傘"


def test_wired_into_the_scheduler_router_and_prompt():
    from pathlib import Path

    assert "proactive_alerts.evening_rain()" in Path("app/runtime/proactive.py").read_text(encoding="utf-8")
    assert "proactive_alerts.command(message)" in Path("app/agent/router.py").read_text(encoding="utf-8")
    assert "要不要提醒" in Path("app/agent/loop.py").read_text(encoding="utf-8")


def test_a_time_relative_to_the_conversation_goes_to_the_model():
    """「好啊，前一天晚上提醒我」 was asked 「大概多久之後？」 by the fixed reminder path."""
    for text in ("好啊，前一天晚上提醒我", "那天早上提醒我", "出發前一個小時提醒我"):
        r = routine_intent.classify(text)
        assert r["kind"] is None and r["reason"] == "time_depends_on_context", text
    assert routine_intent.classify("明天早上八點提醒我看牙醫")["kind"] == "create_once"

