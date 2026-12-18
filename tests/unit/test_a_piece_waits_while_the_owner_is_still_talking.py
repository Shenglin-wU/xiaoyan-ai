"""「我還沒說完 他就切斷」

Installed log, 2026-11-14 18:12:40 (0.1.96): 「我要你每天早上十點幫我發最新的新聞」 was
recognised while the owner was already saying 「然後是跟房地產相關的」 (3.7 s of it). The
held piece waited for the sound to stop for 2.5 s at most - the limit that keeps music
from holding a command for a minute - and was sent in the middle of the owner's own
sentence. While it is the owner who is still talking, the piece waits for him.
"""
from __future__ import annotations

import queue
import time

import pytest

from app.orb import voice_native as V


@pytest.fixture
def voice(tmp_path):
    sent = []
    v = V.NativeVoice(str(tmp_path / "models"), "", lambda *a: sent.append(a[0]), lambda: "小言",
                      lambda s: None)
    v.sent, v.logged = sent, []
    v._log = v.logged.append
    v._stt_q = queue.Queue()
    return v


def _held(v, text, seconds_ago):
    v._pending = [text]
    v._pending_first_t = time.time() - seconds_ago
    v._pending_t = time.time() - seconds_ago


def test_the_first_half_waits_while_the_owner_says_the_rest(voice, monkeypatch):
    _held(voice, "我要你每天早上十點幫我發最新的新聞", 3.0)      # past the old 2.5 s limit
    voice._speech_active = True
    monkeypatch.setattr(voice, "_the_owner_is_still_talking", lambda: True)   # the voiceprint: it is the owner
    voice._maybe_dispatch_pending()
    assert voice.sent == [] and voice._pending
    assert any("still saying the rest" in line for line in voice.logged)


def test_it_goes_out_whole_once_he_has_finished(voice, monkeypatch):
    _held(voice, "我要你每天早上十點幫我發最新的新聞", 3.0)
    voice._speech_active = True
    monkeypatch.setattr(voice, "_the_owner_is_still_talking", lambda: True)
    voice._maybe_dispatch_pending()
    voice._pending.append("然後是跟房地產相關的")                # the rest was recognised
    voice._speech_active = False
    voice._pending_t = time.time() - (V.MERGE_QUIET_S + 0.3)
    voice._maybe_dispatch_pending()
    assert len(voice.sent) == 1
    assert "發最新的新聞" in voice.sent[0] and "房地產相關的" in voice.sent[0]


def test_music_or_someone_else_does_not_hold_a_command(voice, monkeypatch):
    """The old limit stands for sound that is not the owner's."""
    _held(voice, "幫我查明天台北的天氣", 3.0)
    voice._speech_active = True
    monkeypatch.setattr(voice, "_the_owner_is_still_talking", lambda: False)
    voice._maybe_dispatch_pending()
    assert voice.sent == ["幫我查明天台北的天氣"]


def test_the_wait_for_the_owner_is_bounded(voice, monkeypatch):
    _held(voice, "幫我查明天台北的天氣", V.OWNER_STILL_TALKING_MAX_S + 0.5)
    voice._speech_active = True
    monkeypatch.setattr(voice, "_the_owner_is_still_talking", lambda: True)
    voice._maybe_dispatch_pending()
    assert voice.sent == ["幫我查明天台北的天氣"]


def test_a_finished_sentence_is_not_slowed(voice, monkeypatch):
    """Nobody talking: the sentence goes after the usual short quiet, as before."""
    asked = []
    monkeypatch.setattr(voice, "_the_owner_is_still_talking", lambda: asked.append(1) or True)
    _held(voice, "幫我查明天台北的天氣", V.MERGE_QUIET_S + 0.2)
    voice._speech_active = False
    voice._maybe_dispatch_pending()
    assert voice.sent == ["幫我查明天台北的天氣"] and asked == []


def test_someone_who_keeps_being_cut_is_waited_for_a_little_longer(voice):
    _held(voice, "幫我查明天台北的天氣", V.MERGE_QUIET_S + 0.1)
    voice._speech_active = False
    voice._pace = 1.5
    voice._maybe_dispatch_pending()
    assert voice.sent == []                                    # 0.7 s is not yet 0.9 s
    voice._pending_t = time.time() - (V.MERGE_QUIET_S * 1.5 + 0.1)
    voice._maybe_dispatch_pending()
    assert voice.sent == ["幫我查明天台北的天氣"]


def test_a_quick_talker_is_not_sent_sooner_than_before(voice):
    _held(voice, "幫我查明天台北的天氣", V.MERGE_QUIET_S * 0.8)
    voice._speech_active = False
    voice._pace = 0.7
    voice._maybe_dispatch_pending()
    assert voice.sent == []


def test_a_sentence_sent_too_soon_teaches_the_waits(voice):
    from app.voice import speaking_pace

    speaking_pace.reset_for_tests()
    before = speaking_pace.scale()
    voice.note_sent_too_soon()
    assert speaking_pace.scale() > before and voice._pace == speaking_pace.scale()
    assert any("sent too soon" in line for line in voice.logged)
    speaking_pace.reset_for_tests()


def test_a_busy_microphone_with_nothing_to_tell_by_holds_nothing(voice):
    """Sound, but too little of it to say whose: the old limit stands."""
    _held(voice, "播一首歌", 3.0)
    voice._speech_active = True
    assert voice._the_owner_is_still_talking() is False
    voice._maybe_dispatch_pending()
    assert voice.sent == ["播一首歌"]


def test_the_owners_voice_in_what_is_being_said_now_holds(voice, monkeypatch):
    import numpy as np

    voice._speech_active = True
    for _ in range(int(0.6 / V.BLOCK_S)):
        voice._live_frames.append(np.zeros(int(V.SR * V.BLOCK_S), dtype=np.float32))
    monkeypatch.setattr(voice, "_owner_verdict", lambda audio: {"owner": True, "score": 0.6})
    assert voice._the_owner_is_still_talking() is True
    monkeypatch.setattr(voice, "_owner_verdict", lambda audio: {"owner": False, "score": 0.1})
    assert voice._the_owner_is_still_talking() is False
    voice.media_playing = lambda: True
    monkeypatch.setattr(voice, "_owner_verdict", lambda audio: {"owner": True, "score": 0.6})
    assert voice._the_owner_is_still_talking() is False
