"""reminder_move through the executor: 「明天下午三點提醒我交報告」 then 「改成四點」 leaves ONE
reminder, at 16:00 the same day - not one at three and one at four (accuracy benchmark,
2026-11-07)."""

from __future__ import annotations

from app.agent import executor
from app.routines import reminders, store
from app.tools import manifest


def _waiting(title: str) -> list[dict]:
    return [r for r in store.list_routines() if r.get("enabled", True) and r.get("title") == title]


def test_a_reminder_is_moved_not_doubled():
    booked = executor.run_tool("reminder_create", {"task": "交報告測試", "when": "明天下午三點"})
    assert booked.success, booked.summary
    first = _waiting("交報告測試")
    assert len(first) == 1
    day = reminders._local(first[0]["next_run_at"]).date()

    moved = executor.run_tool("reminder_move", {"task": "", "when": "四點"})
    assert moved.success and moved.verified, moved.summary
    left = _waiting("交報告測試")
    assert len(left) == 1, left
    at = reminders._local(left[0]["next_run_at"])
    assert (at.date(), at.hour, at.minute) == (day, 16, 0)
    assert "原本那個時間的提醒拿掉了" in moved.summary

    later = executor.run_tool("reminder_move", {"task": "交報告", "when": "後天早上九點"})
    assert later.success
    at = reminders._local(_waiting("交報告測試")[0]["next_run_at"])
    assert at.hour == 9 and len(_waiting("交報告測試")) == 1

    nothing = executor.run_tool("reminder_move", {"task": "不存在的提醒", "when": "五點"})
    assert not nothing.success and nothing.error_type == "no_reminder"
    for r in _waiting("交報告測試"):
        store.disable(int(r["id"]))

    manifest.record([{"tool_name": "reminder_move", "test_name": "test_a_reminder_is_moved_not_doubled",
                      "passed": True}])
