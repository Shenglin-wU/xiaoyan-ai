"""Field diagnostic bundle for production install testing.

The bundle intentionally avoids browser history, cookies, passwords, full user
documents, and raw auth tokens. It only records runtime health, package status,
redacted account state, update metadata, and recent Xiaoyan logs.
"""

from __future__ import annotations

import datetime as _dt
import json
import platform
import re
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from app import RELEASE_VERSION, __version__, paths
from app.runtime import startup_diagnostics


LOG_FILES = (
    "first-run-setup.log",
    "server.log",
    "server-error.log",
    "orb_voice.log",
)


def _tail(path: Path, lines: int = 180) -> str:
    try:
        if not path.exists() or path.stat().st_size > 4_000_000:
            return ""
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except Exception as exc:  # noqa: BLE001
        return f"log_unreadable:{type(exc).__name__}"


def _redact_email(email: str) -> str:
    email = (email or "").strip()
    if "@" not in email:
        return ""
    user, domain = email.split("@", 1)
    if len(user) <= 2:
        masked = user[:1] + "*"
    else:
        masked = user[:2] + "***" + user[-1:]
    return masked + "@" + domain


_SENSITIVE_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE), "Bearer <redacted>"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "<email>"),
    (re.compile(r"[A-Za-z]:\\(?:[^\\/:*?\"<>|\r\n]+\\)*[^\\/:*?\"<>|\r\n]*"), "<path>"),
    (re.compile(r"(?i)(token|key|secret|password)=([^&\s]+)"), r"\1=<redacted>"),
)


def _redact_sensitive_text(value: Any, *, limit: int = 160) -> str:
    text = str(value or "")[:limit]
    for pattern, replacement in _SENSITIVE_TEXT_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _safe_skill_retry_result(result: Any) -> dict[str, Any] | None:
    if not isinstance(result, dict):
        return None
    safe: dict[str, Any] = {}
    for key in ("ok", "processed", "uploaded", "dropped", "remaining", "queued"):
        if key in result:
            safe[key] = result.get(key)
    if "reason" in result:
        safe["reason"] = _redact_sensitive_text(result.get("reason"))
    if "reasons" in result:
        safe["reasons"] = [
            _redact_sensitive_text(item)
            for item in list(result.get("reasons") or [])[:8]
        ]
    safe["privacy"] = "counts_and_reason_codes_only_no_token_no_skill_content"
    return safe


def _auth_summary() -> dict[str, Any]:
    try:
        from app.orb import auth

        token = auth.stored_token()
        return {
            "site": auth.SITE,
            "has_token": bool(token),
            "email": _redact_email(auth.stored_email()),
            "has_key_marker": bool(auth.has_key()),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def _voice_summary() -> dict[str, Any]:
    try:
        from app.orb import voice_native
        from app.voice import diagnostics as voice_diagnostics

        health = {}
        inst = getattr(voice_native.NativeVoice, "_instance", None)
        if inst and hasattr(inst, "health"):
            health = inst.health()
        return voice_diagnostics.summarize_native_health(health)
    except Exception as exc:  # noqa: BLE001
        return {"overall": "unknown", "issues": [f"{type(exc).__name__}: {exc}"], "advice": []}


def _update_summary() -> dict[str, Any]:
    try:
        from app.orb import auth, updater

        info = auth.latest_version()
        plan = updater.update_plan(info, current_version=RELEASE_VERSION)
        return {
            "current_version": RELEASE_VERSION,
            "latest_version": plan.get("version") or info.get("version") or "",
            "can_install": bool(plan.get("can_install")),
            "stage": plan.get("stage", ""),
            "signature_enforced": bool(plan.get("signature_enforced")),
            "sha256_present": bool(plan.get("sha256")),
            "reason": plan.get("reason", ""),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def _network_summary() -> dict[str, Any]:
    try:
        from app.orb import auth

        url = auth.SITE.rstrip("/") + "/"
    except Exception:  # noqa: BLE001
        url = "https://twfzai.com/"
    t0 = time.perf_counter()
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "XiaoyanDiag/1.0"})
        with urllib.request.urlopen(req, timeout=3) as r:
            status = int(getattr(r, "status", 0) or 0)
        return {
            "site": url,
            "reachable": 200 <= status < 500,
            "status": status,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "site": url,
            "reachable": False,
            "reason": f"{type(exc).__name__}: {str(exc)[:160]}",
            "latency_ms": int((time.perf_counter() - t0) * 1000),
        }


