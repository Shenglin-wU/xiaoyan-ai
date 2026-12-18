"""Heartbeat registry (開發指令 Phase 1, §一.7-8).

Tracks the liveness of each runtime subsystem (api / agent_loop / browser /
desktop / file / voice / mobile_gateway) plus service-level bookkeeping
(started_at, last_heartbeat, restart_count, last_error, current_task,
connected_devices). `/healthz` and the tray read `aggregate()`.

Honest by construction: a subsystem that has not beaten within its TTL is
reported `stale`, not healthy; the desktop subsystem reports `desktop_unavailable`
when Windows is locked / the user is logged out (§一.9-10) instead of pretending
it can still drive windows.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Optional

SUBSYSTEMS = ("api", "agent_loop", "browser", "desktop", "file", "voice", "mobile_gateway")
DEFAULT_TTL_S = 60.0

_LOCK = threading.Lock()
_BEATS: dict[str, dict[str, Any]] = {}
_SERVICE: dict[str, Any] = {
    "started_at": None,
    "last_heartbeat": None,
    "restart_count": 0,
    "last_error": None,
    "current_task": None,
    "connected_devices": [],
}


def _now() -> float:
    return time.time()


def init(started_at: Optional[float] = None, restart_count: int = 0) -> None:
    with _LOCK:
        _BEATS.clear()
        _SERVICE["started_at"] = started_at if started_at is not None else _now()
        _SERVICE["restart_count"] = restart_count
        _SERVICE["last_heartbeat"] = _now()


def beat(name: str, *, healthy: bool = True, detail: str = "") -> None:
    with _LOCK:
        _BEATS[name] = {"at": _now(), "healthy": bool(healthy), "detail": detail}
        _SERVICE["last_heartbeat"] = _now()


def set_service(**kw: Any) -> None:
    with _LOCK:
        for k, v in kw.items():
            if k in _SERVICE:
                _SERVICE[k] = v


def record_restart(error: str = "") -> None:
    with _LOCK:
        _SERVICE["restart_count"] = int(_SERVICE.get("restart_count", 0)) + 1
        if error:
            _SERVICE["last_error"] = error


def _subsystem_view(name: str, ttl: float, now: float) -> dict[str, Any]:
    b = _BEATS.get(name)
    if b is None:
        return {"name": name, "state": "unknown", "healthy": False,
                "age_s": None, "detail": ""}
    age = now - b["at"]
    if age > ttl:
        return {"name": name, "state": "stale", "healthy": False,
                "age_s": round(age, 1), "detail": b.get("detail", "")}
    state = "healthy" if b["healthy"] else "unhealthy"
    return {"name": name, "state": state, "healthy": bool(b["healthy"]),
            "age_s": round(age, 1), "detail": b.get("detail", "")}


def probe_desktop() -> dict[str, Any]:
    """Honest desktop availability — desktop_unavailable when locked / logged out
    (§一.9-10). Never claims full control on a lock screen."""
    try:
        from app.runtime import session_state

        st = session_state.detect()
        if not st["interactive"]:
            return {"healthy": False, "detail": st["reason"]}
        return {"healthy": True, "detail": "interactive_session"}
    except Exception as e:  # noqa: BLE001
        return {"healthy": False, "detail": f"probe_error:{type(e).__name__}"}


def aggregate(ttl: float = DEFAULT_TTL_S) -> dict[str, Any]:
    now = _now()
    with _LOCK:
        subs = [_subsystem_view(n, ttl, now) for n in SUBSYSTEMS]
        service = dict(_SERVICE)
    # The overall service is "ok" if api + agent_loop are healthy; other subsystems
    # may legitimately be unavailable (e.g. desktop on a lock screen) without the
    # whole service being down.
    core = {s["name"]: s for s in subs}
    ok = bool(core.get("api", {}).get("healthy") and core.get("agent_loop", {}).get("healthy"))
    uptime = round(now - service["started_at"], 1) if service.get("started_at") else None
    return {"ok": ok, "subsystems": subs, "service": service, "uptime_s": uptime}
