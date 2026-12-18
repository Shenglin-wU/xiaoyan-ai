"""Windows SAPI provider (開發指令 §五) — the ALWAYS-AVAILABLE offline fallback.

It reuses the existing real SAPI synthesis (app.voice.tts.local_provider) so there
is no second implementation; this class just adapts it to the pluggable provider
contract (accepts/ignores emotion/volume, maps a speed multiplier to SAPI rate).
SAPI handles Traditional Chinese natively, so no 繁→簡 conversion is applied.
"""

from __future__ import annotations

import sys
from typing import Optional

from app.voice.providers.base import TTSProvider
from app.voice.tts.local_provider import LocalSapiTTS as _SapiCore


class WindowsSapiTTS(TTSProvider):
    name = "windows_sapi"
    enabled = True
    priority = 10           # lowest of the three — fallback only
    requires_gpu = False
    supports_streaming = False
    license_code = "OS component (Windows System.Speech)"
    license_weights = "OS component"

    def __init__(self) -> None:
        self._core = _SapiCore()

    def available(self) -> bool:
        return sys.platform == "win32"

    def synthesize(self, text: str, *, language: str = "zh-TW", rate: int = 0,
                   emotion: str = "neutral", speed: Optional[float] = None,
                   volume: Optional[float] = None) -> dict:
        # SAPI has no emotion/volume knobs here; a speed multiplier (if given)
        # overrides rate by mapping through the same prosody curve.
        if speed is not None:
            from app.voice import prosody

            rate = prosody.rate_to_sapi(float(speed))
        res = self._core.synthesize(text, language=language, rate=rate)
        res.setdefault("provider", self.name)
        return res
