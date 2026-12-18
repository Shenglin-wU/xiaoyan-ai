"""It reported that it could not hear, an hour after it heard.

/api/capabilities said voice_input was unavailable and 小言 told its owner
「語音輸入尚未穩定啟用」, while /api/voice/transcribe transcribed a .wav in 1.15s
through Gemini. select_stt considered only the local Whisper engine, which is not
installed — a second selector that had not kept up with the registry the working
path asks. Its own docstring says it serves uploaded/browser audio, which is
exactly the path that works.

A capability report that understates is not harmless: the owner does not ask for
what they are told is unavailable.
"""
from __future__ import annotations

import inspect

from app import voice as voice_module
from app.voice.stt import registry


def test_the_selector_asks_the_registry():
    source = inspect.getsource(voice_module.select_stt)
    assert "registry.available_providers()" in source
    assert "LocalSTT" not in source          # not a hand-written second list


def test_an_installed_engine_is_reported_as_available():
    available = registry.available_providers()
    selected = voice_module.select_stt()
    assert (selected is not None) == bool(available)


def test_it_still_reports_nothing_when_nothing_is_installed(monkeypatch):
    """The honest half must survive: with no engine it returns None rather than
    naming one that cannot transcribe."""
    monkeypatch.setattr(registry, "available_providers", lambda *a, **k: ())
    assert voice_module.select_stt() is None


def test_the_capability_snapshot_follows_the_selector():
    from app.agent import capabilities

    snapshot = capabilities.snapshot()
    reported = snapshot["voice_input"]["available"]
    assert reported == (voice_module.select_stt() is not None)
