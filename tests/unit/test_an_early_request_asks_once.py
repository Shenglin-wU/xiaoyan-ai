"""The early recognition (the request that leaves before a sentence is closed) may be
thrown away. An independent review, 2026-11-11, found that a thrown-away request still
ran its whole course: after a timeout or a refusal it went on to the second ear - a paid
transcription of audio nobody wanted - and a slow answer was counted against the model,
so one slow sentence rested the model that used to take two."""

from __future__ import annotations

import numpy as np
import pytest

from app.orb import cloud_stt
from app.voice.stt import registry

AUDIO = np.zeros(16000, dtype=np.float32)


class _Refused:
    status_code = 503
    text = '{"error": {"code": 503, "status": "UNAVAILABLE", "message": "high demand"}}'

    def json(self):
        return {"error": {"code": 503, "status": "UNAVAILABLE", "message": "high demand"}}


@pytest.fixture()
def cloud(monkeypatch):
    calls = {"second_ear": 0, "slow": 0}
    monkeypatch.setattr(cloud_stt, "available", lambda: True)
    monkeypatch.setattr(cloud_stt.keystore, "get_api_key", lambda name: "k")
    monkeypatch.setattr(cloud_stt, "_models", lambda: ["m1"])
    monkeypatch.setattr(cloud_stt, "_http_client", lambda: object())
    monkeypatch.setattr(cloud_stt, "_discard_http_client", lambda *a, **k: None)
    monkeypatch.setattr(cloud_stt, "openai_available", lambda: True)
    monkeypatch.setattr(cloud_stt, "_openai_transcribe", lambda wav, **kw: calls.__setitem__(
        "second_ear", calls["second_ear"] + 1) or {"ok": True, "text": "第二個耳朵聽到的", "reason": "ok"})
    monkeypatch.setattr(cloud_stt, "_note_timeout", lambda model: calls.__setitem__("slow", calls["slow"] + 1))
    monkeypatch.setattr(cloud_stt, "_note_refusal", lambda model, refusal: None)
    return calls


def test_the_sentence_itself_goes_to_the_second_ear_and_an_early_request_does_not(cloud, monkeypatch):
    monkeypatch.setattr(cloud_stt, "_post_generate_content", lambda client, **kw: _Refused())
    whole = cloud_stt.transcribe(AUDIO, sample_rate=16000)
    assert whole["ok"] and cloud["second_ear"] == 1
    early = cloud_stt.transcribe(AUDIO, sample_rate=16000, early=True)
    assert early["ok"] is False and cloud["second_ear"] == 1, "no paid call for audio that may be thrown away"


def test_a_slow_early_request_is_not_held_against_the_model(cloud, monkeypatch):
    class ReadTimeout(Exception):
        pass

    def slow(client, **kw):
        raise ReadTimeout("timed out")

    monkeypatch.setattr(cloud_stt, "_post_generate_content", slow)
    assert cloud_stt.transcribe(AUDIO, sample_rate=16000, early=True)["ok"] is False
    assert cloud == {"second_ear": 0, "slow": 0}
    cloud_stt.transcribe(AUDIO, sample_rate=16000)
    assert cloud["slow"] == 1 and cloud["second_ear"] == 1


def test_with_no_gemini_key_an_early_request_asks_nobody(monkeypatch):
    monkeypatch.setattr(cloud_stt, "available", lambda: False)
    monkeypatch.setattr(cloud_stt, "enabled", lambda: True)
    monkeypatch.setattr(cloud_stt, "openai_available", lambda: True)
    monkeypatch.setattr(cloud_stt, "_openai_transcribe",
                        lambda wav, **kw: pytest.fail("the second ear was asked for a head start"))
    assert cloud_stt.transcribe(AUDIO, sample_rate=16000, early=True)["ok"] is False


def test_the_dedicated_recogniser_passes_it_on_and_skips_its_backup(monkeypatch):
    asked = []

    class Primary:
        def transcribe(self, audio, **kw):
            asked.append(("primary", kw.get("early")))
            return {"ok": False, "text": "", "reason": "timeout", "candidates": []}

    class Backup:
        def transcribe(self, audio, **kw):
            asked.append(("backup", kw.get("early")))
            return {"ok": True, "text": "備援聽到的", "candidates": [{"text": "備援聽到的"}]}

    pair = registry.WithBackup.__new__(registry.WithBackup)
    pair.primary, pair.backup = Primary(), Backup()
    assert pair.transcribe(AUDIO, early=True)["ok"] is False
    assert asked == [("primary", True)]
    assert pair.transcribe(AUDIO)["ok"] is True
    assert asked[-1] == ("backup", None)
