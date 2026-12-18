"""「如果明天會下雨就提醒我帶傘」 is a decision, then a reminder.

The weather shortcut answered it as the weather of 「台北如果會就提醒我早上七點」;
「每天早上9點提醒我看天氣」 was answered as today's weather and never booked; and the
agent loop had no tool to book a reminder even once it had decided one was needed.
"""
from __future__ import annotations

import pytest

from app.agent import routine_intent, task_complexity
from app.routines import reminders, store


def test_a_conditional_reminder_is_not_booked_blind():
    assert routine_intent.classify("查一下明天台北會不會下雨，如果會下雨就提醒我明天早上七點帶傘")["kind"] is None
    assert routine_intent.classify("明天早上七點提醒我帶傘")["kind"] == "create_once"


def test_booking_a_routine_outranks_the_words_inside_it():
    assert task_complexity.classify("每天早上9點提醒我看天氣").reason == "schedule_requested"
    assert task_complexity.classify("明天台北會下雨嗎").reason == "weather"


@pytest.fixture()
def booked():
    made = []
    yield made
    for rid in made:
        store.disable(rid)


def test_the_loop_can_book_a_reminder_once_it_has_decided(booked):
    r = reminders.book("帶傘", "明天早上七點")
    assert r["ok"] and r["kind"] == "create_once"
    booked.append(r["routine"]["id"])
    assert r["routine"]["instruction"] == "提醒我：帶傘"


def test_a_daily_and_a_bad_time(booked):
    r = reminders.book("量血壓 bb1", "每天 08:00")
    assert r["ok"] and r["kind"] == "create_daily"
    booked.append(r["routine"]["id"])
    assert not reminders.book("帶傘", "")["ok"]
