"""Named helpers (2026-11-06): asked for in plain words, never booked as a bare routine,
and told who they are, their duty and their last runs each time they start."""

from __future__ import annotations

import pytest

from app.agent import routine_intent, tool_selection
from app.routines import helpers


@pytest.mark.parametrize("said", [
    "幫我建立一個叫信箱管家的小幫手，每天早上八點把Gmail廣告信封存",
    "我要一個助手每天晚上九點幫我記帳",
    "找一位專員每週一整理客戶名單",
])
def test_a_helper_asked_for_is_not_a_bare_routine(said):
    assert routine_intent.classify(said)["kind"] is None
    assert "skills" in tool_selection.select_families(said)


@pytest.mark.parametrize("said", ["每天早上八點提醒我吃藥", "每天早上八點幫我整理Gmail"])
def test_an_ordinary_routine_stays_a_routine(said):
    assert routine_intent.classify(said)["kind"] == "create_daily"


def test_the_brief_carries_the_duty_the_notes_and_the_handover():
    h = {"name": "信箱管家", "duty": "封存廣告信", "notes": [
        {"at": 1762390000, "done": True, "summary": "封存 12 封"}], "pending_handoff": "「記帳員」剛做完，它說：記了 3 張"}
    text = helpers.brief(h)
    assert "小幫手「信箱管家」" in text and "封存廣告信" in text and "封存 12 封" in text
    assert "交棒" in text and "不要重做" in text


def test_working_hours_are_checked():
    assert helpers._times(["8:00", "25:00", "09:30", "x"]) == ["08:00", "09:30"]
    assert helpers.describe({"name": "a", "duty": "b", "schedule": {"every": "week", "weekday": 2,
                                                                     "times": ["10:00"]}}).startswith("小幫手「a」：每週三")
