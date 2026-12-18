"""A film asked to last N seconds lasts N seconds (owner, 2026-10-27: 「說約 2 分鐘就要
精準到 2 分鐘」 - the demo came out 148 s). The voices are fitted once they are spoken."""

from __future__ import annotations

import wave

import numpy as np

from app.media import video_production as vp


def _voice(path, seconds, rate=24_000):
    t = np.arange(int(seconds * rate)) / rate
    pcm = (0.3 * np.sin(2 * np.pi * 220 * t) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return path


def _scenes(tmp_path, seconds):
    out = []
    for k, s in enumerate(seconds):
        sc = vp.Scene(narration="旁白" * 5)
        sc.voice = _voice(tmp_path / f"v{k}.wav", s)
        sc.voice_seconds = vp.wav_seconds(sc.voice)
        out.append(sc)
    return out


def test_a_long_narration_is_fitted_to_the_asked_length(tmp_path):
    scenes = _scenes(tmp_path, [4.5] * 24)                  # 134.5 s laid out for 「2 分鐘」
    got = vp.fit_to_length(scenes, 120.0, ["crossfade"] * 23, 0.5)
    assert got["natural"] > 130
    assert abs(got["made"] - 120.0) <= 1 / 30 + 1e-6
    assert got["rate"] > 1.0
    assert all(sc.voice.stem.endswith("_fit") for sc in scenes)
    assert vp.laid_out_seconds(scenes, ["crossfade"] * 23, 0.5, 30) == got["made"]


def test_a_short_narration_breathes_longer(tmp_path):
    scenes = _scenes(tmp_path, [3.0] * 20)                  # 82 s laid out for 90
    got = vp.fit_to_length(scenes, 90.0, ["crossfade"] * 19, 0.5)
    assert abs(got["made"] - 90.0) <= 1 / 30 + 1e-6
    assert got["rate"] < 1.0


def test_too_far_is_said_not_stretched_without_limit(tmp_path):
    scenes = _scenes(tmp_path, [6.0] * 24)                  # ~160 s for 60 s: out of reach
    got = vp.fit_to_length(scenes, 60.0, "none", 0.5)
    assert got["rate"] == vp.FIT_FASTEST
    assert got["made"] > 61


def test_no_target_changes_nothing(tmp_path):
    scenes = _scenes(tmp_path, [4.0, 4.0])
    got = vp.fit_to_length(scenes, 0.0, "none", 0.5)
    assert got["made"] == got["natural"]
    assert all(sc.hold == 0 and not sc.voice.stem.endswith("_fit") for sc in scenes)


def test_a_revision_fits_from_the_original_voice(tmp_path):
    original = _voice(tmp_path / "v.wav", 5.0)
    once = vp.retimed_voice(original, 1.1)
    twice = vp.retimed_voice(once, 1.1)
    assert once == twice                                    # stretched from v.wav both times
    assert abs(vp.wav_seconds(twice) - 5.0 / 1.1) < 0.1


def test_the_length_asked_is_read_from_the_owners_words():
    from app.tools import video_produce as vpt

    assert vpt._asked_seconds("幫我做一支約 2 分鐘的買房影片") == 120
    assert vpt._asked_seconds("做一支兩分半的影片") == 150
    assert vpt._asked_seconds("30 秒的短影音") == 30
    assert vpt._asked_seconds("做一支影片，每段 5 秒") == 0
    assert vpt._asked_seconds("幫我寫一篇文章，約 2 分鐘讀完") == 0
