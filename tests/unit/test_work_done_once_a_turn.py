"""Work asked for twice in one turn is done once (measured 2026-11-11).

One chat turn classified the same sentence a dozen times, re-read every skill from disk
each time and asked the settings table for the assistant's name dozens of times: ~130 ms
of a 255 ms turn before the model was called. And the orb's 2-second status poll started
schtasks.exe every time.
"""
from __future__ import annotations

import threading

import pytest

from app.agent import routine_intent, task_complexity, turn_memo


@pytest.fixture()
def turn():
    turn_memo.begin()
    try:
        yield
    finally:
        turn_memo.end()


def _counter():
    calls = []

    def compute():
        calls.append(1)
        return len(calls)

    return calls, compute


def test_outside_a_turn_nothing_is_remembered():
    calls, compute = _counter()
    assert not turn_memo.active()
    assert turn_memo.once("x", 1, compute) == 1
    assert turn_memo.once("x", 1, compute) == 2


def test_inside_a_turn_the_same_question_is_answered_once(turn):
    calls, compute = _counter()
    assert turn_memo.once("x", 1, compute) == 1
    assert turn_memo.once("x", 1, compute) == 1
    assert turn_memo.once("x", 2, compute) == 2          # another key is another question
    assert len(calls) == 2


def test_something_done_makes_the_turn_ask_again(turn):
    calls, compute = _counter()
    turn_memo.once("x", 1, compute)
    turn_memo.forget()
    assert turn_memo.once("x", 1, compute) == 2


def test_a_change_made_on_another_thread_is_seen(turn):
    calls, compute = _counter()
    turn_memo.once("x", 1, compute)
    other = threading.Thread(target=turn_memo.forget)
    other.start()
    other.join()
    assert turn_memo.once("x", 1, compute) == 2


def test_an_answer_is_only_kept_for_a_moment(turn, monkeypatch):
    calls, compute = _counter()
    turn_memo.once("x", 1, compute)
    monkeypatch.setattr(turn_memo, "KEEP_S", -1.0)
    assert turn_memo.once("x", 1, compute) == 2


def test_what_a_tool_cannot_change_survives_a_tool(turn):
    calls, compute = _counter()
    turn_memo.once("tools", 1, compute, keep=True)
    turn_memo.forget()
    assert turn_memo.once("tools", 1, compute, keep=True) == 1


def test_the_memo_ends_with_the_outermost_turn():
    turn_memo.begin()
    turn_memo.begin()
    turn_memo.end()
    assert turn_memo.active()
    turn_memo.end()
    assert not turn_memo.active()


def test_the_router_opens_it_around_a_turn():
    from app.agent import router

    assert router._within_a_turn(turn_memo.active)() is True
    assert not turn_memo.active()
    assert hasattr(router._execute_turn_core, "__wrapped__")


def test_a_sentence_is_classified_once_a_turn(turn, monkeypatch):
    seen = []
    real = task_complexity._classify
    monkeypatch.setattr(task_complexity, "_classify", lambda text, intent="": seen.append(text) or real(text, intent=intent))

    first = task_complexity.classify("幫我寫一段自我介紹")
    for _ in range(11):
        assert task_complexity.classify("幫我寫一段自我介紹") is first

    assert seen == ["幫我寫一段自我介紹"]


def test_every_caller_gets_its_own_copy_of_a_routine_reading(turn, monkeypatch):
    seen = []
    real = routine_intent._classify_whole
    monkeypatch.setattr(routine_intent, "_classify_whole", lambda text: seen.append(text) or real(text))

    one = routine_intent.classify("每天早上八點提醒我吃藥")
    one["kind"] = "changed by a caller"
    two = routine_intent.classify("每天早上八點提醒我吃藥")

    assert len(seen) == 1 and two["kind"] != "changed by a caller"


def test_the_skills_are_read_from_disk_once_a_turn_and_again_after_a_change(turn, monkeypatch):
    from app.skills import store

    reads = []
    monkeypatch.setattr(store, "_list_skills", lambda: reads.append(1) or [{"id": "s%d" % len(reads)}])

    assert store.list_skills() == [{"id": "s1"}]
    store.list_skills()[0]["id"] = "a caller's own copy"
    assert store.list_skills() == [{"id": "s1"}] and len(reads) == 1
    store._skills_changed()
    assert store.list_skills() == [{"id": "s2"}]


def test_a_setting_written_this_turn_is_read_afresh(turn):
    from app.db import database
    from app.voice import wake_names

    database.init_db()
    database.set_setting("assistant_nickname", "小言")
    assert wake_names.configured_name() == "小言"
    database.set_setting("assistant_nickname", "阿福")
    assert wake_names.configured_name() == "阿福"


def test_a_tool_that_ran_makes_the_turn_read_again(turn):
    from app.tools import registry

    calls, compute = _counter()
    turn_memo.once("x", 1, compute)
    result = registry.dispatch("calendar_info", {})          # any real tool; its result is not the point
    assert result is not None
    assert turn_memo.once("x", 1, compute) == 2


def test_the_status_poll_does_not_start_a_program_every_time(monkeypatch):
    from app.api import runtime as runtime_api

    asked = []
    monkeypatch.setattr(runtime_api.service_manager, "is_autostart_enabled", lambda: asked.append(1) or True)
    runtime_api._autostart_changed()

    assert [runtime_api._autostart_enabled() for _ in range(30)] == [True] * 30
    assert len(asked) == 1
    runtime_api._autostart_changed()                         # the owner switched it here
    runtime_api._autostart_enabled()
    assert len(asked) == 2


def test_the_habit_lookup_reads_only_the_newest_requests(monkeypatch):
    from app.agent import habits
    from app.db import database
    from app.db.models import Message

    database.init_db()
    with database.get_session() as s:
        for i in range(6):
            s.add(Message(conversation_id="habit-bound", role="user", content="幫我整理今天的第 %d 份報表" % i))
        s.commit()
    monkeypatch.setattr(habits, "NEWEST_KEPT", 3)

    said = [m["text"] for m in habits.said_lately()]

    assert len(said) == 3 and said == sorted(said)            # the newest three, oldest first
    assert said[-1].endswith("第 5 份報表")
