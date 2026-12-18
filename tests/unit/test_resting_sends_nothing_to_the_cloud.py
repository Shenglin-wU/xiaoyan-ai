"""「是否叫他待機後他就不會收音?」

Resting is 「only my name wakes you」, so the microphone stays on - but what it heard
was still sent to Gemini and only then dropped for not containing the name. That is
the owner's quota and the room's audio leaving the machine for nothing. While resting,
only the recognizer on this computer listens; a cloud call waits until 小言 is awake.
"""
from __future__ import annotations

import numpy as np
import pytest

from app.orb import voice_native as V
from app.voice.stt import registry as stt_registry


@pytest.fixture
def voice(tmp_path, monkeypatch):
    asked = []

    class Cloud:
        name = "dedicated:gemini_cloud_stt"

        @staticmethod
        def available():
            asked.append("cloud")
            return True

    monkeypatch.setattr(stt_registry, "dedicated_provider", lambda: Cloud())
    nv = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "FRIDAY", lambda s: None)
    nv._model = object()                      # the local recognizer is warmed up
    monkeypatch.setattr(nv, "_submit_stt", lambda *a, **k: None)
    return nv, asked


def test_resting_asks_only_the_recognizer_on_this_computer(voice):
    nv, asked = voice
    nv._standby = True
    nv._run_stt_race(np.zeros(1600, dtype=np.float32), 0.05)
    assert asked == [], "no cloud provider is even asked while resting"


def test_awake_still_uses_the_cloud(voice):
    nv, asked = voice
    nv._standby = False
    nv._run_stt_race(np.zeros(1600, dtype=np.float32), 0.05)
    assert asked == ["cloud"]


def test_without_a_local_recognizer_resting_uploads_nothing(voice):
    """Resting, NOTHING leaves the machine - the status says 「不上傳」. With no
    recogniser on this computer the name cannot be heard, and the orb says that
    (STANDBY_DEAF_STATUS) instead of quietly sending the room to the cloud."""
    nv, asked = voice
    nv._standby = True
    nv._model = None                          # nothing local to listen with
    out = nv._run_stt_race(np.zeros(1600, dtype=np.float32), 0.05)
    assert asked == [], "no cloud provider is even asked while resting"
    assert out["ok"] is False and out["reason"] == "standby_no_local_stt"
    assert nv._standby_status() == V.NativeVoice.STANDBY_DEAF_STATUS


def test_resting_does_not_fall_back_to_gemini_audio(voice, monkeypatch):
    nv, _ = voice
    nv._standby = True
    called = []
    monkeypatch.setattr(V.cloud_stt, "available", lambda: called.append(1) or True)
    monkeypatch.setattr(nv, "_run_stt_race",
                        lambda *a, **k: {"ok": False, "text": "", "reason": "no_stt_result"})
    out = nv._transcribe_audio(np.zeros(1600, dtype=np.float32), 0.05)
    assert out["ok"] is False and called == []
