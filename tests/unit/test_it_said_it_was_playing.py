"""Asked for work music four times, told each time it was starting. Nothing played.

From a real session on 09-03: 「BOSS，我現在就為您播放適合工作時聽的輕快背景音樂。」
and 「BOSS，好的！我馬上為您繼續播放工作音樂！」 — on turns where no media tool ran
and nothing was verified. The user waited, then said it had got stuck.

A promise repeated is worse than a refusal: it keeps someone waiting instead of
letting them try something else. A claim about music is checked the same way a
claim about a file already was — against whether the action ran.
"""

from __future__ import annotations

import pytest

from app.agent.completion_claim import claims_playing, correct_unbacked_play


@pytest.mark.parametrize("reply", [
    "BOSS，我現在就為您播放適合工作時聽的輕快背景音樂。",
    "BOSS，好的！我馬上為您繼續播放工作音樂！",
    "已經幫您切換過去並開始播放了！",
])
def test_a_claim_that_something_is_playing_is_recognised(reply):
    assert claims_playing(reply) is True


@pytest.mark.parametrize("reply", [
    "這首歌我找不到，沒有播。",
    "幫我播放工作音樂",              # the user's own words, not a claim
    "要播哪一首？跟我說名字就好。",
])
def test_not_every_sentence_about_music_is_a_claim(reply):
    assert claims_playing(reply) is False


def test_an_unbacked_claim_is_corrected():
    corrected = correct_unbacked_play("我馬上為您繼續播放工作音樂！", media_verified=False)
    assert "沒有真的播出來" in corrected
    assert "你再跟我說一次" in corrected, "and it offers the next step"


def test_a_verified_play_is_left_alone():
    reply = "已經幫您切換過去並開始播放了！"
    assert correct_unbacked_play(reply, media_verified=True) == reply


def test_a_late_look_spares_a_true_claim(monkeypatch):
    """The turn's own check ran right after the click (an ad was showing); the news
    video was playing by the end, and the reply was told it was not (owner,
    2026-10-14). One more look decides - only when the turn tried to play something."""
    from app.agent import router

    tried = {"steps": [{"tool": "browser_click_candidate", "verified": True},
                       {"tool": "browser_verify_media", "verified": False}]}
    assert router._tried_to_play(tried)
    assert not router._tried_to_play({"steps": [{"tool": "web_search", "verified": True}]})
    calls = []
    monkeypatch.setattr("app.agent.executor.run_tool",
                        lambda name, args, confirmed=False: calls.append(name)
                        or type("R", (), {"verified": True})())
    assert router._playing_now() is True and calls == ["browser_verify_media"]
