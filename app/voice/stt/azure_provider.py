"""Dedicated Azure Speech-to-Text provider.

Azure Speech is the primary cloud recognizer because its detailed response
contains punctuation, calibrated confidence and n-best candidates.  It only
produces candidates; ``app.voice.acceptance`` remains the sole final decision.
"""

from __future__ import annotations

import io
import os
import time
import urllib.parse
import wave
from typing import Any

from app.providers import http_client_factory
from app.voice.stt.base import STTProvider
from app.voice.stt.circuit_breaker import CircuitBreaker
from app.voice.stt.credentials import (
    get_key,
    get_region,
    internal_byok_enabled,
    status as credential_status,
)
from app.voice.stt.runtime_state import record
from app.voice.stt import remote_request

_breaker = CircuitBreaker(threshold=2, cooldown_s=20.0)
_TRUSTED_SUFFIXES = (".stt.speech.microsoft.com", ".api.cognitive.microsoft.com")


def _key() -> str:
    # Deliberately never read a subscription key from an environment variable
    # or release file. Direct Azure access is an internal BYOK path and the key
    # must live in Windows Credential Manager.
    return get_key()


def _endpoint() -> str:
    configured = os.environ.get("XIAOYAN_AZURE_SPEECH_ENDPOINT", "").strip().rstrip("/")
    if configured:
        return configured if _trusted_endpoint(configured) else ""
    region = get_region()
    candidate = f"https://{region}.stt.speech.microsoft.com" if region else ""
    return candidate if _trusted_endpoint(candidate) else ""


def _trusted_endpoint(value: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(str(value or ""))
    except Exception:  # noqa: BLE001
        return False
    host = (parsed.hostname or "").lower()
    return bool(
        parsed.scheme == "https"
        and not parsed.username
        and not parsed.password
        and parsed.port in {None, 443}
        and any(host.endswith(suffix) and host != suffix[1:] for suffix in _TRUSTED_SUFFIXES)
    )


def _wav_bytes(audio: Any, sample_rate: int) -> bytes:
    import numpy as np

    samples = np.asarray(audio, dtype=np.float32).reshape(-1)
    samples = np.clip(samples, -1.0, 1.0)
    pcm = (samples * 32767.0).astype("<i2").tobytes()
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(int(sample_rate))
        wav.writeframes(pcm)
    return output.getvalue()


class AzureSpeechSTT(STTProvider):
    name = "azure_speech_stt"
    enabled = True

    def available(self) -> bool:
        mode = os.environ.get("XIAOYAN_STT_MODE", "cloud").strip().lower()
        return internal_byok_enabled() and _breaker.allow() \
            and mode not in {"local", "offline", "0", "false", "no", "off"} \
            and bool(_key() and _endpoint())

    def transcribe(self, audio: Any, *, language: str = "zh-TW", **kwargs) -> dict:
        started = time.perf_counter()
        cancel_event = kwargs.get("cancel_event")
        if cancel_event is not None and cancel_event.is_set():
            return self._failure("cancelled", started)
        if not self.available():
            return {"ok": False, "text": "", "candidates": [],
                    "source": self.name,
                    "reason": "circuit_open" if not _breaker.allow() else "not_configured"}
        if isinstance(audio, (bytes, bytearray)) and not bytes(audio).startswith(b"RIFF"):
            return self._failure("unsupported_audio_container", started)
        sample_rate = int(kwargs.get("sample_rate") or 16000)
        locale = "en-US" if str(language).lower().startswith("en") else "zh-TW"
        query = urllib.parse.urlencode({
            "language": locale,
            "format": "detailed",
            "profanity": "raw",
        })
        url = (
            _endpoint()
            + "/speech/recognition/conversation/cognitiveservices/v1?"
            + query
        )
        timeout = min(3.0, max(0.5, float(
            os.environ.get("XIAOYAN_DEDICATED_STT_TIMEOUT_S", "2.5")
        )))
        try:
            with http_client_factory.make_httpx_client(timeout=timeout) as client:
                response = remote_request.post(
                    client,
                    url,
                    cancel_event=cancel_event,
                    content=_wav_bytes(audio, sample_rate),
                    headers={
                        "Ocp-Apim-Subscription-Key": _key(),
                        "Content-Type": (
                            f"audio/wav; codecs=audio/pcm; samplerate={sample_rate}"
                        ),
                        "Accept": "application/json",
                    },
                )
            if cancel_event is not None and cancel_event.is_set():
                return self._failure("cancelled", started)
            if int(response.status_code) != 200:
                reason = _http_reason(int(response.status_code))
                _breaker.failure(
                    reason,
                    cooldown_s=60.0 if reason in {"unauthorized", "forbidden"} else None,
                )
                return self._failure(reason, started)
            data = response.json()
        except Exception as exc:  # noqa: BLE001
            reason = _exception_reason(exc)
            if reason != "cancelled":
                _breaker.failure(reason)
            return self._failure(reason, started)

        if data.get("RecognitionStatus") != "Success":
            return self._failure(str(data.get("RecognitionStatus") or "no_match"), started)
        candidates = []
        for item in (data.get("NBest") or [])[:3]:
            text = str(item.get("Display") or item.get("Lexical") or "").strip()
            if text:
                candidates.append({
                    "text": text,
                    "confidence": float(item.get("Confidence") or 0.0),
                    "language": "en" if locale == "en-US" else "zh-TW",
                    "source": self.name,
                })
        fallback = str(data.get("DisplayText") or "").strip()
        if not candidates and fallback:
            candidates.append({"text": fallback, "confidence": 0.5,
                               "language": "en" if locale == "en-US" else "zh-TW",
                               "source": self.name})
        top = candidates[0] if candidates else {}
        result = {
            "ok": bool(top),
            "text": str(top.get("text") or ""),
            "candidates": candidates,
            "confidence": float(top.get("confidence") or 0.0),
            "language": str(top.get("language") or ""),
            "source": self.name,
            "reason": "ok" if top else "empty_transcript",
            "latency_s": time.perf_counter() - started,
        }
        if top:
            _breaker.success()
        record(provider=self.name, ok=bool(top), latency_ms=result["latency_s"] * 1000,
               reason=result["reason"], route="internal_byok")
        return result

    def _failure(self, reason: str, started: float) -> dict:
        latency = time.perf_counter() - started
        record(provider=self.name, ok=False, latency_ms=latency * 1000,
               reason=reason, route="internal_byok")
        return {"ok": False, "text": "", "candidates": [], "source": self.name,
                "reason": reason, "latency_s": latency}

    def capabilities(self) -> dict:
        return {
            "provider": self.name,
            "available": self.available(),
            "enabled": self.enabled,
            "dedicated_stt": True,
            "languages": ["zh-TW", "en-US"],
            "punctuation": True,
            "confidence": True,
            "nbest": 3,
            "mode": "internal_byok",
            "credential": credential_status(),
            "endpoint_trusted": bool(_endpoint()),
            "circuit_breaker": _breaker.status(),
        }


def _http_reason(status: int) -> str:
    if status == 401:
        return "unauthorized"
    if status == 403:
        return "forbidden"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "service_unavailable"
    return f"http_{status}"


def _exception_reason(exc: Exception) -> str:
    name = type(exc).__name__.lower()
    if "cancel" in name:
        return "cancelled"
    if "timeout" in name:
        return "timeout"
    if "connect" in name or "network" in name:
        return "connection_error"
    return "transport_error"
