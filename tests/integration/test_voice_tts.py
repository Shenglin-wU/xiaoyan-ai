"""Real local TTS integration test (Windows SAPI). Skips off-Windows.

Proves the first 「能說」 capability is honest: speakable_text is synthesized to
a real wav artifact (audio bytes never returned to the LLM).
"""

from __future__ import annotations

import os
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="SAPI TTS on Windows only")


def test_local_sapi_synthesizes_wav():
    from app.voice.tts.local_provider import LocalSapiTTS

    tts = LocalSapiTTS()
    assert tts.available()
    out = tts.synthesize("小言已經準備好了。", language="zh-TW")
    assert out["bytes"] > 0
    assert os.path.exists(out["artifact_path"])
    assert out["artifact_path"].endswith(".wav")
    os.remove(out["artifact_path"])
