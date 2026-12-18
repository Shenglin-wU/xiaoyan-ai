"""Local TTS provider — Windows SAPI (System.Speech) via PowerShell.

Offline, no third-party dependency. Synthesizes speakable_text to a wav artifact
under runtime/artifacts. This is the first real 「能說」 capability; full
interruptible playback in the UI (start/pause/stop/barge-in) is a frontend
concern and is not yet wired — the provider only produces the audio honestly.
"""

from __future__ import annotations

import subprocess
import sys

from app import paths
from app.voice.tts.base import TTSProvider


class LocalSapiTTS(TTSProvider):
    name = "windows_sapi"
    enabled = True

    def available(self) -> bool:
        return sys.platform == "win32"

    def synthesize(self, text: str, *, language: str = "zh-TW", rate: int = 0) -> dict:
        """Synthesize a FULL sentence/clause (never word-by-word) to a wav. `rate`
        is a SAPI Rate value (-10..10); 0 is natural. The caller (tts_manager) maps
        the user's speech-rate multiplier to this via prosody.rate_to_sapi."""
        if not self.available():
            raise NotImplementedError("SAPI TTS available on Windows only")
        paths.ensure_dirs()
        import datetime

        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        out = paths.ARTIFACTS_PATH / f"tts_{stamp}.wav"
        safe = (text or "").replace("'", "''")
        rate = int(max(-10, min(10, rate)))
        ps = (
            "Add-Type -AssemblyName System.Speech;"
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            f"$s.Rate={rate};"
            f"$s.SetOutputToWaveFile('{out}');"
            f"$s.Speak('{safe}');"
            "$s.Dispose()"
        )
        proc = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                              capture_output=True, timeout=60)
        if proc.returncode != 0 or not out.exists():
            raise RuntimeError("SAPI synthesis failed")
        return {"artifact_path": str(out), "bytes": out.stat().st_size,
                "provider": self.name, "rate": rate}
