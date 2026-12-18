"""The offline voice for real: the model is downloaded (only with XIAOYAN_ALLOW_DOWNLOAD=1,
after the owner agreed) or already installed, a Traditional Chinese sentence with an
English word is spoken to a wav, and its length shows the words were not skipped."""

from __future__ import annotations

import os
import wave

import pytest

from app.tools import manifest
from app.voice.tts import sherpa_melo


@pytest.mark.skipif(not sherpa_melo.installed() and os.environ.get("XIAOYAN_ALLOW_DOWNLOAD") != "1",
                    reason="needs the 167 MB model (download only after the owner agreed)")
def test_the_offline_voice_speaks_traditional_chinese(tmp_path):
    from app.tools.registry import dispatch, ensure_loaded

    ensure_loaded()
    if not sherpa_melo.installed():
        r = sherpa_melo.install()
        assert r["ok"], sherpa_melo.status()
    st = dispatch("offline_voice_status", {})
    assert st.success and st.data["state"] == "installed"
    short = sherpa_melo.synthesize("好。", str(tmp_path / "a.wav"))
    long = sherpa_melo.synthesize("明天台北會下雨，記得帶傘；會議改到星期四下午兩點，用 Google Meet 開。",
                                  str(tmp_path / "b.wav"))
    assert short and long

    def seconds(path):
        with wave.open(path) as w:
            return w.getnframes() / w.getframerate()

    assert seconds(long) > 4.0 and seconds(long) > seconds(short) * 4, (seconds(short), seconds(long))
    manifest.record([{"tool_name": n, "test_name": "test_the_offline_voice_speaks_traditional_chinese",
                      "passed": True} for n in ("offline_voice_status", "offline_voice_install")])
