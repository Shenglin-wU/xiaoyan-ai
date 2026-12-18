"""Authenticated commercial STT relay; Azure credentials stay on the website."""

from __future__ import annotations

import hashlib
import threading
import time
from typing import Any

from app.providers import http_client_factory
from app.voice.stt.base import STTProvider
from app.voice.stt.circuit_breaker import CircuitBreaker
from app.voice.stt.runtime_state import record
from app.voice.stt import remote_request

_breaker = CircuitBreaker(threshold=1, cooldown_s=15.0)
_settings_lock = threading.Lock()
_token_fingerprint = ""


def _refresh_auth_generation(token: str) -> None:
    """Reset stale provider health when login state or token changes.

    Only a short one-way fingerprint is retained.  The desktop token itself is
    never copied into diagnostics or provider state.
    """
    global _token_fingerprint
    fingerprint = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16] if token else ""
    with _settings_lock:
        if fingerprint != _token_fingerprint:
            _token_fingerprint = fingerprint
            _breaker.reset()


def relay_enabled() -> bool:
    """Off unless switched on (XIAOYAN_STT_RELAY=1).

    2026-09-17: the owner decided not to run Azure on the site; every user brings
    their own Gemini key anyway (it is required to use 小言 at all), and that key
    now does the recognition. Calling an unconfigured relay only cost time.
    """
    import os

    return os.environ.get("XIAOYAN_STT_RELAY", "").strip().lower() in {"1", "true", "yes", "on"}


class SpeechRelaySTT(STTProvider):
    name = "xiaoyan_stt_relay"
    enabled = True

    def _settings(self) -> tuple[str, str]:
        from app.orb import auth

        site = auth.SITE.rstrip("/")
        if site not in {"https://twfzai.com", "http://127.0.0.1:5000"}:
            return "", ""
        token = auth.stored_token().strip()
        _refresh_auth_generation(token)
        return site + "/api/desktop/stt/transcribe", token

    def available(self) -> bool:
        if not relay_enabled():
            return False
        endpoint, token = self._settings()
        return bool(endpoint and token and _breaker.allow())

    def transcribe(self, audio: Any, *, language: str = "zh-TW", **kwargs) -> dict:
        started = time.perf_counter()
        endpoint, token = self._settings()
        cancel_event = kwargs.get("cancel_event")
        if cancel_event is not None and cancel_event.is_set():
            return self._failure("cancelled", started)
        if not endpoint or not token:
            return self._failure("relay_not_authenticated", started)
        if not _breaker.allow():
            return self._failure("circuit_open", started)
        from app.voice.stt.azure_provider import _wav_bytes

        if isinstance(audio, (bytes, bytearray)):
            body = bytes(audio)
            content_type = str(kwargs.get("content_type") or "application/octet-stream")
        else:
            body = _wav_bytes(audio, int(kwargs.get("sample_rate") or 16000))
            content_type = "audio/wav"

        try:
            with http_client_factory.make_httpx_client(timeout=2.5) as client:
                response = remote_request.post(
                    client,
                    endpoint,
                    cancel_event=cancel_event,
                    content=body,
                    headers={
                        "Authorization": "Bearer " + token,
                        "Content-Type": content_type,
                        "X-Xiaoyan-STT-Language": "en" if str(language).startswith("en") else "zh-TW",
                    },
                )
            if cancel_event is not None and cancel_event.is_set():
                return self._failure("cancelled", started)
            if response.status_code != 200:
                reason = _site_reason(response) or _http_reason(int(response.status_code))
                _breaker.failure(reason, cooldown_s=_response_cooldown(response, reason))
                return self._failure(reason, started)
            data = response.json()
            candidates = list(data.get("candidates") or [])[:3]
            text = str(data.get("text") or (candidates[0].get("text") if candidates else "") or "").strip()
            if not text:
                return self._failure("empty_transcript", started)
            _breaker.success()
            result = {
                "ok": True, "text": text, "candidates": candidates or [{
                    "text": text, "confidence": float(data.get("confidence") or 0.5),
                    "language": data.get("language") or "zh-TW", "source": self.name,
                }],
                "confidence": float(data.get("confidence") or 0.5),
                "language": data.get("language") or "zh-TW",
                "source": self.name, "reason": "ok",
                "route": "commercial_relay",
                "latency_s": time.perf_counter() - started,
            }
            record(provider=self.name, ok=True, latency_ms=result["latency_s"] * 1000,
                   reason="ok", route="commercial_relay")
            return result
        except Exception as exc:  # noqa: BLE001
            reason = _exception_reason(exc)
            if reason != "cancelled":
                _breaker.failure(reason)
            return self._failure(reason, started)

    def _failure(self, reason: str, started: float) -> dict:
        latency = time.perf_counter() - started
        record(provider=self.name, ok=False, latency_ms=latency * 1000,
               reason=reason, route="commercial_relay")
        return {"ok": False, "text": "", "candidates": [], "source": self.name,
                "reason": reason, "route": "commercial_relay", "latency_s": latency}

    def capabilities(self) -> dict:
        endpoint, token = self._settings()
        from app.voice.stt.runtime_state import provider_status

        observed = provider_status(self.name)
        selectable = self.available()
        return {"provider": self.name,
                "available": observed["state"] == "available",
                "availability_state": observed["state"],
                "selectable": selectable, "configured": bool(endpoint and token),
                "last_reason": observed["reason"],
                "last_latency_ms": observed["latency_ms"], "enabled": True,
                "mode": "authenticated_backend_relay", "authenticated": bool(token),
                "endpoint_configured": bool(endpoint), "azure_key_on_device": False,
                "circuit_breaker": _breaker.status(), "languages": ["zh-TW", "zh", "en"]}


def _http_reason(status: int) -> str:
    if status == 401:
        return "unauthorized"
    if status == 403:
        return "forbidden"
    if status == 429:
        return "rate_limited"
    if status == 404:
        return "relay_endpoint_missing"
    if status == 504:
        return "timeout"
    if status == 502:
        return "service_unavailable"
    if status >= 500:
        return "service_unavailable"
    return f"http_{status}"


# The site names its failure in the body; 「service_unavailable」 for every 502 hid
# that the relay had never been configured (no Azure key on the server), and the
# relay was retried every 15 s for a whole session.
_SITE_NOT_READY = {"stt_service_not_configured", "stt_endpoint_not_trusted",
                   "membership_inactive", "device_not_authorized", "email_not_verified"}


def _site_reason(response: Any) -> str:
    try:
        error = str((response.json() or {}).get("error") or "").strip()
    except Exception:  # noqa: BLE001
        return ""
    return error[:60] if error.replace("_", "").isalnum() else ""


def _response_cooldown(response: Any, reason: str) -> float:
    if reason in _SITE_NOT_READY:
        return 3600.0
    if reason in {"unauthorized", "forbidden"}:
        return 60.0
    if reason == "rate_limited":
        try:
            value = float(response.headers.get("Retry-After") or 15.0)
        except (AttributeError, TypeError, ValueError):
            value = 15.0
        return max(1.0, min(value, 120.0))
    return 15.0


def _exception_reason(exc: Exception) -> str:
    name = type(exc).__name__.lower()
    if "cancel" in name:
        return "cancelled"
    if "timeout" in name:
        return "timeout"
    if "connect" in name or "network" in name:
        return "connection_error"
    return "transport_error"
