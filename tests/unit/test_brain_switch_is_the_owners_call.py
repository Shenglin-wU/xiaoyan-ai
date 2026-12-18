"""小言 does not change brains by itself.

「我要他還是用 google 大腦 不要自動切換 要切換要問 還有切換提示只要顯示一次
使用者要他切回去就切回去」 — with the Gemini project over its spending cap, every
turn silently failed over to OpenAI and repeated the same banner.
"""
from __future__ import annotations

from app.agent import brain_switch_intent as bsi


def test_a_bare_yes_counts_only_while_an_offer_is_open():
    assert bsi.classify("好") is None
    assert bsi.classify("好", offer_pending=True) == bsi.APPROVE
    assert bsi.classify("可以", offer_pending=True) == bsi.APPROVE


def test_naming_another_brain_is_an_approval_on_its_own():
    assert bsi.classify("改用 OpenAI") == bsi.APPROVE
    assert bsi.classify("先切到 ChatGPT") == bsi.APPROVE


def test_going_back_is_always_understood():
    assert bsi.classify("切回原本的大腦") == bsi.REVERT
    assert bsi.classify("用回 Google") == bsi.REVERT
    assert bsi.classify("切回去", switch_active=True) == bsi.REVERT
    assert bsi.classify("切回去") is None, "an ordinary 切回去 is not about the brain"


def test_ordinary_sentences_are_left_alone():
    for text in ("幫我查天氣", "換一首歌", "把音量切回去", "好的，那我去吃飯了"):
        assert bsi.classify(text, offer_pending=True, switch_active=True) is None, text
