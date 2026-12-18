"""A correction is learned from: the model decides whether there is a lesson, and a
lesson is kept as a standing rule that later turns read."""
from __future__ import annotations

from app.agent import lessons, user_memory
from app.db import database


def _history(conv):
    from app.db.models import Message

    database.init_db()
    with database.get_session() as s:
        s.add(Message(conversation_id=conv, role="user", content="三點提醒我收衣服"))
        s.add(Message(conversation_id=conv, role="assistant", content="好，明天凌晨3點提醒你收衣服。"))
        s.commit()


def test_a_correction_becomes_a_standing_rule_once():
    _history("lesson-1")
    rule = "使用者說三點沒講上下午時，指的是下午三點"
    assert lessons.start("lesson-1", "不對，我是說下午三點", call=lambda s, u: rule)
    assert lessons.collect("lesson-1") == rule
    kept = [m for m in database.list_user_memories() if m["key"].startswith(lessons.KEY_PREFIX)]
    assert [m["value"] for m in kept] == [rule]
    assert "從糾正學到的原則" in user_memory.recall("提醒我五點開會")
    # the same lesson again is not stored twice, and the reply does not claim it
    lessons.start("lesson-1", "不對啦，是下午", call=lambda s, u: rule)
    assert lessons.collect("lesson-1") == ""


def test_a_one_off_fix_or_a_non_correction_teaches_nothing():
    _history("lesson-2")
    assert lessons.start("lesson-2", "不對，是 4350 不是 4530", call=lambda s, u: "無")
    assert lessons.collect("lesson-2") == ""
    assert not lessons.start("lesson-2", "今天天氣如何", call=lambda s, u: "x" * 20)
    assert lessons.collect("lesson-2") == ""


def test_no_previous_reply_means_nothing_to_learn_from():
    database.init_db()
    assert not lessons.start("lesson-empty", "不對", call=lambda s, u: "任何東西都可以")


def test_a_lesson_never_keeps_a_secret():
    assert lessons.distil("a", "b", "不對", call=lambda s, u: "我的密碼是 hunter2abc 要記住") == ""


def test_switched_off_offline_and_wired_in_production():
    from pathlib import Path

    assert not lessons.enabled()
    router = Path("app/agent/router.py").read_text(encoding="utf-8")
    assert "lessons.start(conversation_id, message)" in router and "lessons.collect(" in router
