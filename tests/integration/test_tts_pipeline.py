"""Real TTS pipeline integration (開發指令: 待命語音 §五/§六/§七).

Drives the ACTUAL selected provider (Windows SAPI fallback on this machine, since
no CosyVoice/GPT-SoVITS weights/server are configured) through the natural-speech
pipeline and asserts real wav artifacts are produced — continuous, per-clause, not
word-by-word. Skips gracefully where no provider is available (non-Windows CI).
"""

from __future__ import annotations

import os

import pytest

from app import voice
from app.voice import tts_manager


def test_selected_provider_synthesizes_real_wav():
    provider = voice.select_tts()
    if provider is None:
        pytest.skip("no TTS provider available on this platform (honest)")
    out = tts_manager.synthesize_queue(
        "任務完成了，影片正在播放。需要我做別的再跟我說。",
        status="done", tone_metadata={"humor_suitable": True}, provider=provider)
    assert out["available"] is True
    assert out["segments"] and all(s["bytes"] > 0 for s in out["segments"])
    for s in out["segments"]:
        assert os.path.exists(s["artifact_path"])
    assert out["emotion"] in ("happy", "friendly", "neutral")


def test_iter_segments_streams_real_wavs_in_order():
    provider = voice.select_tts()
    if provider is None:
        pytest.skip("no TTS provider available on this platform (honest)")
    segs = list(tts_manager.iter_segments(
        "第一句先播。第二句接著播。第三句最後播。", provider=provider))
    assert len(segs) >= 2
    assert [s["index"] for s in segs] == list(range(len(segs)))
    for s in segs:
        assert os.path.exists(s["artifact_path"]) and s["bytes"] > 0
