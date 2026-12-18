"""The model must KNOW it can speak — voice-output capability in the system prompt.

Root cause of the 「我還沒學會發出聲音」 contradiction: the static SYSTEM_PROMPT listed
browser/desktop/file/clipboard but never voice, so the model improvised that it couldn't
speak (and fell back to 「先打字給你看」). These lock the dynamic, honest injection: the
voice note appears IFF a TTS backend is really available, never hardcoded.
"""

from __future__ import annotations

from app.agent import loop


class _FakeTTS:
    name = "melotts"


def test_note_present_when_tts_available(monkeypatch):
    import app.voice as voicemod
    monkeypatch.setattr(voicemod, "select_tts", lambda: _FakeTTS())
    note = loop._voice_capability_note()
    assert "會說話" in note
    assert "念出來" in note
    assert "不會發聲" in note            # explicitly tells it NOT to say this


def test_note_absent_when_no_tts(monkeypatch):
    import app.voice as voicemod
    monkeypatch.setattr(voicemod, "select_tts", lambda: None)
    assert loop._voice_capability_note() == ""


def test_note_honest_on_probe_error(monkeypatch):
    import app.voice as voicemod

    def boom():
        raise RuntimeError("probe failed")

    monkeypatch.setattr(voicemod, "select_tts", boom)
    assert loop._voice_capability_note() == ""   # never breaks the loop, never boasts


def test_static_prompt_still_omits_voice_claim():
    # The hardcoded prompt must NOT bake in a speech claim — it has to come dynamically
    # so it stays honest when no TTS backend exists.
    assert "會說話" not in loop.SYSTEM_PROMPT


def test_assembled_prompt_includes_voice_when_available(monkeypatch):
    import app.voice as voicemod
    monkeypatch.setattr(voicemod, "select_tts", lambda: _FakeTTS())
    assembled = loop.SYSTEM_PROMPT + loop._voice_capability_note()
    assert "會說話" in assembled and "瀏覽器" in assembled