def _tts_summary() -> dict[str, Any]:
    try:
        from app.orb import voice_out
        from app.voice import latency_metrics, tts_manager, tts_provider_registry

        status = tts_provider_registry.status()
        providers = status.get("providers") or []
        recent_response = latency_metrics.response_summary()
        response_count = int(recent_response.get("response_count") or 0)
        output_enabled = bool(voice_out.is_enabled())
        evidence_hint = "ok"
        if not output_enabled:
            evidence_hint = "voice_output_disabled"
        elif response_count <= 0:
            evidence_hint = "no_tts_start_samples_yet"
        next_actions: list[str] = []
        if not status.get("available"):
            next_actions.append("Run the voice engine installer or check TTS provider availability.")
        if not output_enabled:
            next_actions.append("Enable Xiaoyan spoken replies in the desktop orb before voice testing.")
        if response_count <= 0:
            next_actions.append("Run one real microphone command and confirm Xiaoyan starts speaking.")
            next_actions.append("If text appears but no speech starts, inspect recent_response reasons and orb_voice.log.")
        elif int(recent_response.get("failure_count") or 0) > 0:
            next_actions.append("Review recent_response reasons for failed spoken replies.")
        return {
            "available": bool(status.get("available")),
            "output_enabled": output_enabled,
            "selected": status.get("selected") or "",
            "providers": [
                {"name": p.get("name") or p.get("provider") or "unknown",
                 "available": bool(p.get("available")),
                 "reason": p.get("reason", "")}
                for p in providers[:8]
            ],
            "prewarm_supported": hasattr(tts_manager, "prewarm"),
            "recent_response": recent_response,
            "evidence_hint": evidence_hint,
            "next_actions": next_actions,
            "next_check": (
                "Enable spoken replies, run a real voice command, and wait until Xiaoyan starts speaking."
                if evidence_hint != "ok" else ""
            ),
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def _environment_summary() -> dict[str, Any]:
    try:
        from app.context import computer_environment
        from app.agent import human_web_operation

        snap = computer_environment.snapshot(include_apps=True, include_browser=True,
                                             include_tabs=True, app_limit=40)
        apps = snap.get("installed_apps") or {}
        browser = snap.get("browser") or {}
        return {
            "privacy": snap.get("privacy") or {},
            "installed_app_count": apps.get("count", 0),
            "installed_app_categories": apps.get("categories", {}),
            "active_window_available": bool((snap.get("active_window") or {}).get("available")),
            "browser_available": bool(browser.get("available")),
            "browser_tab_count": browser.get("tab_count", 0),
            "browser_domains": (browser.get("domains") or [])[:20],
            "web_operation_playbook": human_web_operation.checklist(),
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def _relay_summary() -> dict[str, Any]:
    try:
        from app.orb import relay_client

        return {
            "poll_interval_s": relay_client.POLL_INTERVAL_S,
            "max_file_mb": round(relay_client._MAX_PUSH_FILE_BYTES / (1024 * 1024), 1),
            "transcript_items": relay_client._MAX_TRANSCRIPT_ITEMS,
            "remote_high_risk_policy": "blocked_on_remote_requires_local_confirmation",
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def _skill_marketplace_summary() -> dict[str, Any]:
    try:
        from app.agent import skill_share
        from app.runtime import keepalive

        status = skill_share.queued_upload_status()
        keepalive_status = keepalive.status()
        return {
            "upload_queue": {
                "queued": int(status.get("queued") or 0),
                "reasons": list(status.get("reasons") or [])[:8],
                "privacy": status.get("privacy"),
            },
            "auto_retry": {
                "last_attempt_at": keepalive_status.get("last_skill_queue_retry_at"),
                "last_result": _safe_skill_retry_result(
                    keepalive_status.get("last_skill_queue_retry_result")
                ),
                "interval_env": "XIAOYAN_SKILL_UPLOAD_RETRY_S",
                "privacy": "counts_and_reason_codes_only_no_token_no_skill_content",
            },
            "retry_endpoint": "/api/skills/upload-queue/retry",
            "market_endpoint": "/api/skills/market",
            "install_zip_endpoint": "/api/skills/install-zip",
            "privacy": "counts_and_reason_codes_only_no_token_no_skill_content",
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def build_payload() -> dict[str, Any]:
    from app.runtime import (field_acceptance, goal_status, process_metrics, quality_metrics,
                             release_status, skill_marketplace_status,
                             upgrade_guard, voice_acceptance)
    from app.voice import latency_metrics
    try:
        from app.db import database

        assistant_name = database.get_setting("assistant_nickname", "小言") or "小言"
    except Exception:  # noqa: BLE001
        assistant_name = "小言"

    logs = {}
    for name in LOG_FILES:
        logs[name] = _tail(paths.LOGS_PATH / name)
    return {
        "created_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "app": {
            "internal_version": __version__,
            "release_version": RELEASE_VERSION,
            "python": sys.version,
            "platform": platform.platform(),
        },
        "process_resources": process_metrics.snapshot(),
        "paths": {
            "data_root": str(paths.DATA_ROOT),
            "logs_path": str(paths.LOGS_PATH),
        },
        "startup": startup_diagnostics.run(),
        "network": _network_summary(),
        "voice": _voice_summary(),
        "voice_latency": latency_metrics.summary(),
        "quality_scorecard": quality_metrics.scorecard(),
        "release_status": release_status.summary(),
        "goal_status": goal_status.summary(),
        "voice_acceptance": voice_acceptance.plan(assistant_name=assistant_name),
        "field_acceptance": field_acceptance.plan(),
        "skill_marketplace_status": skill_marketplace_status.summary(),
        "tts": _tts_summary(),
        "auth": _auth_summary(),
        "update": _update_summary(),
        "update_preservation": upgrade_guard.verify_after_update(),
        "environment": _environment_summary(),
        "mobile_relay": _relay_summary(),
        "skill_marketplace": _skill_marketplace_summary(),
        "logs": logs,
    }


def write_bundle(output_dir: str | Path | None = None) -> dict[str, Any]:
    out_dir = Path(output_dir) if output_dir else paths.LOGS_PATH
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"xiaoyan_diagnostic_bundle_{stamp}.json"
    payload = build_payload()
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    issues = []
    if not payload.get("startup", {}).get("ok"):
        issues.append("startup")
    if payload.get("voice", {}).get("overall") in {"broken", "needs_attention"}:
        issues.append("voice")
    if not payload.get("auth", {}).get("has_token"):
        issues.append("auth_not_logged_in")
    if not payload.get("network", {}).get("reachable"):
        issues.append("network")
    if not payload.get("tts", {}).get("available"):
        issues.append("tts")
    elif payload.get("tts", {}).get("evidence_hint") in {
        "voice_output_disabled", "no_tts_start_samples_yet",
    }:
        issues.append(payload["tts"]["evidence_hint"])
    if payload.get("update_preservation", {}).get("available") and not payload.get("update_preservation", {}).get("ok"):
        issues.append("update_preservation")
    if int(((payload.get("skill_marketplace") or {}).get("upload_queue") or {}).get("queued") or 0) > 0:
        issues.append("skill_upload_queue_pending")
    missing_gates = (
        ((payload.get("release_status") or {}).get("formal") or {})
        .get("missing_required_gates") or []
    )
    for gate in missing_gates[:6]:
        issues.append(f"release_gate_missing:{gate}")
    return {"ok": True, "path": str(path), "issues": issues, "payload": payload}
