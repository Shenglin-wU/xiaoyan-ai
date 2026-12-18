"""macOS `say` provider — the ALWAYS-AVAILABLE offline fallback on Mac.

Mirrors WindowsSapiTTS: an OS-built-in voice with no third-party dependency, so
小言 can always speak offline on macOS even with no GPU / neural backend. Uses the
system `say` binary to synthesize a full clause to a wav artifact. Handles
Traditional Chinese natively (macedonia voices), so no 繁→簡 conversion.
"""

from __future__ import annotations

import subprocess
import sys
from typing import Optional

from app import paths
from app.voice.providers.base import TTSProvider


class MacSayTTS(TTSProvider):
    name = "macos_say"
    enabled = True
    priority = 10           # same tier as SAPI — OS fallback, only one is available per OS
    requires_gpu = False
    supports_streaming = False
    license_code = "OS component (macOS say)"
    license_weights = "OS component"

    def available(self) -> bool:
        return sys.platform == "darwin"

    def synthesize(self, text: str, *, language: str = "zh-TW", rate: int = 0,
                   emotion: str = "neutral", speed: Optional[float] = None,
                   volume: Optional[float] = None) -> dict:
        if not self.available():
            raise NotImplementedError("macOS say available on macOS only")
        paths.ensure_dirs()
        import datetime

        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        out = paths.ARTIFACTS_PATH / f"tts_{stamp}.wav"
        # `say` picks WAVE from the .wav extension; LEI16@22050 is standard PCM.
        cmd = ["say", "-o", str(out), "--data-format=LEI16@22050"]
        wpm = self._words_per_minute(rate, speed)
        if wpm:
            cmd += ["-r", str(wpm)]
        cmd += [text or ""]
        proc = subprocess.run(cmd, capture_output=True, timeout=60)
        if proc.returncode != 0 or not out.exists():
            raise RuntimeError("say synthesis failed: " + proc.stderr.decode("utf-8", "replace")[:200])
        return {"artifact_path": str(out), "bytes": out.stat().st_size,
                "provider": self.name, "rate": rate}

    @staticmethod
    def _words_per_minute(rate: int, speed: Optional[float]) -> Optional[int]:
        """Map a speed multiplier (preferred) or a SAPI-style rate (-10..10) to
        macOS `say` words-per-minute. Default (~175 wpm) when neither is given."""
        base = 175
        if speed is not None:
            return max(80, min(400, int(base * float(speed))))
        if rate:
            # -10..10 → roughly ±60% around base, same feel as the SAPI curve.
            return max(80, min(400, int(base * (1.0 + 0.06 * int(rate)))))
        return None
