"""「把音樂關掉」 was chat and the music kept playing."""
from __future__ import annotations

from app.agent import media_control as mc, standby_intent


def test_what_counts_as_playback_control():
    assert mc.parse("把音樂關掉") == {"action": "pause", "standby": False, "hint": ""}
    assert mc.parse("對把音樂關掉進入待機狀態") == {"action": "pause", "standby": True, "hint": ""}
    assert mc.parse("暫停音樂")["action"] == "pause"
    assert mc.parse("下一首")["action"] == "next"
    assert mc.parse("上一首")["action"] == "previous"
    assert mc.parse("關掉音樂然後幫我查天氣") is None
    assert mc.parse("幫我開啟YouTube播放音樂") is None
    assert mc.parse("幫我寫一首關於音樂的詩") is None


def test_pause_is_pressed_only_on_real_sound_and_checked():
    pressed = []
    states = iter([True, False])
    out = mc.run("pause", playing=lambda: next(states), press=lambda k: pressed.append(k) or True,
                 settle_s=0)
    assert pressed == ["media_play_pause"] and out["verified"] and out["ok"]


def test_silence_is_not_toggled_into_playback():
    pressed = []
    out = mc.run("pause", playing=lambda: False, press=lambda k: pressed.append(k) or True, settle_s=0)
    assert pressed == [] and "沒有聲音" in out["message"]


def test_still_loud_after_pausing_is_said_honestly():
    out = mc.run("pause", playing=lambda: True, press=lambda k: True, settle_s=0)
    assert not out["ok"] and "還有聲音" in out["message"]


def test_music_words_are_work_not_a_bare_standby():
    assert not standby_intent.is_standby("對把音樂關掉進入待機狀態")
    assert standby_intent.is_standby("先待機吧")


def test_standby_tail_is_carried(monkeypatch):
    monkeypatch.setattr(mc, "run", lambda action, **k: {"ok": True, "verified": True,
                                                         "message": "音樂已經暫停了。"})
    out = mc.handle("把音樂關掉進入待機", "BOSS")
    assert out["standby"] and "待機" in out["message"] and "暫停" in out["message"]


def test_the_orb_lets_a_music_standby_sentence_through_while_music_plays():
    from types import SimpleNamespace

    from app.orb import voice_native as V

    playing = SimpleNamespace(media_playing=lambda: True)
    assert not V._media_playing_blocks(playing, "對把音樂關掉進入待機狀態")
    assert V._media_playing_blocks(playing, "待到天荒地老的愛情")
