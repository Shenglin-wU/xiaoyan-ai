"""People do not ask 「這是詐騙嗎」. They paste the thing.

The scam route only fired on the question asked out loud — 「這安全嗎」, 「是詐騙嗎」
— and 「幫我看這則訊息 說我包裹地址有誤 要我點連結」, the commonest script in Taiwan,
went to the model as an ordinary turn.

The detector decides, not a second keyword list: it already knows the scripts, and
it scores zero on 「明天要寄包裹給客戶」. Being wrong here costs a paragraph of
analysis; being wrong the other way costs someone their money.
"""

from __future__ import annotations

import pytest

from app.agent import scam_check, task_complexity


@pytest.mark.parametrize("message", [
    "幫我看這則訊息 說我包裹地址有誤 要我點連結 http://bit.ly/x",
    "你的包裹地址有誤，請點擊 http://reurl.cc/abc 更新",
])
def test_pasted_material_reaches_the_scam_check(message):
    assert task_complexity.classify(message).reason == "scam_check_requested"


def test_the_question_asked_out_loud_still_works():
    assert task_complexity.classify("這個連結安全嗎").reason == "scam_check_requested"


@pytest.mark.parametrize("message", [
    "明天要寄包裹給客戶，記得地址",       # a parcel that is not a scam
    "幫我寫一篇關於詐騙防範的貼文",       # about scams, not one
    "幫我查台灣房市趨勢",
])
def test_ordinary_messages_are_not_dragged_into_a_scam_analysis(message):
    assert task_complexity.classify(message).reason != "scam_check_requested"


def test_the_trigger_is_the_detector_not_a_copy_of_its_keywords():
    """Two sources of truth for what a scam looks like would drift apart."""
    assert len(scam_check.analyse("你的包裹地址有誤，請點擊 http://reurl.cc/abc")["signals"]) >= 2
    assert scam_check.analyse("明天要寄包裹給客戶，記得地址")["signals"] == []
