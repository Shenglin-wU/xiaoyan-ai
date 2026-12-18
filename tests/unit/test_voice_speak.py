"""Voice reply-speak wiring — /api/voice/speak + the MeloTTS daemon client (offline).

These run WITHOUT the heavy engine: the provider + daemon are mocked, so they lock the
endpoint's honest behaviour (off / no-provider / empty → JSON, success → audio bytes), the
registry-respecting provider choice, and the daemon client's guards. The REAL end-to-end
(server → MeloTTS daemon → audio for a reply) lives in tests/integration and skips when the
engine is absent.
"""

from __future__ import annotations

import wave

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.voice import runtime as voice_runtime
from app.voice.tts import melo_daemon_client


class _FakeProvider:
    name = "windows_sapi"

    def __init__(self, out_path: str):
        self._out = out_path

    def synthesize(self, text, **kw):
        # write a tiny but valid PCM wav so the endpoint can read+return it
        with wave.open(self._out, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 1600)
        return {"artifact_path": self._out, "bytes": 3244, "provider": self.name}


@pytest.fixture(autouse=True)
def _voice_reply_on():
    voice_runtime.configure(voice_reply=True)
    yield


def _client():
    return TestClient(app)


# ── endpoint: honest non-audio cases ─────────────────────────────────────────
def test_speak_empty_text_returns_json():
    r = _client().post("/api/voice/speak", json={"text": "   "})
    assert r.json() == {"ok": False, "reason": "empty_text"}


def test_speak_disabled_returns_json():
    voice_runtime.configure(voice_reply=False)
    r = _client().post("/api/voice/speak", json={"text": "你好"})
    assert r.json()["reason"] == "voice_reply_disabled"


def test_speak_no_provider_returns_json(monkeypatch):
    import app.voice as voicemod
    calls = []
    monkeypatch.setattr(voicemod, "select_tts", lambda: None)
    monkeypatch.setattr("app.voice.latency_metrics.record_response",
                        lambda **kw: calls.append(kw))
    r = _client().post("/api/voice/speak", json={"text": "你好"})
    assert r.json()["reason"] == "no_tts_provider"
    assert calls == [{
        "success": False,
        "capture_mode": "api_speak",
        "reason": "no_tts_provider",
    }]


# ── endpoint: success returns audio bytes (provider fallback path) ────────────
def test_speak_returns_audio_via_provider(monkeypatch, tmp_path):
    import app.voice as voicemod
    calls = []
    prov = _FakeProvider(str(tmp_path / "o.wav"))
    monkeypatch.setattr(voicemod, "select_tts", lambda: prov)
    monkeypatch.setattr("app.voice.latency_metrics.record_response",
                        lambda **kw: calls.append(kw))
    # daemon not available → endpoint uses the provider one-shot path
    monkeypatch.setattr(melo_daemon_client, "available", lambda: False)
    r = _client().post("/api/voice/speak", json={"text": "小言會說話了"})
    assert r.status_code == 200
    assert r.headers["content-type"] == "audio/wav"
    assert r.headers["x-tts-provider"] == "windows_sapi"
    assert len(r.content) > 44                      # > a bare wav header
    assert calls and calls[0]["success"] is True
    assert calls[0]["capture_mode"] == "api_speak"
    assert calls[0]["reason"] == "ok"
    assert calls[0]["response_to_tts_ms"] >= 0


def test_speak_accepts_non_physical_capture_mode(monkeypatch, tmp_path):
    import app.voice as voicemod
    calls = []
    prov = _FakeProvider(str(tmp_path / "o.wav"))
    monkeypatch.setattr(voicemod, "select_tts", lambda: prov)
    monkeypatch.setattr("app.voice.latency_metrics.record_response",
                        lambda **kw: calls.append(kw))
    monkeypatch.setattr(melo_daemon_client, "available", lambda: False)

    r = _client().post("/api/voice/speak",
                       json={"text": "小言會說話了", "capture_mode": "web_tts"})

    assert r.status_code == 200
    assert calls[0]["capture_mode"] == "web_tts"


