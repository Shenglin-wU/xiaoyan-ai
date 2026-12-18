"""Told 「直接講重點，不要客套」, the next answer opened with sales copy.

The preference was learned and stored ({'directness': 'direct'}) and the directive
was injected into the loop — the wiring was fine. What the directive SAID was only
「這次盡量精簡。」, so the following turn began 「不僅能提高成交率，也能讓你的專業度倍增！」
and closed by promising a 「黃金帶看行程表」. The forbidden list named 客服 phrases
(好的／沒問題／很高興幫你) and said nothing about sales copy, which is what most
people mean by 客套.
"""
from __future__ import annotations

from app.agent import persona, tone_planner


def _directive(**preference) -> str:
    return tone_planner.plan({"intent": "chat_or_unknown"}, user_text="x",
                             preference=preference)["directive"]


def test_the_preference_is_recognised():
    assert persona.detect_tone_command("直接講重點，不要客套") == {"directness": "direct"}
    assert persona.detect_tone_command("講重點") == {"directness": "direct"}


def test_direct_says_what_direct_means():
    directive = _directive(directness="direct")
    assert "第一句就給結論" in directive
    assert "不要先複述" in directive
    # The words that actually appeared in the offending reply.
    for word in ("倍增", "黃金"):
        assert word in directive, word
    assert "不要在結尾推銷" in directive


def test_an_unstated_preference_does_not_get_the_lecture():
    """A directive is guidance for this turn, not a permanent style clamp."""
    assert "第一句就給結論" not in _directive()
    assert "第一句就給結論" not in _directive(humor="more")


def test_the_base_persona_still_forbids_service_desk_phrases():
    directive = _directive()
    assert "客服" in directive
    assert "好的" in directive


def test_terse_and_direct_are_not_the_same_thing():
    """Being brief is not the same as leading with the answer; a hurried user gets
    terseness without the rest of the instruction."""
    hurried = tone_planner.plan({"intent": "chat_or_unknown"},
                                user_text="快一點 我趕時間", preference={})
    assert hurried["brevity"] == "terse"
    assert "第一句就給結論" not in hurried["directive"]
