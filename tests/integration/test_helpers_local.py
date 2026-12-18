"""Named helpers (小幫手) through the real executor, safety, routines store and scheduler tick:
made after one question, put to work at the next tick, told what it did last time, and
handing over to the next helper. The agent turn itself is a stand-in (no model call)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.agent import executor, safety
from app.routines import helpers, store
from app.runtime import proactive
from app.tools import manifest


def _tick(handler):
    return proactive.tick(handler, now=datetime.now(timezone.utc) + timedelta(seconds=30))


def test_a_helper_works_remembers_and_hands_over(monkeypatch):
    monkeypatch.setattr(proactive, "_speak_result", lambda result: None)
    for name in ("信箱管家", "記帳員"):
        helpers.remove(name)
    ask = {"name": "信箱管家", "duty": "把 Gmail 的廣告信封存，未讀的重要信整理成三行給我",
           "every": "weekday", "times": ["08:00"], "handoff_to": "記帳員"}
    verdict = safety.evaluate("helper_create", ask)
    assert verdict["requires_confirmation"] and "信箱管家" in verdict["summary"] and "週一到週五 08:00" in verdict["summary"]
    made = executor.run_tool("helper_create", ask, confirmed=True)
    assert made.success and made.verified and len(made.data["helper"]["routine_ids"]) == 5, made.summary
    second = executor.run_tool("helper_create", {"name": "記帳員", "duty": "把信裡的電子發票記到記帳表",
                                                 "times": ["21:00"]}, confirmed=True)
    assert second.success

    asked: list[str] = []

    def agent(message, conversation_id):
        asked.append(message)
        return {"status": "done", "friendly_message": f"第{len(asked)}次做完：封存 12 封廣告信。"}

    assert executor.run_tool("helper_run_now", {"name": "信箱管家"}).success
    _tick(agent)
    assert asked and "你現在是使用者的小幫手「信箱管家」" in asked[0] and "廣告信封存" in asked[0]
    # It finished and hands over: 記帳員 is put to work next, told what 信箱管家 found.
    _tick(agent)
    assert len(asked) == 2 and "小幫手「記帳員」" in asked[1] and "「信箱管家」剛做完" in asked[1]

    executor.run_tool("helper_run_now", {"name": "信箱管家"})
    _tick(agent)
    assert "你之前上工的紀錄" in asked[2] and "第1次做完" in asked[2], asked[2]

    listed = executor.run_tool("helper_list", {})
    assert listed.success and "信箱管家" in listed.summary and "記帳員" in listed.summary
    for name in ("信箱管家", "記帳員"):
        gone = executor.run_tool("helper_remove", {"name": name})
        assert gone.success and gone.verified
    left = [r for r in store.list_routines() if helpers.TITLE_RE.match(r.get("title") or "")
            and r.get("schedule_type") != "once"]
    assert not left, left
    manifest.record([{"tool_name": t, "test_name": "test_a_helper_works_remembers_and_hands_over", "passed": True}
                     for t in ("helper_create", "helper_list", "helper_remove", "helper_run_now")])


def test_a_removed_helper_never_starts_from_a_waiting_run_now(monkeypatch):
    monkeypatch.setattr(proactive, "_speak_result", lambda result: None)
    executor.run_tool("helper_create", {"name": "測試員", "duty": "整理下載資料夾", "times": ["07:00"]}, confirmed=True)
    executor.run_tool("helper_run_now", {"name": "測試員"})
    executor.run_tool("helper_remove", {"name": "測試員"})
    asked = []
    _tick(lambda m, c: asked.append(m) or {"status": "done"})
    assert not any("測試員" in m for m in asked)


def test_waking_from_sleep_is_set_for_the_next_work_and_removed():
    """A real Windows task of the owner's own: made, aimed at the next booked work two
    minutes early with WakeToRun, then deleted."""
    import subprocess
    import sys

    import pytest

    from app.system import wake_timer

    if sys.platform != "win32":
        pytest.skip("Windows scheduled tasks")
    executor.run_tool("helper_create", {"name": "喚醒測試", "duty": "整理下載資料夾", "times": ["06:30"]},
                      confirmed=True)
    try:
        assert safety.evaluate("wake_for_routines", {"action": "on"})["requires_confirmation"]
        on = executor.run_tool("wake_for_routines", {"action": "on"}, confirmed=True)
        assert on.success and on.verified and wake_timer.exists(), on.error_message or on.summary
        xml = subprocess.run(["schtasks", "/query", "/tn", wake_timer.TASK, "/xml"], capture_output=True,
                             text=True, encoding="mbcs", errors="replace").stdout
        assert "<WakeToRun>true</WakeToRun>" in xml and "T06:28:00" in xml, xml[:600]
        assert "XiaoyanLauncher.pyw" in xml and "pythonw.exe" in xml
        status = executor.run_tool("wake_for_routines", {"action": "status"})
        assert status.success and "已開啟" in status.summary
    finally:
        off = executor.run_tool("wake_for_routines", {"action": "off"})
        executor.run_tool("helper_remove", {"name": "喚醒測試"})
    assert off.success and off.verified and not wake_timer.exists()
    manifest.record([{"tool_name": "wake_for_routines",
                      "test_name": "test_waking_from_sleep_is_set_for_the_next_work_and_removed", "passed": True}])