def test_speak_http_endpoint_cannot_create_physical_mic_evidence(monkeypatch, tmp_path):
    import app.voice as voicemod
    calls = []
    prov = _FakeProvider(str(tmp_path / "o.wav"))
    monkeypatch.setattr(voicemod, "select_tts", lambda: prov)
    monkeypatch.setattr("app.voice.latency_metrics.record_response",
                        lambda **kw: calls.append(kw))
    monkeypatch.setattr(melo_daemon_client, "available", lambda: False)

    r = _client().post("/api/voice/speak",
                       json={"text": "小言會說話了", "capture_mode": "physical_mic"})

    assert r.status_code == 200
    assert calls[0]["capture_mode"] == "api_speak"


def test_speak_prefers_melotts_daemon_when_selected(monkeypatch, tmp_path):
    import app.voice as voicemod

    class _Melo(_FakeProvider):
        name = "melotts"

    out = tmp_path / "daemon.wav"

    def fake_daemon_synth(text, out_path, **kw):
        with wave.open(str(out), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(44100)
            w.writeframes(b"\x00\x00" * 4410)
        return {"ok": True, "out": str(out), "bytes": out.stat().st_size}

    monkeypatch.setattr(voicemod, "select_tts", lambda: _Melo(str(tmp_path / "unused.wav")))
    monkeypatch.setattr(melo_daemon_client, "available", lambda: True)
    monkeypatch.setattr(melo_daemon_client, "synthesize", fake_daemon_synth)
    r = _client().post("/api/voice/speak", json={"text": "走常駐引擎"})
    assert r.status_code == 200 and "audio" in r.headers["content-type"]
    assert r.headers["x-tts-provider"] == "melotts"


def test_speak_falls_back_when_daemon_fails(monkeypatch, tmp_path):
    """Daemon error must fall back to the one-shot provider, never fake audio/crash."""
    import app.voice as voicemod

    class _Melo(_FakeProvider):
        name = "melotts"

    monkeypatch.setattr(voicemod, "select_tts", lambda: _Melo(str(tmp_path / "fb.wav")))
    monkeypatch.setattr(melo_daemon_client, "available", lambda: True)
    monkeypatch.setattr(melo_daemon_client, "synthesize",
                        lambda *a, **k: {"ok": False, "error": "daemon_dead"})
    r = _client().post("/api/voice/speak", json={"text": "退回一次合成"})
    assert r.status_code == 200 and "audio" in r.headers["content-type"]
    assert r.headers["x-tts-provider"] == "melotts"   # fell back to provider.synthesize


# ── streaming speak endpoint (clause-by-clause) ──────────────────────────────
def _sse_events(text):
    import json
    out = []
    for ln in text.splitlines():
        if ln.startswith("data:"):
            out.append(json.loads(ln[5:].strip()))
    return out


def test_speak_stream_emits_audio_per_clause(monkeypatch, tmp_path):
    import base64
    import io
    import wave as wavemod

    import app.voice as voicemod
    counter = {"n": 0}
    calls = []

    class _ClauseProvider:
        name = "windows_sapi"

        def synthesize(self, text, **kw):
            counter["n"] += 1
            p = tmp_path / f"c{counter['n']}.wav"
            with wavemod.open(str(p), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
                w.writeframes(b"\x00\x00" * 800)
            return {"artifact_path": str(p), "bytes": 1644, "provider": self.name}

    monkeypatch.setattr(voicemod, "select_tts", lambda: _ClauseProvider())
    monkeypatch.setattr("app.voice.latency_metrics.record_response",
                        lambda **kw: calls.append(kw))
    monkeypatch.setattr(melo_daemon_client, "available", lambda: False)
    r = _client().post("/api/voice/speak/stream",
                       json={"text": "第一句話。第二句話。"})
    assert r.status_code == 200
    assert "text/event-stream" in r.headers["content-type"]
    evs = _sse_events(r.text)
    audio = [e for e in evs if e.get("event") == "audio"]
    assert len(audio) >= 2                         # one frame per clause, streamed
    # each frame's base64 decodes to a real PCM wav
    b = base64.b64decode(audio[0]["audio"])
    with wavemod.open(io.BytesIO(b), "rb") as w:
        assert w.getnchannels() == 1
    assert evs[-1]["event"] == "end" and evs[-1]["count"] == len(audio)
    assert calls and calls[0]["success"] is True
    assert calls[0]["capture_mode"] == "api_speak_stream"
    assert calls[0]["reason"] == "ok"
    assert calls[0]["response_to_tts_ms"] >= 0


def test_speak_stream_accepts_web_tts_capture_mode(monkeypatch, tmp_path):
    import wave as wavemod

    import app.voice as voicemod
    calls = []

    class _ClauseProvider:
        name = "windows_sapi"

        def synthesize(self, text, **kw):
            p = tmp_path / "c.wav"
            with wavemod.open(str(p), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
                w.writeframes(b"\x00\x00" * 800)
            return {"artifact_path": str(p), "bytes": 1644, "provider": self.name}

    monkeypatch.setattr(voicemod, "select_tts", lambda: _ClauseProvider())
    monkeypatch.setattr("app.voice.latency_metrics.record_response",
                        lambda **kw: calls.append(kw))
    monkeypatch.setattr(melo_daemon_client, "available", lambda: False)

    r = _client().post("/api/voice/speak/stream",
                       json={"text": "收到，我來處理。", "capture_mode": "web_tts"})

    assert r.status_code == 200
    assert calls and calls[0]["capture_mode"] == "web_tts"


def test_speak_stream_disabled_emits_error_frame(monkeypatch):
    voice_runtime.configure(voice_reply=False)
    r = _client().post("/api/voice/speak/stream", json={"text": "你好"})
    evs = _sse_events(r.text)
    assert evs == [{"event": "error", "reason": "voice_reply_disabled"}]


def test_speak_stream_no_provider_emits_error_frame(monkeypatch):
    import app.voice as voicemod
    calls = []
    monkeypatch.setattr(voicemod, "select_tts", lambda: None)
    monkeypatch.setattr("app.voice.latency_metrics.record_response",
                        lambda **kw: calls.append(kw))
    r = _client().post("/api/voice/speak/stream", json={"text": "你好"})
    evs = _sse_events(r.text)
    assert evs[0]["event"] == "error" and evs[0]["reason"] == "no_tts_provider"
    assert calls == [{
        "success": False,
        "capture_mode": "api_speak_stream",
        "reason": "no_tts_provider",
    }]


# ── warmup endpoint ──────────────────────────────────────────────────────────
def test_warmup_honest_when_engine_absent(monkeypatch):
    monkeypatch.setattr(melo_daemon_client, "available", lambda: False)
    r = _client().post("/api/voice/speak/warmup")
    assert r.json() == {"ok": False, "reason": "melotts_engine_not_installed"}


def test_warmup_calls_daemon_when_available(monkeypatch):
    monkeypatch.setattr(melo_daemon_client, "available", lambda: True)
    monkeypatch.setattr(melo_daemon_client, "warm_up", lambda: {"ok": True, "already_ready": True})
    r = _client().post("/api/voice/speak/warmup")
    assert r.json()["ok"] is True


# ── daemon client: guards that need no real subprocess ───────────────────────
def test_daemon_client_empty_text_guard():
    assert melo_daemon_client.synthesize("  ", "x.wav")["error"] == "empty_text"


def test_daemon_client_available_false_without_engine(monkeypatch):
    from app.voice.tts import melo_bridge
    monkeypatch.setenv("XIAOYAN_MELO_PYTHON", "C:/nope/python.exe")
    # the bridge's python path now points nowhere → daemon reports unavailable
    assert melo_bridge.melo_python().name == "python.exe"
    assert melo_daemon_client.available() is False
