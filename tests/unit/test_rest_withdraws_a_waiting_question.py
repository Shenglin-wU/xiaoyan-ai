"""Installed log, 2026-11-11 18:03-18:05 (0.1.91).

「快點待機」 was heard 「快點開機」; the owner corrected it - 「是待機」 - and was asked
「先跟你確認一下：現在讓電腦睡眠。要我動手嗎？」. They said 「待機」 again; the orb rested
by itself and recorded the exchange, and the question stayed waiting: for the next
half hour a 「好」 said to 小言 would have put the computer to sleep.
"""
from __future__ import annotations

import pytest

from app.agent import confirmation, router, standby_intent
from app.api import chat as chat_api


@pytest.mark.parametrize("text", [
    "是待機", "我說待機", "我是說待機", "我說的是待機", "不是，是待機", "不對，待機",
    "我是叫你待機", "我叫你去休息", "FRIDAY，是待機",
])
def test_a_correction_that_names_standby_is_standby(text):
    assert standby_intent.is_standby(text.replace("FRIDAY，", ""))


@pytest.mark.parametrize("text", [
    "不是待機", "不是休息", "是不是該休息了", "是休息時間嗎", "我說晚安的英文", "是安靜的咖啡廳",
    "是沒事了嗎", "是", "我說", "幫我重新開機", "快點開機",
])
def test_what_only_mentions_it_is_not(text):
    assert not standby_intent.is_standby(text)


def _pending(summary="現在讓電腦睡眠"):
    return confirmation.Pending(
        token_hash="sleep-token", conversation_id="rest-test", provider_name="gemini",
        model="test-model", messages=[], pending_calls=[], summary=summary, risk="high")


def _waiting(monkeypatch, pending):
    cancelled = []
    state = {"pending": pending}

    def cancel(token_hash):
        cancelled.append(token_hash)
        state["pending"] = None

    monkeypatch.setattr(router.confirmation, "by_conversation", lambda _cid: state["pending"])
    monkeypatch.setattr(router.confirmation, "cancel", cancel)
    monkeypatch.setattr(router, "_save_message", lambda *a, **k: None)
    return cancelled


def test_resting_withdraws_the_question_that_was_waiting(monkeypatch):
    cancelled = _waiting(monkeypatch, _pending())

    env = router._standby_reply("待機", "rest-test")

    assert cancelled == ["sleep-token"]
    assert env["meta"]["enter_standby"] is True
    assert "現在讓電腦睡眠" in env["friendly_message"]      # said, so the owner knows it is off


def test_resting_with_nothing_waiting_says_nothing_about_it(monkeypatch):
    cancelled = _waiting(monkeypatch, None)

    env = router._standby_reply("待機", "rest-test")

    assert cancelled == []
    assert "先不做" not in env["friendly_message"]


def test_a_standby_typed_while_a_question_waits_rests_and_withdraws_it(monkeypatch):
    cancelled = _waiting(monkeypatch, _pending())
    monkeypatch.setattr(router, "_handle_pending_confirmation",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("not an answer to it")))

    env = router.handle_chat("待機", "rest-test")

    assert cancelled == ["sleep-token"]
    assert env["meta"].get("enter_standby") is True


def test_a_no_to_the_question_is_still_a_no_not_a_rest(monkeypatch):
    """「不用了」 is a rest word and an answer; with a question waiting it answers it."""
    _waiting(monkeypatch, _pending())
    seen = []
    monkeypatch.setattr(router, "_handle_pending_confirmation",
                        lambda message, cid, source, pending: seen.append(message) or {
                            "status": "已完成", "friendly_message": "好，不做了。", "steps": [],
                            "confirmation": None, "context_update": {}, "meta": {"reason": "declined"}})

    env = router.handle_chat("不用了", "rest-test")

    assert seen == ["不用了"]
    assert env["meta"]["reason"] == "declined"


def test_a_rest_the_orb_took_by_itself_withdraws_it_too(monkeypatch):
    cancelled = _waiting(monkeypatch, _pending())

    out = chat_api.chat_record(chat_api.RecordRequest(conversation_id="rest-test", messages=[
        chat_api.RecordedTurn(role="user", content="待機"),
        chat_api.RecordedTurn(role="assistant", content="沒問題，我先退到幕後，叫名字我就上場。"),
    ]))

    assert out["ok"] and cancelled == ["sleep-token"]


def test_a_greeting_the_orb_answered_leaves_the_question_waiting(monkeypatch):
    cancelled = _waiting(monkeypatch, _pending())

    chat_api.chat_record(chat_api.RecordRequest(conversation_id="rest-test", messages=[
        chat_api.RecordedTurn(role="user", content="你好"),
        chat_api.RecordedTurn(role="assistant", content="我在，請說。"),
    ]))

    assert cancelled == []


def test_the_power_tool_says_whose_standby_a_bare_word_means():
    from app.tools import registry

    registry.ensure_loaded()
    spec = registry.get("system_power")
    assert "voice_switch" in spec.description and "待機" in spec.description
