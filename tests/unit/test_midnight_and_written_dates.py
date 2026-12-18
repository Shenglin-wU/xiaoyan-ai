"""Midnight is not noon, a date written in Chinese numerals is a date, and a time that
has already gone by is said to have gone by - not 「I don't understand this time」.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from app.agent import one_off_time, routine_intent
from app.tools import reminders as reminder_tool

NOW = datetime(2026, 9, 24, 20, 0)


@pytest.mark.parametrize("text, clock", [
    ("晚上12點", "00:00"),
    ("晚上十二點半", "00:30"),
    ("明天凌晨12點半", "00:30"),
    ("半夜12點", "00:00"),
    ("深夜十一點", "23:00"),
    ("凌晨3點", "03:00"),
    ("中午12點", "12:00"),
    ("下午三點", "15:00"),
    ("晚上八點", "20:00"),
])
def test_the_clock_hour(text, clock):
    assert routine_intent.extract_time(text) == clock


def _at(text: str):
    at = one_off_time.resolve(text, now=NOW)["at"]
    return at.replace(tzinfo=None) if at is not None else None


def test_tonight_at_twelve_is_the_coming_midnight():
    assert _at("今天晚上12點提醒我關瓦斯") == datetime(2026, 9, 25, 0, 0)
    assert _at("今晚12點提醒我關瓦斯") == datetime(2026, 9, 25, 0, 0)
    assert _at("晚上12點提醒我關瓦斯") == datetime(2026, 9, 25, 0, 0)


def test_early_morning_twelve_thirty_is_after_midnight():
    assert _at("明天凌晨12點半提醒我收衣服") == datetime(2026, 9, 25, 0, 30)


def test_a_date_in_chinese_numerals():
    assert _at("十月一日早上八點提醒我繳費") == datetime(2026, 10, 1, 8, 0)
    assert _at("十二月二十五號晚上七點提醒我訂餐廳") == datetime(2026, 12, 25, 19, 0)
    assert routine_intent.names_a_one_off_time("十月一日提醒我繳費")


def test_a_chinese_date_is_booked_once_on_that_day():
    intent = routine_intent.classify("十月一日早上八點提醒我繳費")
    assert intent["kind"] == "create_once"
    assert (intent["run_at"].month, intent["run_at"].day, intent["run_at"].hour) == (10, 1, 8)


@pytest.mark.parametrize("reason", ["in_the_past", "time_in_the_past"])
def test_a_past_time_is_said_to_have_passed(monkeypatch, reason):
    monkeypatch.setattr(reminder_tool.reminders, "book",
                        lambda task, when: {"ok": False, "reason": reason})
    r = reminder_tool._create({"task": "開會", "when": "今天早上八點"})
    assert r.success is False and r.error_type == "time_in_the_past"
    assert "已經過了" in r.error_message and "看不懂" not in r.error_message
    assert "早上8點" in r.error_message and "要改成" in r.error_message


def test_a_past_date_without_a_clock_asks_for_a_new_time(monkeypatch):
    monkeypatch.setattr(reminder_tool.reminders, "book",
                        lambda task, when: {"ok": False, "reason": "in_the_past"})
    r = reminder_tool._create({"task": "繳費", "when": "2020/1/1"})
    assert "已經過了" in r.error_message and "還沒到的時間" in r.error_message
