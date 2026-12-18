"""「也辨識到音樂歌詞」: while other sound plays, only a named sentence (or a short
command about the playback) is a command."""
from __future__ import annotations

from types import SimpleNamespace

from app.orb import voice_native as V


def _voice(playing):
    return SimpleNamespace(media_playing=lambda: playing)


def test_lyrics_are_dropped_while_music_plays():
    assert V._media_playing_blocks(_voice(True), "作詞作曲作詛咒")
    assert V._media_playing_blocks(_voice(True), "我在夜裡想著你")


def test_a_short_playback_command_still_works():
    for said in ("把音樂關掉", "音樂關掉", "暫停", "停", "小聲一點", "下一首", "關掉音樂吧"):
        assert not V._media_playing_blocks(_voice(True), said), said


def test_nothing_is_dropped_when_nothing_plays():
    assert not V._media_playing_blocks(_voice(False), "作詞作曲作詛咒")


def test_a_broken_detector_never_blocks():
    boom = SimpleNamespace(media_playing=lambda: 1 / 0)
    assert not V._media_playing_blocks(boom, "幫我查天氣")


def test_external_sound_is_only_counted_while_小言_is_silent(monkeypatch):
    from app.audio import output_meter

    lv = output_meter.OutputLevel()
    lv.last_external_sound = 0.0
    assert not lv.external_sound_recent()
    import time
    lv.last_external_sound = time.monotonic()
    assert lv.external_sound_recent() == lv.available
