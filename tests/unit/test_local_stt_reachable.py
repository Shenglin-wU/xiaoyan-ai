"""Local speech-to-text was installed nowhere and spoken back in the wrong script.

Two implementations of the same engine existed: the desktop orb loaded
faster-whisper from the main environment and worked, while the STT registry's
local provider looked for an isolated venv that no installer ever created — so
`local_stt` reported unavailable on every machine. Sharing the one installation
made it reachable, which then exposed that Whisper writes Simplified Chinese
while every rule that reads a transcript is written in Traditional.
"""

from __future__ import annotations

from pathlib import Path

from app.interfaces.input import voice_input

VOICE_INPUT = Path("app/interfaces/input/voice_input.py")
BRIDGE = Path("app/voice/stt/whisper_bridge.py")


class _Stub:
    def __init__(self, name, text):
        self.name = name
        self._text = text
        self.calls = 0

    def transcribe(self, audio, **kwargs):
        self.calls += 1
        return {"ok": True, "text": self._text, "confidence": 0.9, "language": "zh"}


def _run(monkeypatch, providers):
    from app.voice.stt import registry

    monkeypatch.setattr(registry, "available_providers", lambda *a, **k: tuple(providers))
    return voice_input.transcribe_audio(b"x", language="zh-TW",
                                        filename="a.wav", content_type="audio/wav")


def test_a_simplified_transcript_comes_back_traditional(monkeypatch):
    """「帮我」 never matches 「幫我」, so a spoken command was unroutable."""
    result = _run(monkeypatch, [_Stub("gemini_cloud_stt", "小言，帮我查一下天气")])
    assert result["ok"] is True
    assert "幫我查一下天氣" in result["text"]
    assert "帮" not in result["text"]


def test_the_conversion_covers_the_ranked_candidates_too(monkeypatch):
    result = _run(monkeypatch, [_Stub("gemini_cloud_stt", "帮我打开设定")])
    for candidate in result["candidates"]:
        assert "帮" not in candidate["text"]


def test_local_whisper_is_not_raced_against_the_cloud(monkeypatch):
    """It reloads the model per call — 5.3s measured for a short clip — so it can
    never win the 3.5s race, and racing it would burn a full model load on every
    utterance for a result that is always thrown away."""
    cloud = _Stub("gemini_cloud_stt", "今天天氣如何")
    local = _Stub("local_stt", "今天天气如何")
    result = _run(monkeypatch, [cloud, local])
    assert result["ok"] is True
    assert cloud.calls == 1
    assert local.calls == 0, "local STT must not run while the cloud answered"


def test_local_whisper_answers_when_nothing_else_can(monkeypatch):
    """Offline is exactly when a slow local transcript is worth waiting for."""
    class _Dead(_Stub):
        def transcribe(self, audio, **kwargs):
            self.calls += 1
            raise RuntimeError("offline")

    cloud = _Dead("gemini_cloud_stt", "")
    local = _Stub("local_stt", "今天天气如何")
    result = _run(monkeypatch, [cloud, local])
    assert local.calls == 1
    assert result["ok"] is True
    assert result["provider"] == "local_stt"
    assert "今天天氣如何" in result["text"]


def test_the_bridge_does_not_claim_an_engine_it_cannot_run():
    """Falling back to the current interpreter is only honest if faster_whisper is
    actually importable there."""
    source = BRIDGE.read_text(encoding="utf-8")
    assert 'find_spec("faster_whisper")' in source


def test_one_model_download_serves_both_paths():
    """The bridge used a private cache the installer never fills; the orb's cache is
    the one that gets populated."""
    source = BRIDGE.read_text(encoding="utf-8")
    assert 'paths.DATA_ROOT / "whisper_models"' in source


def test_an_explicit_interpreter_override_is_taken_at_its_word(monkeypatch, tmp_path):
    """Found by review. The override means the caller has prepared an environment
    and is saying so; applying the shared-install model heuristic to it broke that
    contract. The existing test for it only passed in a full run — in isolation it
    failed, so the suite was hiding the regression."""
    from app import paths
    from app.voice.stt import whisper_bridge

    monkeypatch.setattr(paths, "DATA_ROOT", tmp_path)
    interpreter = tmp_path / "python.exe"
    interpreter.write_text("")
    monkeypatch.setenv("XIAOYAN_WHISPER_PYTHON", str(interpreter))
    assert whisper_bridge.engine_available() is True


def test_an_interrupted_download_is_not_a_usable_model(monkeypatch, tmp_path):
    """Found by review. A folder existing was the whole check, so a half-finished
    download would still have claimed an offline engine.

    This also covers what the first attempt got wrong: reporting available
    whenever faster_whisper merely imported, which claimed a local STT that
    would then have to fetch a model over the network on first use."""
    from app import paths
    from app.voice.stt import whisper_bridge

    monkeypatch.setattr(paths, "DATA_ROOT", tmp_path)
    monkeypatch.delenv("XIAOYAN_WHISPER_PYTHON", raising=False)
    monkeypatch.delenv("XIAOYAN_WHISPER_HF_HOME", raising=False)

    shell = tmp_path / "whisper_models" / "models--Systran--faster-whisper-small"
    shell.mkdir(parents=True)
    assert whisper_bridge.engine_available() is False

    blob = shell / "snapshots" / "abc123"
    blob.mkdir(parents=True)
    (blob / "model.bin").write_text("x")
    assert whisper_bridge.engine_available() is True
