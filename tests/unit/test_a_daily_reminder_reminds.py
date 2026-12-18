"""「每天早上八點提醒我吃藥」 was booked as 「每天 08:00 我會直接執行：吃藥」.

At eight the agent would have been handed 「吃藥」 to carry out. A reminder stores
the same shape a one-off already does, 「提醒我：吃藥」, and says it will remind.
Asking 小言 to fetch something on a schedule (提醒我看天氣) stays a briefing.
"""
from __future__ import annotations

import uuid

import pytest

from app.agent import routine_intent, router
from app.routines import store


@pytest.fixture()
def booked():
    """Routines made here are switched off afterwards: another test ticks a week
    ahead and would otherwise see them fire."""
    made = []
    yield made
    for env in made:
        store.disable(env["meta"]["routine"]["id"])


def test_something_only_the_person_can_do_is_a_reminder():
    assert routine_intent.reminder_task("每天早上八點提醒我吃藥") == "吃藥"
    assert routine_intent.reminder_task("每週一早上九點提醒我倒垃圾") == "倒垃圾"


def test_something_xiaoyan_fetches_is_a_briefing():
    for text in ("每天早上8點提醒我看天氣", "每天晚上9點提醒我看房市新聞", "每天早上跟我說天氣"):
        assert routine_intent.reminder_task(text) == "", text


def test_a_daily_reminder_is_stored_and_described_as_a_reminder(booked):
    tag = uuid.uuid4().hex[:6]
    env = router._resolve_routine_command(f"c-{tag}", f"每天早上八點提醒我吃藥{tag}")
    booked.append(env)
    routine = env["meta"]["routine"]
    assert routine["instruction"].startswith("提醒我：")
    assert "我會提醒你" in env["friendly_message"]
    assert "直接執行" not in env["friendly_message"]


def test_a_weekly_reminder_too(booked):
    tag = uuid.uuid4().hex[:6]
    env = router._resolve_routine_command(f"w-{tag}", f"每週一早上九點提醒我倒垃圾{tag}")
    booked.append(env)
    assert env["meta"]["routine"]["instruction"].startswith("提醒我：")
    assert "我會提醒你" in env["friendly_message"]


def test_a_briefing_is_unchanged(booked):
    tag = uuid.uuid4().hex[:6]
    env = router._resolve_routine_command(f"b-{tag}", f"每天晚上9點提醒我看房市新聞 {tag}")
    booked.append(env)
    assert not env["meta"]["routine"]["instruction"].startswith("提醒我：")
    assert "不會再二次確認" in env["friendly_message"]


def test_an_existing_reminder_is_still_described_as_a_reminder(booked):
    tag = uuid.uuid4().hex[:6]
    first = router._resolve_routine_command(f"e-{tag}", f"每天早上八點提醒我量血壓{tag}")
    booked.append(first)
    again = router._resolve_routine_command(f"e2-{tag}", f"每天早上八點提醒我量血壓{tag}")
    assert again["meta"]["reason"] == "routine_exists"
    assert "我會提醒你" in again["friendly_message"] and "直接執行" not in again["friendly_message"]
