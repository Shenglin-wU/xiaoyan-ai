"""Reply-speak end-to-end — /api/voice/speak really returns MeloTTS audio (offline).

Drives the conversational speak path through the API (warm the daemon → POST text → get a
wav) against the REAL isolated MeloTTS engine, proving 小言's reply is spoken with the new
voice — not the browser fallback. Skips when the engine isn't installed (CI stays green).

This is the API-layer proof; the human "type a message → hear it" check is done on the real
machine. NOT covered: the browser audio playback itself (frontend concern).
"""

from __future__ import annotations

import io
import os
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.voice.tts import melo_bridge

_REAL_ENGINE = Path(__file__).resolve().parents[2] / "runtime" / "voice_engines" / "melotts"
os.environ.setdefault("XIAOYAN_MELO_PYTHON",
                      str(_REAL_ENGINE / ".venv" / "Scripts" / "python.exe"))
os.environ.setdefault("XIAOYAN_MELO_HF_HOME", str(_REAL_ENGINE / "models"))

pytestmark = pytest.mark.skipif(
    not melo_bridge.engine_available(),
    reason="isolated melotts engine not installed (runtime/voice_engines/melotts)")


def test_speak_endpoint_returns_melotts_audio():
    from app.main import app
    from app.voice import runtime as voice_runtime

    voice_runtime.configure(voice_reply=True)
    client = TestClient(app)

    warm = client.post("/api/voice/speak/warmup").json()
    assert warm.get("ok") is True, warm

    r = client.post("/api/voice/speak",
                    json={"text": "小言現在會在對話時自動念回覆了。"})
    assert r.status_code == 200
    assert "audio" in (r.headers.get("content-type") or "")
    assert r.headers.get("x-tts-provider") == "melotts"
    assert len(r.content) > 10_000
    # a real, playable PCM wav
    with wave.open(io.BytesIO(r.content), "rb") as w:
        assert w.getsampwidth() == 2 and w.getnchannels() == 1
        assert w.getnframes() / w.getframerate() > 1.0


def test_speak_stream_emits_melotts_clauses():
    import base64
    import io
    import json
    import wave

    from app.main import app
    from app.voice import runtime as voice_runtime

    voice_runtime.configure(voice_reply=True)
    client = TestClient(app)
    client.post("/api/voice/speak/warmup")
    r = client.post("/api/voice/speak/stream",
                    json={"text": "小言可以串流念了。第一句先念，其餘接著念。"})
    assert r.status_code == 200 and "text/event-stream" in r.headers["content-type"]
    audio = [json.loads(ln[5:].strip()) for ln in r.text.splitlines()
             if ln.startswith("data:") and '"audio"' in ln]
    assert len(audio) >= 2                              # streamed clause by clause
    assert audio[0]["provider"] == "melotts"
    with wave.open(io.BytesIO(base64.b64decode(audio[0]["audio"])), "rb") as w:
        assert w.getnframes() / w.getframerate() > 0.3   # a real, playable clause


def test_speak_respects_disabled_toggle():
    from app.main import app
    from app.voice import runtime as voice_runtime

    voice_runtime.configure(voice_reply=False)
    try:
        r = TestClient(app).post("/api/voice/speak", json={"text": "不該出聲"})
        assert r.json()["reason"] == "voice_reply_disabled"
    finally:
        voice_runtime.configure(voice_reply=True)
