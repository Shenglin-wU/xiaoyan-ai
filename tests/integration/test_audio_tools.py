"""Real create_speech (Gemini TTS) integration test.

Drives create_speech through the executor with the user's Gemini key, asserts a real
playable WAV was written (24kHz PCM), that empty text is refused, and records the
manifest on pass so the tool is exposed. Skips honestly when no key.

create_music (Lyria) is exposed once a PAID tier makes it verifiable — the test drives
it for real and records the manifest; on free-tier 429 it skips honestly (no fake).
"""

from __future__ import annotations

import io
import wave

import pytest

from app.agent import executor
from app.agent.providers import audio_gen
from app.tools import manifest

pytestmark = pytest.mark.skipif(not audio_gen.available(), reason="Gemini key required")


def _run(name, args):
    return executor.run_tool(name, args)


def test_create_speech_writes_playable_wav_and_manifest():
    r = _run("create_speech", {"text": "你好，我是小言，這是語音生成的整合測試。"})
    assert r.success and r.executed and r.verified, getattr(r, "error_type", r)
    path = r.data["local_path"]
    assert r.data["mime_type"] == "audio/wav" and r.data["artifact_type"] == "audio"

    with open(path, "rb") as f:
        w = wave.open(io.BytesIO(f.read()), "rb")
    assert w.getnchannels() == 1 and w.getsampwidth() == 2
    assert w.getframerate() >= 16000
    assert w.getnframes() / w.getframerate() > 0.3   # produced real, non-empty audio

    # empty text → honest refusal, not a fake file
    bad = _run("create_speech", {"text": "   "})
    assert not bad.success and bad.error_type == "empty_text"

    manifest.record([{"tool_name": "create_speech",
                      "test_name": "test_create_speech_writes_playable_wav_and_manifest",
                      "passed": True}])


def test_create_music_writes_wav_and_manifest():
    """Lyria on a paid tier: drive it for real, assert a real audio file, record manifest.
    On free-tier 429 skip honestly (never fake)."""
    r = _run("create_music", {"prompt": "calm relaxing lofi piano, warm and gentle"})
    if not r.success and getattr(r, "error_type", "") == "quota":
        pytest.skip("Lyria needs a paid tier (free-tier 429) — honest skip, no fake evidence")
    assert r.success and r.executed and r.verified, getattr(r, "error_type", r)
    assert r.data["mime_type"] == "audio/wav" and r.data["artifact_type"] == "audio"
    import os
    assert os.path.getsize(r.data["local_path"]) > 1000    # real, non-empty audio

    manifest.record([{"tool_name": "create_music",
                      "test_name": "test_create_music_writes_wav_and_manifest",
                      "passed": True}])
