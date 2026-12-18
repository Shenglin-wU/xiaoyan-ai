"""Phase 2: routine_reminder is a top-tier skill — selected for schedule commands,
NOT for pasted-posts style learning, and behaviour-preserved end-to-end.

The legacy routine behaviour itself stays covered by test_schedule_vs_paste_style;
this file covers the new skill selection + that handle_chat / handle_chat_stream
still produce a routine_created result via the skill layer.
"""

from __future__ import annotations

import uuid

import pytest

from app.agent import router, style_profile
from app.agent.skills import registry as skill_registry
from app.agent.skills import router as skill_router


@pytest.fixture(autouse=True)
def _real_registry():
    skill_registry._reset_for_tests(autoload=True)
    style_profile.clear_profile()
    yield
    style_profile.clear_profile()
    skill_registry._reset_for_tests(autoload=True)


def test_routine_skill_registered_and_finishes():
    spec = skill_registry.get("routine_reminder")
    assert spec is not None and spec.enabled
    assert spec.executor_finishes is True
    assert skill_registry.executor_for(spec) is not None


def test_router_selects_routine_for_schedule_command():
    sel = skill_router.select("每天9點提醒我吃藥", {"conversation_id": "c1"})
    assert sel.skill_name == "routine_reminder"


def test_router_does_not_select_routine_for_paste_blob():
    # buried 每天 in a multi-post paste -> paste skill, never routine.
    paste = ("學習我的貼文風格 以下是我的貼文：\n\n"
             "做房仲每天最花時間的是帶看\n\n專案卡住時我會先整理思緒\n\n週末用影片分享成交故事")
    sel = skill_router.select(paste, {"conversation_id": "c1"})
    assert sel.skill_name == "style_learning_from_paste"


def test_handle_chat_routine_created_via_skill():
    conv = "rt_" + uuid.uuid4().hex
    env = router.handle_chat(f"每天9點提醒我吃藥 {conv}", conv)
    assert env["meta"]["reason"] == "routine_created"


def test_handle_chat_stream_routine_created_via_skill():
    conv = "rts_" + uuid.uuid4().hex
    frames = list(router.handle_chat_stream(f"每天9點提醒我吃藥 {conv}", conv))
    results = [f for f in frames if '"event": "result"' in f or '"event":"result"' in f]
    assert results, "expected a result frame"
    # the routine result envelope must carry the routine_created reason
    assert any("routine_created" in f for f in results)
