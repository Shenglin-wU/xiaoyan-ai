"""When Gemini cannot transcribe, the other cloud ear is asked before giving up.

2026-09-23: the Gemini project hit its monthly spending cap, every request came
back 429, and every sentence fell through to the local recogniser - 「音量調整成
25」 arrived as 「炒飯爆條 25」 and 「換一首歌」 as 「歡迎收看」.
"""
from __future__ import annotations

import numpy as np

from app.orb import cloud_stt


class _Resp:
    def __init__(self, status: int, payload: dict | None = None):
        self.status_code = status
        self._payload = payload or {}
        self.text = ""

    def json(self):
        return self._payload


def _audio():
    return (np.sin(np.arange(16000) * 0.05) * 0.2).astype("float32")


def test_a_capped_gemini_key_falls_back_to_the_other_provider(monkeypatch):
    monkeypatch.setattr(cloud_stt, "available", lambda: True)
    monkeypatch.setattr(cloud_stt.keystore, "get_api_key",
                        lambda name: "k" if name in {"gemini", "openai"} else "")
    monkeypatch.setattr(cloud_stt, "_post_generate_content",
                        lambda *a, **k: _Resp(429))
    monkeypatch.setattr(cloud_stt, "_post_interactions", lambda *a, **k: _Resp(429))
    sent = {}

    def fake_openai(wav, *, wake_name, timeout_s):
        sent["wake_name"] = wake_name
        return {"ok": True, "text": "音量調整成25", "reason": "ok",
                "source": "openai:test", "latency_s": 0.9}

    monkeypatch.setattr(cloud_stt, "_openai_transcribe", fake_openai)

    result = cloud_stt.transcribe(_audio(), sample_rate=16000, wake_name="FRIDAY")

    assert result["ok"] is True
    assert result["text"] == "音量調整成25"
    assert result["gemini_reason"].startswith("generate_429")
    assert sent["wake_name"] == "FRIDAY"


def test_without_a_second_key_the_failure_is_still_reported_honestly(monkeypatch):
    monkeypatch.setattr(cloud_stt, "available", lambda: True)
    monkeypatch.setattr(cloud_stt.keystore, "get_api_key",
                        lambda name: "k" if name == "gemini" else "")
    monkeypatch.setattr(cloud_stt, "_post_generate_content", lambda *a, **k: _Resp(429))
    monkeypatch.setattr(cloud_stt, "_post_interactions", lambda *a, **k: _Resp(429))

    result = cloud_stt.transcribe(_audio(), sample_rate=16000, wake_name="FRIDAY")

    assert result["ok"] is False
    assert "429" in result["reason"]


def test_what_the_model_writes_for_noise_is_not_a_transcript(monkeypatch):
    monkeypatch.setattr(cloud_stt.keystore, "get_api_key", lambda name: "k")
    monkeypatch.setattr(cloud_stt, "_http_client", lambda: type("C", (), {
        "post": staticmethod(
            lambda *a, **k: _Resp(200, {"text": "請問有什麼可以幫忙的嗎?"})),
    })())

    result = cloud_stt._openai_transcribe(b"wav", wake_name="FRIDAY", timeout_s=5)

    assert result["ok"] is True
    assert result["text"] == ""
