"""MeloTTS provider (voice stage 2) — real local neural TTS, CPU-friendly.

License (verified against the project): code MIT; the published checkpoints are MIT —
commercial use permitted. MeloTTS speaks Chinese/English well on CPU, so it is the
preferred working voice on a no-GPU box, slotted above GPT-SoVITS and below CosyVoice.

The heavy engine (torch/transformers) is NOT in the main `.venv`; this provider drives
the isolated `runtime/voice_engines/melotts/.venv` through `melo_bridge` (subprocess),
so importing this module is light. `available()` is an honest on-disk check (the isolated
venv + worker are present); when absent it reports False with a reason so the registry
falls through to GPT-SoVITS → Windows SAPI — it never fakes audio.

MeloTTS handles 繁體中文 input directly (jieba/pypinyin tokenisation), so unlike
CosyVoice/GPT-SoVITS we do NOT convert 繁→簡 here.
"""

from __future__ import annotations

import datetime
from typing import Optional

from app import paths
from app.logging_setup import get_logger
from app.voice.providers.base import TTSProvider
from app.voice.tts import melo_bridge

logger = get_logger("app.voice.providers.melotts")


class MeloTTS(TTSProvider):
    name = "melotts"
    enabled = True
    priority = 25           # above GPT-SoVITS (20); below CosyVoice (30)
    requires_gpu = False    # runs comfortably on CPU
    supports_streaming = False
    license_code = "MIT"
    license_weights = "MIT (commercial use permitted)"

    def available(self) -> bool:
        return melo_bridge.engine_available()

    def diagnose(self) -> dict:
        d = super().diagnose()
        avail = self.available()
        d.update({"engine": "melotts",
                  "engine_python": str(melo_bridge.melo_python()),
                  "reason": "ok" if avail else "isolated_melotts_venv_not_installed"})
        return d

    def synthesize(self, text: str, *, language: str = "zh-TW", rate: int = 0,
                   emotion: str = "neutral", speed: Optional[float] = None,
                   volume: Optional[float] = None) -> dict:
        """Synthesize one full clause to a wav under runtime/artifacts. MeloTTS has no
        emotion/volume knobs; `speed` (a multiplier) maps straight to its speed arg."""
        if not self.available():
            raise RuntimeError("melotts_unavailable")
        if not (text or "").strip():
            raise ValueError("empty_text")
        paths.ensure_dirs()
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        out = paths.ARTIFACTS_PATH / f"tts_melo_{stamp}.wav"
        melo_speed = float(speed) if speed and speed > 0 else 1.0
        res = melo_bridge.synthesize_file(text, str(out), language="ZH",
                                          speed=melo_speed)
        if not res.get("ok"):
            raise RuntimeError(f"melotts_synthesis_failed:{res.get('error')}")
        return {"artifact_path": res["out"], "bytes": int(res.get("bytes", 0)),
                "provider": self.name, "rate": 0}
