"""Voice STT step 1 — the isolated-venv bridge + LocalSTT + mic-auth gate (offline).

These run WITHOUT the heavy engine installed: the subprocess is injected/mocked, so
they lock the bridge contract, LocalSTT's honest behaviour, and the /voice/transcribe
microphone-authorization gate. The REAL transcription (faster-whisper on a fixture)
lives in tests/integration/test_local_stt_whisper.py and skips when the engine is absent.
"""

from __future__ import annotations

import subprocess

import pytest

from app.voice.stt import whisper_bridge as wb
from app.voice.stt.local_provider import LocalSTT


# ── bridge: worker-output parsing ────────────────────────────────────────────
def test_parse_output_valid():
    assert wb._parse_output('{"ok": true, "text": "你好"}')["text"] == "你好"


def test_parse_output_takes_last_json_line_ignoring_warnings():
    out = "some warning\n{\"ok\": true, \"text\": \"嗨\"}\n"
    assert wb._parse_output(out)["text"] == "嗨"


def test_parse_output_empty_and_bad():
    assert wb._parse_output("")["ok"] is False
    assert wb._parse_output("   ")["error"] == "empty_worker_output"
    assert wb._parse_output("not json")["error"] == "bad_worker_output"


# ── bridge: transcribe_file ──────────────────────────────────────────────────
def test_transcribe_file_engine_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(wb, "engine_available", lambda: False)
    r = wb.transcribe_file(str(tmp_path / "x.wav"))
    assert r["ok"] is False and r["error"] == "whisper_engine_not_installed"


def test_transcribe_file_audio_missing(monkeypatch):
    monkeypatch.setattr(wb, "engine_available", lambda: True)
    r = wb.transcribe_file("does_not_exist.wav")
    assert r["ok"] is False and "audio_not_found" in r["error"]


def test_transcribe_file_with_injected_runner(monkeypatch, tmp_path):
    monkeypatch.setattr(wb, "engine_available", lambda: True)
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"RIFFxxxx")
    seen = {}

    def runner(cmd, timeout):
        seen["cmd"] = cmd
        return '{"ok": true, "text": "測試文字", "language": "zh", "duration": 1.0}'

    r = wb.transcribe_file(str(audio), language="zh-TW", model="small", runner=runner)
    assert r["ok"] is True and r["text"] == "測試文字"
    assert "--audio" in seen["cmd"] and "--model" in seen["cmd"]
    assert "small" in seen["cmd"] and "zh-TW" in seen["cmd"]


def test_transcribe_file_timeout(monkeypatch, tmp_path):
    monkeypatch.setattr(wb, "engine_available", lambda: True)
    audio = tmp_path / "a.wav"
    audio.write_bytes(b"x")

    def runner(cmd, timeout):
        raise subprocess.TimeoutExpired(cmd, timeout)

    r = wb.transcribe_file(str(audio), runner=runner)
    assert r["ok"] is False and r["error"] == "transcribe_timeout"


def test_engine_available_env_override(monkeypatch, tmp_path):
    pyfile = tmp_path / "python.exe"
    pyfile.write_text("")
    monkeypatch.setenv("XIAOYAN_WHISPER_PYTHON", str(pyfile))
    assert wb.engine_available() is True   # worker script ships in the repo


# ── LocalSTT: honest behaviour (engine mocked) ───────────────────────────────
def test_localstt_empty_audio_raises():
    with pytest.raises(ValueError):
        LocalSTT().transcribe(b"", language="zh-TW")


def test_localstt_unavailable_raises(monkeypatch):
    monkeypatch.setattr(wb, "engine_available", lambda: False)
    p = LocalSTT()
    assert p.available() is False
    with pytest.raises(RuntimeError):
        p.transcribe(b"audio", language="zh-TW")


def test_localstt_returns_content_dict(monkeypatch):
    monkeypatch.setattr(wb, "engine_available", lambda: True)
    monkeypatch.setattr(wb, "transcribe_file",
                        lambda path, **k: {"ok": True, "text": "你好世界", "language": "zh"})
    res = LocalSTT().transcribe(b"audio", language="zh-TW",
                                filename="a.webm", content_type="audio/webm")
    assert res["content"] == "你好世界"           # voice_input reads res["content"]
    assert res["provider"] == "local_stt" and res["confidence"] == 1.0


def test_localstt_failure_is_honest_not_faked(monkeypatch):
    monkeypatch.setattr(wb, "engine_available", lambda: True)
    monkeypatch.setattr(wb, "transcribe_file",
                        lambda path, **k: {"ok": False, "error": "boom"})
    with pytest.raises(RuntimeError):
        LocalSTT().transcribe(b"audio", language="zh-TW")


# ── /voice/transcribe: microphone-authorization gate ─────────────────────────
def test_transcribe_endpoint_requires_mic_auth():
    from fastapi.testclient import TestClient

    from app.main import app
    from app.voice import runtime as voice_runtime

    voice_runtime.get().authorize_mic(False)
    client = TestClient(app)
    r = client.post("/api/voice/transcribe",
                    files={"file": ("a.webm", b"xx", "audio/webm")})
    body = r.json()
    assert body["ok"] is False and body["reason"] == "mic_not_authorized"
