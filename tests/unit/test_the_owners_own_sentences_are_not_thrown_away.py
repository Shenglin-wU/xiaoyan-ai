"""From the installed copy's voice log (read 2026-11-11): of 332 sentences the voiceprint
vouched for as the owner's, eleven were answered 「沒有辨識清楚，請再說一次」 - five as
「English where Mandarin was spoken」, six as 「background noise」 (three of those were one
character, and rightly dropped).

The first rule is for a recogniser that translated Mandarin into English; it also caught
any Chinese instruction naming a program or a singer. The second is for a recogniser
making words out of a room; a voice the voiceprint knows is not a room.
"""

from __future__ import annotations

import pytest

from app.voice import acceptance
from app.voice import transcript_filter as tf


def _decide(text: str, *, owner: bool = False, hint: str = "") -> acceptance.VoiceDecision:
    return acceptance.decide_candidates(
        [], fallback_text=text, context_entities=(), wake_name="小言", active_conversation=True,
        wake_matched=False, avg_logprob=-0.25, no_speech_prob=0.05, confidence=0.9,
        audio_duration_s=2.0, peak=0.08, trusted_provider=True, owner_voice=owner, language_hint=hint)


@pytest.mark.parametrize("said", [
    "幫我打開 Illustrator",
    "打開 Photoshop",
    "播放 Taylor Swift 的歌",
    "幫我開 Lightroom",
    "搜尋 Bluetooth headphones",
    "打開 Visual Studio Code",
    "用 Illustrator 開這個檔案",
    "開 Spotify",
    "播 Coldplay",
])
def test_a_chinese_instruction_naming_something_in_english_is_heard(said):
    assert tf.mandarin_compatibility(said, wake_name="小言")["ok"]
    assert _decide(said).status == "accepted"


@pytest.mark.parametrize("said,reason", [
    ("Please open the browser for me", "likely_english_translation"),          # Mandarin, translated
    ("幫我 open the door please thank you very much", "latin_dominates_mandarin"),
    ("的 unbelievable performance tonight", "latin_dominates_mandarin"),       # one stray character
    ("time", "ambiguous_single_english_guess"),
])
def test_english_where_mandarin_was_spoken_is_still_refused(said, reason):
    assert tf.mandarin_compatibility(said, wake_name="小言")["reason"] == reason


def test_english_the_recogniser_tagged_as_english_is_still_english():
    assert _decide("Please open the browser for me", hint="en").status == "accepted"


@pytest.mark.parametrize("said", [
    "小言 小言 小言 你有聽到嗎",                    # the name called three times
    "等一下啦等一下啦等一下啦",                     # the same words said again and again
    "那個 就是 我 想 說 明天 的 會 要 改 到 後天 好 了",   # fast speech heard as many short pieces
])
def test_what_the_owner_really_said_is_not_called_noise(said):
    assert tf.looks_like_noise(said, wake_name="小言"), "to a voice nobody vouches for, it reads as noise"
    assert _decide(said).status != "accepted"
    assert _decide(said, owner=True).status == "accepted"


@pytest.mark.parametrize("said", ["", "嗯", "嗯嗯嗯嗯", "啊", "的"])      # 「好」 is an answer: see test_said_to_someone_else
def test_what_cannot_be_a_sentence_is_noise_whoever_says_it(said):
    assert tf.looks_like_noise(said, wake_name="小言", trusted_voice=True)
