"""A single reminder had no mechanism at all.

「明天早上九點提醒我看謄本」 was declined with reason ``one_off_not_a_routine``.
Declining was right — the only constructor available made daily jobs, and booking
it there would have woken the user every morning forever — but nothing else picked
it up, so a one-time reminder simply could not be made. The scheduler, the due
query and the ``schedule_type`` column were already there.

What matters most here is that it fires once and then stops. A reminder that keeps
coming back is worse than one that was never set, because the user has to work out
how to make it stop.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agent import interrupt_intent, one_off_time, routine_intent
from app.routines import store
from app.runtime import proactive

TZ = one_off_time._tz("Asia/Taipei")
NOW = datetime(2026, 9, 3, 13, 30, tzinfo=TZ)  # a Thursday


def _at(text: str):
    return one_off_time.resolve(text, now=NOW)["at"]


def test_ordinary_ways_of_naming_one_moment():
    assert _at("明天早上九點提醒我看謄本").strftime("%m-%d %H:%M") == "09-04 09:00"
    assert _at("後天下午兩點半").strftime("%m-%d %H:%M") == "09-05 14:30"
    assert _at("五分鐘後叫我").strftime("%H:%M") == "13:35"
    assert _at("兩個小時後").strftime("%H:%M") == "15:30"
    assert _at("9/20 下午三點").strftime("%m-%d %H:%M") == "09-20 15:00"


def test_the_evening_is_not_the_morning():
    # 今晚八點 resolved to 08:00 and was then reported as already past, because the
    # clock parser only sees 晚上 when it sits immediately before the hour.
    assert _at("今晚八點").strftime("%m-%d %H:%M") == "09-03 20:00"
    assert _at("明晚七點").strftime("%m-%d %H:%M") == "09-04 19:00"


def test_next_week_is_next_week_not_a_fortnight():
    # Counting forward from today and then adding seven days landed 下週三 two weeks
    # out. Weeks are anchored on Monday.
    assert _at("下週三上午十點").strftime("%m-%d %H:%M") == "09-09 10:00"


def test_a_weekday_is_not_read_as_a_clock():
    # 「這週三十點」 had its 三 counted twice, as the weekday and as the hour, giving
    # 30 o'clock. This week's Wednesday is behind us on a Thursday.
    assert one_off_time.resolve("這週三十點", now=NOW)["reason"] == "in_the_past"


def test_what_it_will_not_guess():
    assert one_off_time.resolve("等一下提醒我", now=NOW)["reason"] == "vague_time"
    assert one_off_time.resolve("幫我查房價", now=NOW)["reason"] == "no_time_named"
    assert one_off_time.resolve("今天早上八點", now=NOW)["reason"] == "in_the_past"


def test_a_relative_offset_is_not_a_standing_order():
    # 「五分鐘後提醒我」 named neither a date word nor a clock, so it fell past the
    # one-off guard and was booked as a DAILY 09:00 job.
    assert routine_intent.classify("五分鐘後提醒我關瓦斯")["kind"] == "create_once"
    assert routine_intent.classify("明天早上九點提醒我看謄本")["kind"] == "create_once"
    assert routine_intent.classify("每天早上九點提醒我看謄本")["kind"] == "create_daily"


def test_the_title_is_the_task_not_the_sentence():
    # A one-off was titled 明天提醒我看謄本, and the user was told to cancel it by
    # saying that whole sentence back.
    assert routine_intent.classify("明天早上九點提醒我看謄本")["title"] == "看謄本"
    assert routine_intent.classify("下週三上午十點提醒我開會")["title"] == "開會"


def test_it_rings_once_and_then_stops(tmp_path, monkeypatch):
    run_at = datetime.now(timezone.utc) + timedelta(minutes=1)
    booked = store.create_once(title="看謄本", instruction="提醒我看謄本", run_at=run_at)
    calls: list[str] = []

    def handler(message, conversation_id):
        calls.append(message)
        return {"status": "done", "friendly_message": "好了"}

    after = datetime.now(timezone.utc) + timedelta(minutes=2)
    proactive.tick(handler, now=after)
    proactive.tick(handler, now=after + timedelta(days=1))
    proactive.tick(handler, now=after + timedelta(days=7))

    assert calls == ["提醒我看謄本"]
    assert store.get_routine(booked["id"])["enabled"] is False


def test_a_daily_routine_still_repeats():
    daily = store.create_daily(title="看盤", instruction="每天早上八點提醒我看盤",
                               time_local="08:00")
    assert store.mark_completed(daily["id"])["enabled"] is True


def test_a_time_in_the_past_is_refused_not_fired_immediately():
    with pytest.raises(ValueError):
        store.create_once(title="遲到", instruction="提醒我",
                          run_at=datetime.now(timezone.utc) - timedelta(hours=1))


def test_waiting_a_moment_is_not_always_a_pause():
    # 等一下 is a command on its own and an adverb of time in front of a request.
    # 「等一下提醒我看謄本」 was answered with 「好，先暫停」, losing the request.
    assert interrupt_intent.classify("等一下")["kind"] == "pause"
    assert interrupt_intent.classify("等等再說")["kind"] == "pause"
    assert interrupt_intent.classify("等一下提醒我看謄本")["is_interrupt"] is False
    assert interrupt_intent.classify("等一下幫我查房價")["is_interrupt"] is False


def test_it_says_the_time_back_the_way_a_person_would():
    assert one_off_time.describe(_at("明天早上九點提醒我"), now=NOW) == "明天早上9點"
    assert one_off_time.describe(_at("今晚八點"), now=NOW) == "今天晚上8點"
    assert one_off_time.describe(_at("9/20 下午三點"), now=NOW) == "9月20日下午3點"
