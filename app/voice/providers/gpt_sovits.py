"""GPT-SoVITS provider (開發指令 §五) — custom voice-cloning local TTS.

License (verified): code MIT; official base weights MIT — commercial use of code
and BASE weights is PERMITTED. NOTE: third-party fine-tuned voice packs on
HuggingFace often add their own non-commercial / no-impersonation terms, so any
downloaded character voice must be checked individually; a self-cloned licensed
voice avoids this. This provider sits between CosyVoice and the SAPI fallback.

Integration model: GPT-SoVITS runs as a local API server (its `api_v2.py`,
default 127.0.0.1:9880). This provider talks to that server over HTTP (stdlib
urllib — no extra dependency) and is honest: available()=False unless the server
URL is configured (XIAOYAN_GPT_SOVITS_URL) AND a reference voice is set
(XIAOYAN_GPT_SOVITS_REF_AUDIO / _REF_TEXT) AND the server answers. It never fakes
audio. Traditional Chinese input is normalised 繁→簡 (the model's language
detector mishandles raw 繁體).
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Optional

from app import paths
from app.logging_setup import get_logger
from app.voice.providers.base import TTSProvider, to_simplified

logger = get_logger("app.voice.providers.gpt_sovits")

_URL_ENV = "XIAOYAN_GPT_SOVITS_URL"
_REF_AUDIO_ENV = "XIAOYAN_GPT_SOVITS_REF_AUDIO"
_REF_TEXT_ENV = "XIAOYAN_GPT_SOVITS_REF_TEXT"


def _server_url() -> str:
    return (os.environ.get(_URL_ENV) or "").rstrip("/")


def _reachable(url: str, timeout: float = 1.0) -> bool:
    if not url:
        return False
    try:
        with urllib.request.urlopen(url + "/docs", timeout=timeout) as r:  # noqa: S310
            return 200 <= r.status < 500
    except Exception:  # noqa: BLE001
        return False


class GptSovitsTTS(TTSProvider):
    name = "gpt_sovits"
    enabled = True
    priority = 20           # between CosyVoice (30) and SAPI (10)
    requires_gpu = True
    supports_streaming = True
    license_code = "MIT"
    license_weights = "MIT (base weights; check 3rd-party fine-tuned voices)"

    def _configured(self) -> bool:
        return bool(_server_url() and os.environ.get(_REF_AUDIO_ENV))

    def available(self) -> bool:
        return self._configured() and _reachable(_server_url())

    def diagnose(self) -> dict:
        d = super().diagnose()
        url = _server_url()
        d.update({"server_url": url, "ref_audio_set": bool(os.environ.get(_REF_AUDIO_ENV)),
                  "server_reachable": _reachable(url) if url else False,
                  "reason": "ok" if self.available() else (
                      "server_url_not_set" if not url
                      else "ref_audio_not_set" if not os.environ.get(_REF_AUDIO_ENV)
                      else "server_unreachable")})
        return d

    def synthesize(self, text: str, *, language: str = "zh-TW", rate: int = 0,
                   emotion: str = "neutral", speed: Optional[float] = None,
                   volume: Optional[float] = None) -> dict:
        if not self.available():
            raise RuntimeError("gpt_sovits_unavailable")
        payload = {
            "text": to_simplified(text),
            "text_lang": "zh",
            "ref_audio_path": os.environ.get(_REF_AUDIO_ENV, ""),
            "prompt_text": os.environ.get(_REF_TEXT_ENV, ""),
            "prompt_lang": "zh",
            "speed_factor": float(speed) if speed else 1.0,
            "streaming_mode": False,
            "media_type": "wav",
        }
        req = urllib.request.Request(  # noqa: S310
            _server_url() + "/tts", data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
                audio = r.read()
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"gpt_sovits_request_failed:{type(e).__name__}") from e
        if not audio:
            raise RuntimeError("gpt_sovits_no_audio")
        paths.ensure_dirs()
        import datetime

        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        out = paths.ARTIFACTS_PATH / f"tts_sovits_{stamp}.wav"
        out.write_bytes(audio)
        return {"artifact_path": str(out), "bytes": out.stat().st_size,
                "provider": self.name, "rate": rate}
