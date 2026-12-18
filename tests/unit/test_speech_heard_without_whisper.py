"""Subtitles from speech on a computer without the local Whisper engine.

Owner, 2026-10-09: 「小言是否可以讀取影片內使用者講的文字幫忙上字幕？」 - only with Whisper,
which a new install does not have. Without it the sound is heard by Gemini
(app/media/cloud_speech.py), checked, and songs playing in the room are not subtitled.
"""

from __future__ import annotations

import json
import wave

import numpy as np

from app.media import cloud_speech
from app.media import video_transcript as vt


def _wav(path, seconds):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16_000)
        w.writeframes(np.zeros(int(seconds * 16_000), np.int16).tobytes())


def test_sentences_are_kept_only_where_they_fit():
    answer = [{"start": 1.0, "end": 2.5, "text": "大家好"},
              {"start": 2.0, "end": 3.0, "text": "重疊的"},          # starts inside the last: clipped
              {"start": 5.0, "end": 4.0, "text": "倒過來"},
              {"start": 70.0, "end": 72.0, "text": "超出這段"},
              {"start": 8.0, "end": 9.0, "text": "Kiss me", "kind": "歌詞"},
              {"start": 10.0, "end": 11.0, "text": ""}]
    assert cloud_speech.clean(answer, 60.0, 120.0) == [(61.0, 62.5, "大家好"), (62.5, 63.0, "重疊的")]
    assert cloud_speech.clean({"segments": [{"start": 0, "end": 1, "text": "嗨"}]}, 0, 10) == [(0.0, 1.0, "嗨")]
    assert cloud_speech.clean("not json", 0, 10) == []


def test_word_times_share_the_sentence():
    words = cloud_speech.spread_words([(1.0, 2.0, "你好，OK 嗎？")])
    # Marks ride on the character before them (they do not take time of their own), so
    # the subtitle breaker can see where a clause and a sentence end.
    assert [w[2] for w in words] == ["你", "好，", "OK", "嗎？"]
    assert words[0][0] == 1.0 and words[-1][1] == 2.0


def test_a_sentence_without_a_mark_still_ends_a_line():
    words = cloud_speech.spread_words([(0.0, 1.0, "可是他們很恩愛耶"), (1.05, 2.0, "說要一起買房子")])
    assert words[7][2] == "耶，"
    from app.media import motion_graphics as mg

    chunks = mg.karaoke_chunks(words, max_chars=7)
    assert [c["text"] for c in chunks][-1] == "說要一起買房子"
    assert not any(c["text"].startswith("耶") for c in chunks)


def test_saved_words_get_their_marks_back_from_the_sentences():
    segments = [[0.0, 1.0, "真假？可是"], [1.0, 2.0, "名字呢"]]
    words = [[0.1 * i, 0.1 * i + 0.1, ch] for i, ch in enumerate("真假可是名字呢")]
    got = cloud_speech.punctuated(words, segments)
    assert [w[2] for w in got] == ["真", "假？", "可", "是，", "名", "字", "呢，"]
    # Words that do not line up with the sentences are left exactly as they were.
    assert cloud_speech.punctuated(words, [[0.0, 2.0, "完全不同"]]) == words


def test_long_sound_is_heard_in_pieces_on_one_clock(tmp_path):
    wav = tmp_path / "s.wav"
    _wav(wav, 130)
    asked = []

    def ask(piece, prompt):
        asked.append(prompt)
        return json.dumps([{"start": 2.0, "end": 3.0, "text": "這裡說話"}])

    heard = cloud_speech.transcriber(words=True, ask=ask)(str(wav))
    assert heard["ok"] and heard["approx_words"] and len(asked) == 3
    assert [s[0] for s in heard["segments"]] == [2.0, 62.0, 122.0]
    assert "第 60 秒" in asked[1]


def test_a_failed_hearing_is_said_not_invented(tmp_path):
    wav = tmp_path / "s.wav"
    _wav(wav, 5)

    def broken(piece, prompt):
        raise TimeoutError

    assert cloud_speech.transcriber(ask=broken)(str(wav)) == {
        "ok": False, "error": "cloud_transcribe_failed:TimeoutError"}
    assert cloud_speech.transcriber(ask=lambda p, q: None)(str(wav))["ok"] is False
    assert cloud_speech.transcriber(ask=lambda p, q: "聽不懂")(str(wav))["error"] == "cloud_transcribe_unreadable"


def test_without_whisper_the_cloud_ear_is_used(monkeypatch):
    from app.voice.stt import whisper_bridge

    monkeypatch.setattr(whisper_bridge, "engine_available", lambda: False)
    monkeypatch.setattr(cloud_speech, "available", lambda: True)
    assert vt.default_transcriber() is not None
    monkeypatch.setattr(cloud_speech, "available", lambda: False)
    assert vt.default_transcriber() is None


def test_words_follow_the_voice_not_an_even_share(tmp_path):
    """A sentence with a pause inside: the characters sit on the voiced parts, the
    edges snap to where the voice is, and every time is a plain float (it is cached as
    JSON)."""
    rate = 16000
    voice = (np.sin(np.linspace(0, 400 * np.pi, rate)) * 12000).astype(np.int16)
    silence = np.zeros(rate, np.int16)
    wav = tmp_path / "v.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.concatenate([silence[:rate // 2], voice, silence, voice, silence[:rate // 2]]).tobytes())
    voiced = cloud_speech.voiced_frames(str(wav))
    a, b = cloud_speech._snap(0.2, 3.8, voiced)
    assert abs(a - 0.5) < 0.1 and abs(b - 3.5) < 0.1 and type(a) is float
    words = cloud_speech.spread_words([(a, b, "一二三四")], voiced)
    assert all(type(x[0]) is float for x in words)
    assert not any(1.6 < (x[0] + x[1]) / 2 < 2.4 for x in words)      # nothing in the pause
