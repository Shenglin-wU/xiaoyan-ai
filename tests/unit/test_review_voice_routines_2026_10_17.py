"""Second review pass, 2026-10-17: voice, routines, memory, orb."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.runtime import proactive


def test_a_reminder_is_said_not_asked_of_the_model(monkeypatch):
    said, asked, completed = [], [], []
    routine = {"id": 7, "title": "喝水", "instruction": "提醒我：喝水"}
    monkeypatch.setattr(proactive.store, "due_routines", lambda now: [routine])
    monkeypatch.setattr(proactive, "plan_actions",
                        lambda due, now: [{"routine": r, "action": proactive.AUTO_RUN} for r in due])
    monkeypatch.setattr(proactive.store, "mark_completed", lambda rid, completed_at: completed.append(rid))
    monkeypatch.setattr(proactive, "_speak_result", lambda r: said.append(r["friendly_message"]))
    monkeypatch.setattr(proactive.notifications, "add", lambda *a, **k: None)
    out = proactive._tick_locked(lambda text, cid: asked.append(text) or {}, datetime.now(timezone.utc), 5)
    assert asked == [], "the model was handed the reminder as a new request"
    assert said == ["提醒你：喝水"] and completed == [7] and out["completed"] == [7]


def test_a_routine_waits_while_the_owners_task_runs(monkeypatch):
    from app.agent import cancellation

    asked = []
    routine = {"id": 8, "title": "晨報", "instruction": "每天早上幫我整理新聞"}
    monkeypatch.setattr(proactive.store, "due_routines", lambda now: [routine])
    monkeypatch.setattr(proactive, "plan_actions",
                        lambda due, now: [{"routine": r, "action": proactive.AUTO_RUN} for r in due])
    cancellation.start("orb-owner")
    try:
        out = proactive._tick_locked(lambda text, cid: asked.append(text) or {},
                                     datetime.now(timezone.utc), 5)
    finally:
        cancellation.finish("orb-owner")
    assert asked == [] and out["outcomes"][8] == "deferred"


def test_reports_queue_and_respect_the_voice_switch(monkeypatch):
    from app.orb import voice_out
    from app.voice import runtime as voice_runtime

    calls = []
    monkeypatch.setattr(voice_out, "speak", lambda text, *a, **k: calls.append(k.get("after_current")))
    monkeypatch.setattr(voice_runtime, "wait_until_owner_is_quiet", lambda *a, **k: True)
    voice_runtime.configure(voice_reply=True)
    proactive._speak_result({"status": "done", "friendly_message": "晨報內容", "speakable_text": "晨報內容"})
    assert calls == [True], "a report must queue behind what is playing"
    voice_runtime.configure(voice_reply=False)
    proactive._speak_result({"status": "done", "friendly_message": "晨報內容", "speakable_text": "晨報內容"})
    assert calls == [True], "with the voice switched off nothing is spoken"
    voice_runtime.configure(voice_reply=True)


def test_reading_a_report_in_full_says_a_file_name_not_its_path():
    from app.agent import voice_response_planner as vrp

    out = vrp.read_whole({"speak_text": r"報表存好了：C:\Users\example\Desktop\小言作品\報表.xlsx 。https://twfzai.com/x"})
    assert "C:" not in out and "Users" not in out and "https" not in out
    assert "報表.xlsx" in out


def test_replacing_a_memory_that_matches_two_facts_asks_which(monkeypatch):
    from app.tools import memory

    rows = [{"id": 1, "value": "媽媽的生日是 3 月 2 日"}, {"id": 2, "value": "老婆的生日是 3月14日"}]
    deleted = []
    monkeypatch.setattr(memory.database, "list_user_memories", lambda: list(rows))
    monkeypatch.setattr(memory.database, "delete_user_memory", lambda i: deleted.append(i))
    r = memory._update({"action": "replace", "old": "生日", "text": "老婆的生日是 3 月 15 日"})
    assert not r.success and r.error_type == "memory_ambiguous" and deleted == []
    # spacing does not matter
    assert [m["id"] for m in memory._matching("3 月 14 日")] == [2]


def test_moving_an_all_day_event_keeps_its_day_before_reminder():
    import inspect

    from app.routines import calendar_events

    src = inspect.getsource(calendar_events.update)
    assert "old_start.replace(hour=9, minute=0)" in src


def test_a_recent_notice_is_shown_after_the_orb_restarts():
    from app.orb import app as orb

    now = datetime.now(timezone.utc)
    assert orb._recent_notice({"created_at": (now - timedelta(minutes=2)).isoformat()})
    assert not orb._recent_notice({"created_at": (now - timedelta(hours=3)).isoformat()})
