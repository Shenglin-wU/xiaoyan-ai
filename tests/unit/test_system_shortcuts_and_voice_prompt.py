"""「幫我關閉語音提示」 was answered by pressing Ctrl+Win+Enter (Windows Narrator)
with no question asked. 語音提示 is the assistant's own voice, handled locally, and
a shortcut that switches a Windows feature is confirmed first."""
from __future__ import annotations

import pytest

from app.agent import safety, voice_control_intent as vci


@pytest.mark.parametrize("text", ["幫我關閉語音提示", "關閉你的語音提示", "把語音提示關掉",
                                  "關閉提示音", "關閉語音播報"])
def test_its_voice_prompts_mean_its_own_voice(text):
    assert vci.classify(text) == vci.MUTE


def test_turning_voice_prompts_back_on_and_ordinary_sentences():
    assert vci.classify("開啟語音提示") == vci.UNMUTE
    assert vci.classify("幫我關閉你的語音常駐") == vci.DISABLE
    assert vci.classify("幫我寫一份語音提示的說明") is None


@pytest.mark.parametrize("key", ["ctrl+win+enter", "Win+Ctrl+Enter", "control+windows+enter",
                                 "win+l", "ctrl+alt+delete"])
def test_system_feature_shortcuts_ask_first(key):
    verdict = safety.evaluate("desktop_press_key", {"key": key})
    assert verdict["requires_confirmation"] and verdict["reason"] == "system_feature_shortcut"
    assert verdict["summary"]


@pytest.mark.parametrize("key", ["win+d", "ctrl+c", "enter", "win"])
def test_ordinary_shortcuts_are_not_held_up(key):
    assert safety.evaluate("desktop_press_key", {"key": key})["reason"] != "system_feature_shortcut"


def test_both_word_orders_of_standing_listening():
    """「幫我關閉你的常駐語音」 was taken as 「stop the task」 and had to be said again."""
    assert vci.classify("幫我關閉你的常駐語音") == vci.DISABLE
    assert vci.classify("開啟常駐語音") == vci.ENABLE


@pytest.mark.parametrize("text,standby", [
    ("幫我關閉語音常駐並且待機", True), ("關閉語音常駐然後待機", True),
    # Speech recognition cut the end off: 「…並且待機」 arrived as 「…並且帶」, nothing
    # matched, and the AI carried on with the previous search instead of stopping.
    ("幫我關閉語音常駐並且帶", False), ("關閉語音常駐然後", False),
])
def test_a_cut_off_ending_still_turns_listening_off(text, standby):
    env = vci.answer(text)
    assert vci.classify(text) == vci.DISABLE
    assert env["meta"]["voice_input_action"] == vci.DISABLE
    assert env["meta"]["enter_standby"] is standby


def test_a_cut_sentence_that_is_not_a_voice_command_is_left_alone():
    assert vci.classify("幫我查天氣然後") is None
