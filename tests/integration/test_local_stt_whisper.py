"""Voice STT step 1 — REAL faster-whisper transcription on a local fixture (offline).

Drives LocalSTT end-to-end (main app → subprocess → isolated whisper venv → text)
against a committed Traditional-Chinese WAV. No network is needed once the model is
cached; the test skips when the isolated engine isn't installed (so CI without it
stays green). This proves the backend STT honestly turns speech into the right text.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.voice.stt import whisper_bridge
from app.voice.stt.local_provider import LocalSTT

# conftest redirects XIAOYAN_DATA_ROOT to a temp dir, so point the bridge at the REAL
# installed engine under the project's runtime/ (env overrides win over DATA_ROOT).
_REAL_ENGINE = Path(__file__).resolve().parents[2] / "runtime" / "voice_engines" / "whisper"
os.environ.setdefault("XIAOYAN_WHISPER_PYTHON",
                      str(_REAL_ENGINE / ".venv" / "Scripts" / "python.exe"))
os.environ.setdefault("XIAOYAN_WHISPER_HF_HOME", str(_REAL_ENGINE / "models"))

pytestmark = pytest.mark.skipif(
    not whisper_bridge.engine_available(),
    reason="isolated whisper engine not installed (runtime/voice_engines/whisper)")

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "zh_hello.wav"


def test_local_whisper_transcribes_traditional_chinese():
    assert FIXTURE.is_file(), "missing zh_hello.wav fixture"
    audio = FIXTURE.read_bytes()
    res = LocalSTT().transcribe(audio, language="zh-TW",
                                filename="zh_hello.wav", content_type="audio/wav")
    text = res["content"]
    # Real Chinese transcript (the fixture says 「你好，今天天氣很好，我是小明。」).
    assert text and not text.isascii()
    # Script-invariant tokens (identical in Traditional & Simplified) → robust assert.
    assert "你好" in text, text
    assert "小明" in text, text
    assert res["provider"] == "local_stt"
    assert res["confidence"] == 1.0
    assert res.get("detected_language") == "zh"


def test_provider_capabilities_report_available():
    cap = LocalSTT().capabilities()
    assert cap["available"] is True and cap["enabled"] is True
    assert cap["engine"] == "faster-whisper"
