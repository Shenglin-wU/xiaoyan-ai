"""Privacy-safe runtime telemetry for the active STT route."""

from __future__ import annotations

import threading
import time
from collections import deque

_lock = threading.Lock()
_events: deque[dict] = deque(maxlen=100)


def record(*, provider: str, ok: bool, latency_ms: float, reason: str = "",
           route: str = "", fallback_reason: str = "") -> None:
    event = {
        "provider": str(provider or "unknown"),
        "ok": bool(ok),
        "latency_ms": round(max(0.0, float(latency_ms or 0.0)), 1),
        "reason": str(reason or ("ok" if ok else "unknown"))[:80],
        "route": str(route or "")[:40],
        "fallback_reason": str(fallback_reason or "")[:80],
        "at": round(time.time(), 3),
    }
    with _lock:
        _events.append(event)


def status() -> dict:
    with _lock:
        recent = list(_events)
    last = recent[-1] if recent else {}
    successful = next((item for item in reversed(recent) if item.get("ok")), {})
    fallback = next((item for item in reversed(recent)
                     if item.get("fallback_reason") or not item.get("ok")), {})
    return {
        "active_provider": successful.get("provider") or last.get("provider") or "none",
        "last_provider": last.get("provider") or "none",
        "last_latency_ms": last.get("latency_ms"),
        "last_reason": last.get("reason") or "not_used_yet",
        "last_route": last.get("route") or "",
        "fallback_reason": fallback.get("fallback_reason") or fallback.get("reason") or "",
        "recent": recent[-10:],
    }


def provider_status(provider: str) -> dict:
    """Return the latest real attempt for one provider without probing it."""
    with _lock:
        event = next(
            (item for item in reversed(_events) if item.get("provider") == provider),
            None,
        )
    if event is None:
        return {"state": "not_tested", "reason": "not_used_yet", "latency_ms": None}
    return {
        "state": "available" if event.get("ok") else "unavailable",
        "reason": event.get("reason") or ("ok" if event.get("ok") else "unknown"),
        "latency_ms": event.get("latency_ms"),
        "route": event.get("route") or "",
    }


def reset() -> None:
    with _lock:
        _events.clear()
