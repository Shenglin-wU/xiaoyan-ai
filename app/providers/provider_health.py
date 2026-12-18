"""Provider health (賈維斯化 §二) — aggregate brain-connection status across LLM
providers for /api/status + the startup probe, with a short TTL cache and a
human-friendly brain-state label. Honest: missing_key is NOT a failure; a real TLS
problem is reported as tls_error with a suggested fix.
"""

from __future__ import annotations

import time
from typing import Any, Optional

PROVIDERS = ("gemini", "openai", "claude", "openrouter")
_CACHE: dict[str, Any] = {"data": None, "ts": 0.0}
_TTL = 60.0


# How long a snapshot says anything about now. It used to be kept for the life of the
# process: on a new install the startup probe ran before any key existed (「missing_key」),
# nothing refreshed it, and the first sentence after the key was pasted was refused
# without being tried - while the reply's own fresh check said the provider was fine:
# 「Gemini 連得上，但這次的請求沒被接受——這是小言這邊的問題」 (two new users, 2026-10-27 and
# 2026-11-15; the second sentence worked because that reply had refreshed the snapshot).
SNAPSHOT_KEEP_S = 180.0


def cached() -> dict[str, Any] | None:
    """Return the latest background probe without performing network I/O - while it
    is recent enough to mean something (SNAPSHOT_KEEP_S)."""
    data = _CACHE.get("data")
    if not isinstance(data, dict) or time.monotonic() - float(_CACHE.get("ts") or 0.0) > SNAPSHOT_KEEP_S:
        return None
    return data


def forget() -> None:
    """Whatever was known is about another key or another provider (a key was saved or
    removed, the provider was changed)."""
    _CACHE.update(data=None, ts=0.0)


def _key_for(provider: str) -> Optional[str]:
    # Single source of truth (賈維斯化前端接線 §二) — same key /api/chat uses.
    try:
        from app.providers import provider_config

        return provider_config.get_active_key(provider)
    except Exception:  # noqa: BLE001
        return None


def check(force: bool = False, *, timeout: float = 8.0) -> dict[str, Any]:
    """Probe every provider; cache for _TTL seconds. Returns
    {providers:{name:status}, details:{name:{...}}, ssl_backend, brain_state, checked_at}."""
    now = time.monotonic()
    if not force and _CACHE["data"] is not None and (now - _CACHE["ts"]) < _TTL:
        return _CACHE["data"]
    from app.providers import connectivity_probe, http_client_factory

    details: dict[str, Any] = {}
    statuses: dict[str, str] = {}
    for p in PROVIDERS:
        d = connectivity_probe.probe(p, api_key=_key_for(p), timeout=timeout)
        details[p] = d
        statuses[p] = d["status"]
    from app.providers import provider_config

    active = provider_config.active_provider()
    active_status = statuses.get(active, "unsupported")
    data = {
        "providers": statuses,
        "details": details,
        "active_provider": active,
        "active_status": active_status,
        "ssl_backend": http_client_factory.ssl_backend(),
        # Product routing and user-facing state follow only the selected
        # provider. Other providers remain diagnostics and cannot mask it.
        "brain_state": brain_state({active: active_status}),
        "any_ok": active_status == "ok",
        "checked_at_epoch_unused": True,   # wall clock not used (cron-safe)
    }
    _CACHE.update(data=data, ts=now)
    return data


def brain_state(statuses: dict[str, str]) -> dict[str, str]:
    """A human label for the UI: 正常 / 憑證連線異常 / API Key 未設定 / 連線異常."""
    vals = set(statuses.values())
    if "ok" in vals:
        return {"label": "正常", "code": "ok",
                "message": "AI 大腦連線正常。"}
    if "rate_limited" in vals:
        return {"label": "額度忙碌", "code": "rate_limited",
                "message": "AI 免費額度暫時忙碌，稍等幾秒再試；期間低風險任務仍可用本機能力。"}
    if "tls_error" in vals:
        return {"label": "憑證連線異常", "code": "tls_error",
                "message": "AI 大腦的安全憑證連線異常；低風險任務我可用本機能力先完成。"}
    if "auth_error" in vals:
        return {"label": "API Key 異常", "code": "auth_error",
                "message": "AI 大腦的 API Key 可能無效，請到設定頁重新輸入。"}
    if vals and vals.issubset({"missing_key", "unsupported"}):
        return {"label": "API Key 未設定", "code": "missing_key",
                "message": "尚未設定 AI 大腦的 API Key；設定後我就能處理需要思考的任務。"}
    return {"label": "連線異常", "code": "network_error",
            "message": "目前連不到 AI 服務，請檢查網路。"}


def summary_for_status() -> dict[str, Any]:
    """The compact provider_health block for /api/status."""
    d = check()
    return {"providers": d["providers"], "active_provider": d["active_provider"],
            "active_status": d["active_status"], "ssl_backend": d["ssl_backend"],
            "brain_state": d["brain_state"], "details": d["details"]}
