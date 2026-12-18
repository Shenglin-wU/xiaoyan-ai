"""使用者設定的喚醒名字/招呼→ 本地秒回,不跑 LLM;含任務就交給正常流程。"""
from __future__ import annotations

from app.agent import wake_greeting as W

import pytest  # noqa: E402

pytestmark = pytest.mark.usefixtures("friday_owner")

NAMES = ["Friday"]


def test_pure_wake_greetings_detected():
    for m in ["Friday", "Friday 起床", "在嗎",
              "Friday 早安", "嗨 Friday", "Friday 醒了嗎", "Fry Day"]:
        assert W.is_wake_greeting(m, NAMES), m
    assert not W.is_wake_greeting("小言起床", NAMES)
    assert W.is_wake_greeting("小言起床", ["小言"])


def test_plain_greeting_after_voice_stripped_name():
    for m in ["早安", "你好", "晚安", "嗨"]:
        assert W.is_plain_greeting(m), m
    for m in ["早安幫我查天氣", "你好你能做什麼", "今天天氣如何"]:
        assert not W.is_plain_greeting(m), m


def test_tasks_not_caught():
    for m in ["小言幫我查天氣", "Friday 播放音樂", "幫我查楊梅房價", "小言現在幾點",
              "Friday 幫我寫一封信", "今天天氣如何", "小言這個多少錢"]:
        assert not W.is_wake_greeting(m, NAMES), m


def test_reply_uses_title():
    assert "BOSS" in W.reply("BOSS", "Friday")
    assert W.reply("", "Friday")            # 沒稱呼也要有話


def test_router_wake_greeting_no_loop(monkeypatch):
    from app.agent import router
    from app.db import database
    monkeypatch.setattr(database, "get_setting",
                        lambda k, d=None: "Friday" if k == "assistant_nickname" else (d or ""))

    def boom(*a, **k):
        raise AssertionError("wake greeting must NOT run the agent loop")

    monkeypatch.setattr(router.loop, "run_tool_loop", boom, raising=False)
    env = router.handle_chat("Friday 起床", conversation_id="wake-test")
    assert env["meta"]["reason"] == "wake_greeting"
    assert env["friendly_message"]


def test_router_plain_greeting_no_loop(monkeypatch):
    from app.agent import router
    from app.db import database
    monkeypatch.setattr(database, "get_setting",
                        lambda k, d=None: "Friday" if k == "assistant_nickname" else (d or ""))

    def boom(*a, **k):
        raise AssertionError("plain greeting must NOT run the agent loop")

    monkeypatch.setattr(router.loop, "run_tool_loop", boom, raising=False)
    env = router.handle_chat("早安", conversation_id="plain-greeting-test")
    assert env["meta"]["reason"] == "wake_greeting"
    assert env["friendly_message"]


def test_unclear_wake_fragment_detected():
    assert W.is_unclear_wake_fragment("Friday 集中", NAMES)
    assert W.is_unclear_wake_fragment("Fly Day 集中", NAMES)
    assert W.is_unclear_wake_fragment("Fry Day 集中", NAMES)
    assert not W.is_unclear_wake_fragment("小燕 集中", NAMES)
    assert W.is_unclear_wake_fragment("小燕 集中", ["小言"])
    assert W.is_unclear_wake_fragment("Friday Thin", NAMES)
    assert W.is_unclear_wake_fragment("Friday ??", NAMES)
    assert not W.is_unclear_wake_fragment("Friday 幫我查天氣", NAMES)
    assert not W.is_unclear_wake_fragment("Fly Day 開啟資料夾", NAMES)


def test_router_unclear_wake_fragment_no_loop(monkeypatch):
    from app.agent import router
    from app.db import database
    monkeypatch.setattr(database, "get_setting",
                        lambda k, d=None: "Friday" if k == "assistant_nickname" else (d or ""))

    def boom(*a, **k):
        raise AssertionError("unclear wake fragment must NOT run the agent loop")

    monkeypatch.setattr(router.loop, "run_tool_loop", boom, raising=False)
    env = router.handle_chat("Friday 集中", conversation_id="wake-unclear")
    assert env["meta"]["reason"] == "unclear_wake_fragment"
    assert "不清楚" in env["friendly_message"]


def test_router_does_not_keep_friday_when_configured_name_is_xiaoyan(monkeypatch):
    from app.agent import router
    from app.db import database
    monkeypatch.setattr(database, "get_setting",
                        lambda k, d=None: "小言" if k == "assistant_nickname" else (d or ""))

    def fake_loop(*a, **k):
        return {"status": "已完成", "friendly_message": "loop path", "steps": [],
                "confirmation": None, "context_update": {}, "meta": {"reason": "loop"}}

    monkeypatch.setattr(router.loop, "run_tool_loop", fake_loop, raising=False)
    env = router.handle_chat("Friday 集中", conversation_id="wake-unclear-drift")
    assert env["meta"].get("reason") != "unclear_wake_fragment"
