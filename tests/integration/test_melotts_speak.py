"""Voice stage 2 (TTS / speak) — REAL MeloTTS synthesis on CPU (offline once cached).

Drives the MeloTTS provider end-to-end (main app → subprocess → isolated melotts venv →
a wav) and asserts a real, non-trivial PCM wav comes out for a Chinese sentence. No
network once the model is cached; the test skips when the isolated engine isn't installed
(so CI without it stays green). This proves 小言 can honestly turn text into Chinese speech
— the one core ability of voice stage 2.

NOT covered here (next step, honestly deferred): auto-speaking the agent's chat replies
(wiring TTS into the response/voice-output path) and interruptible playback in the UI.
"""

from __future__ import annotations

import os
import wave
from pathlib import Path

import pytest

from app.voice.providers.melotts import MeloTTS
from app.voice.tts import melo_bridge

# conftest redirects XIAOYAN_DATA_ROOT to a temp dir, so point the bridge at the REAL
# installed engine under the project's runtime/ (env overrides win over DATA_ROOT).
_REAL_ENGINE = Path(__file__).resolve().parents[2] / "runtime" / "voice_engines" / "melotts"
os.environ.setdefault("XIAOYAN_MELO_PYTHON",
                      str(_REAL_ENGINE / ".venv" / "Scripts" / "python.exe"))
os.environ.setdefault("XIAOYAN_MELO_HF_HOME", str(_REAL_ENGINE / "models"))

pytestmark = pytest.mark.skipif(
    not melo_bridge.engine_available(),
    reason="isolated melotts engine not installed (runtime/voice_engines/melotts)")


def test_melotts_speaks_chinese(tmp_path):
    out = tmp_path / "speak.wav"
    res = melo_bridge.synthesize_file("小言已經可以說話了，今天天氣很好。",
                                      str(out), language="ZH", speed=1.0)
    assert res["ok"] is True, res
    assert out.is_file() and out.stat().st_size > 10_000, res
    with wave.open(str(out), "rb") as w:        # a real, playable PCM wav
        assert w.getnchannels() == 1
        assert w.getsampwidth() == 2
        assert w.getframerate() >= 16000
        assert w.getnframes() / w.getframerate() > 1.0   # > 1s of audio


def test_provider_synthesize_returns_real_artifact():
    res = MeloTTS().synthesize("很高興為你服務。", language="zh-TW", speed=1.0)
    assert res["provider"] == "melotts"
    assert res["bytes"] > 10_000
    assert Path(res["artifact_path"]).is_file()


def test_provider_reports_available_and_mit():
    p = MeloTTS()
    assert p.available() is True
    d = p.diagnose()
    assert d["license_code"] == "MIT" and d["reason"] == "ok"
