"""「關閉你自己的聆聽」 / 「關閉自己的語音」 did nothing."""
from __future__ import annotations

import pytest

from app.agent import voice_control_intent as v


@pytest.mark.parametrize("said,action", [
    ("關閉你自己的聆聽", v.DISABLE), ("不要再聽了", v.DISABLE), ("幫我關閉聆聽", v.DISABLE),
    ("把語音關掉", v.DISABLE), ("恢復聆聽", v.ENABLE), ("關閉麥克風", v.DISABLE),
    ("關閉自己的語音", v.MUTE), ("你不用出聲", v.MUTE), ("小言你不用出聲", v.MUTE),
    ("把語音回覆關掉", v.MUTE), ("不要講話", v.MUTE), ("開啟語音回覆", v.UNMUTE),
    ("打開你的聲音", v.UNMUTE),
])
def test_what_people_say_is_understood(said, action):
    assert v.classify(said) == action


@pytest.mark.parametrize("said", ["關閉LINE", "不要講話太大聲", "幫我關掉音樂", "你說話好好聽"])
def test_other_sentences_are_left_alone(said):
    assert v.classify(said) is None


def test_muting_says_how_to_undo_it():
    env = v.answer("關閉自己的語音")
    assert env["meta"]["voice_output_action"] == v.MUTE
    assert "開啟語音回覆" in env["friendly_message"]
