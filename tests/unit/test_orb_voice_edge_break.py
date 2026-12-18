"""The neural voice rests after failing, so replies are read by the Windows voice at once.

On 2026-10-14 the service began refusing edge-tts 7.2.8 (HTTP 403): every sentence
tried the neural voice up to four times before the Windows voice spoke, and the owner
heard a reply come out late or not at all. The requirement is now edge-tts>=7.3.1.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.orb import voice_out


@pytest.fixture(autouse=True)
def _fresh_break():
    voice_out._EDGE_BREAK.update(fails=0, until=0.0)
    yield
    voice_out._EDGE_BREAK.update(fails=0, until=0.0)


def test_two_failures_in_a_row_rest_the_neural_voice_for_ten_minutes():
    voice_out._edge_result(False, now=1000.0)
    assert not voice_out._edge_resting(now=1000.0), "one failure may be a blip"
    voice_out._edge_result(False, now=1001.0)
    assert voice_out._edge_resting(now=1002.0)
    assert voice_out._edge_resting(now=1001.0 + 599)
    assert not voice_out._edge_resting(now=1001.0 + 601)


def test_a_success_clears_the_count():
    voice_out._edge_result(False, now=1.0)
    voice_out._edge_result(True, now=2.0)
    voice_out._edge_result(False, now=3.0)
    assert not voice_out._edge_resting(now=4.0)


def test_while_resting_a_sentence_goes_straight_to_the_windows_voice(monkeypatch):
    calls = []
    monkeypatch.setattr(voice_out, "_edge", lambda text, g: calls.append("edge") or False)
    monkeypatch.setattr(voice_out, "_sapi", lambda text, g: calls.append("sapi"))
    monkeypatch.setattr(voice_out, "_say", lambda text, g: calls.append("say"))
    voice_out._EDGE_BREAK.update(until=10 ** 12)
    g = voice_out._gen["n"]
    assert voice_out._speak_one_chunk("今天天氣晴", g) is True
    assert calls.count("edge") == 1, "no second neural attempt while it is resting"
    assert ("sapi" in calls) or ("say" in calls)


def test_the_requirement_is_a_version_the_service_accepts():
    root = Path(__file__).resolve().parents[2]
    for name in ("requirements-runtime.txt", "requirements-voice.txt"):
        text = (root / name).read_text(encoding="ascii")
        assert "edge-tts>=7.3.1" in text, name
