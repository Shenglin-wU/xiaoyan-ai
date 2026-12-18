"""A video in another language (owner, 2026-10-20: 影片翻譯字幕和多國語配音).

Through the real executor on a synthetic talking clip. The ear, the translator and the
voice are stand-ins (no network in tests); the subtitle render, the dub mix, the muxing
of the new sound under the copied pictures, the .srt and the honest refusals are real.
"""

from __future__ import annotations

import json
from pathlib import Path

import av
import numpy as np
import pytest

from app import paths
from app.agent import executor
from app.tools import manifest

from tests.integration.test_video_tools import _clip

pytestmark = pytest.mark.skipif("libx264" not in av.codecs_available, reason="no H.264 encoder")

SEGMENTS = [(0.3, 1.6, "大家好，今天去台南。"), (2.0, 3.6, "這間店的牛肉湯很好喝。"), (4.0, 5.5, "下次再來。")]
ENGLISH = ["Hi everyone, today we're in Tainan.", "This shop's beef soup is great.", "See you next time."]


@pytest.fixture()
def talk(monkeypatch):
    from app.media import video_translate as vtr
    from app.tools import video as video_tool

    monkeypatch.setattr(video_tool, "_transcriber", lambda words=False: (
        lambda _wav: {"ok": True, "segments": list(SEGMENTS),
                      "words": [(s, e, t) for s, e, t in SEGMENTS] if words else []}))
    monkeypatch.setattr(vtr, "_ask_model", lambda prompt: json.dumps({"lines": ENGLISH}))
    # A one-second 880 Hz voice per line (the real one is Microsoft's neural voice).
    monkeypatch.setattr(vtr, "speak", lambda text, voice: (
        0.4 * np.sin(2 * np.pi * 880 * np.arange(48000) / 48000)).astype("float32"))
    folder = paths.UPLOADS_PATH / "video_translate"
    folder.mkdir(parents=True, exist_ok=True)
    return _clip(folder / "talk.mp4", 6, (60, 120, 180))


def _tone_level(path: Path, at: float, hz: float) -> float:
    from app.media.video_editor import _audio_chunks

    x = np.concatenate([c.mean(axis=0) for c in _audio_chunks(path)])
    piece = x[int(at * 48000): int(at * 48000) + 4800]
    spectrum = np.abs(np.fft.rfft(piece))
    freqs = np.fft.rfftfreq(piece.size, 1 / 48000)
    return float(spectrum[np.argmin(np.abs(freqs - hz))])


def test_english_subtitles_and_dub_with_an_srt(talk):
    r = executor.run_tool("video_translate", {"path": str(talk), "language": "英語", "dub": True},
                          confirmed=False)
    assert r.success and r.verified, r.error_message
    out = Path(r.data["local_path"])
    assert out.exists() and "_英文字幕配音" in out.stem and out.suffix == ".mp4"
    srt = Path(r.data["extra_files"][0]["local_path"]).read_text(encoding="utf-8")
    assert "00:00:02,000 --> 00:00:03,600" in srt and "beef soup" in srt
    # The dub (880 Hz) speaks over the original (440 Hz), which is kept underneath.
    assert _tone_level(out, 2.3, 880) > 3 * _tone_level(out, 2.3, 440) > 0
    assert _tone_level(out, 3.8, 440) > _tone_level(out, 2.3, 440)   # back up between lines
    assert "翻成英文了（3 句）" in r.summary and "3/3 句都配上了" in r.summary
    manifest.record([{"tool_name": "video_translate",
                      "test_name": "test_english_subtitles_and_dub_with_an_srt", "passed": True}])


def test_subtitles_only_keeps_the_original_voice(talk):
    r = executor.run_tool("video_translate", {"path": str(talk), "language": "英文"}, confirmed=False)
    assert r.success and r.verified, r.error_message
    out = Path(r.data["local_path"])
    assert not r.data["dubbed"] and _tone_level(out, 2.3, 440) > 0
    assert _tone_level(out, 2.3, 880) < _tone_level(out, 2.3, 440)


def test_unknown_language_and_a_broken_translation_are_said_not_faked(talk, monkeypatch):
    from app.media import video_translate as vtr

    r = executor.run_tool("video_translate", {"path": str(talk), "language": "克林貢語"}, confirmed=False)
    assert not r.success and "可以選" in r.error_message
    monkeypatch.setattr(vtr, "_ask_model", lambda prompt: json.dumps({"lines": ENGLISH[:2]}))
    r = executor.run_tool("video_translate", {"path": str(talk), "language": "日文"}, confirmed=False)
    assert not r.success and r.error_type == "translate_failed"


def test_a_line_too_long_to_dub_is_said_shorter_and_shown_shorter(talk, monkeypatch):
    """Sentence 2 has 1.6 s (2.0-3.6) before the next one; its translation takes ~4 s
    to say, more than 1.5x can fit. The model is asked once to shorten it, and the
    subtitles and the .srt show the line that is heard."""
    from app.media import video_translate as vtr

    long_line = "This little shop serves a beef soup that honestly tastes incredibly good every single time."
    asked = []

    def ask(prompt):
        asked.append(prompt)
        if "改短" in prompt:
            return json.dumps({"lines": ["Great beef soup here."]})
        return json.dumps({"lines": [ENGLISH[0], long_line, ENGLISH[2]]})

    monkeypatch.setattr(vtr, "_ask_model", ask)
    # About 0.045 s a character, like a neural voice.
    monkeypatch.setattr(vtr, "speak", lambda text, voice: (
        0.4 * np.sin(2 * np.pi * 880 * np.arange(int(len(text) * 0.045 * 48000)) / 48000)).astype("float32"))
    # German: the English translation of the same talk is already kept from the tests above.
    r = executor.run_tool("video_translate", {"path": str(talk), "language": "德文", "dub": True},
                          confirmed=False)
    assert r.success, r.error_message
    assert sum("改短" in p for p in asked) == 1
    srt = Path(r.data["extra_files"][0]["local_path"]).read_text(encoding="utf-8")
    assert "Great beef soup here." in srt and long_line not in srt
    assert "1 句翻譯太長講不完，請 AI 改短了" in r.summary
