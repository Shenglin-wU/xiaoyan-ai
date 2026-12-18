"""System API — status, diagnostics, agent info, open room, exposed tools."""

from __future__ import annotations

import os
import subprocess
import sys

from fastapi import APIRouter

from app import paths
from app.browser import service as browser_service
from app.config import get_settings
from app.db import database
from app.logging_setup import get_logger
from app.providers import provider_config
from app.security import keystore
from app.tools import registry

logger = get_logger("app.api.system")
api = APIRouter(prefix="/api")


def _release_version() -> str:
    """The packaged product version: the stamped build first, the source constant
    when running from a checkout. A checkout keeps the stamp of its last installer
    build (build_info.json is git-ignored), so there the source wins - after the bump
    to 0.1.88 the dev tree still said 0.1.87."""
    from app import RELEASE_VERSION, paths

    if (paths.PROJECT_ROOT / ".git").exists():
        return RELEASE_VERSION
    try:
        from app.runtime import build_identity

        stamped = str((build_identity.read() or {}).get("release_version") or "").strip()
        if stamped:
            return stamped
    except Exception:  # noqa: BLE001
        pass
    return RELEASE_VERSION


@api.get("/status")
def status() -> dict:
    settings = get_settings()
    provider = provider_config.active_provider()   # 單一來源(鎖 gemini),不讀可能過期的 DB 值
    # AI 大腦連線健康 (賈維斯化 §二): honest per-provider TLS/connection status.
    provider_health = {}
    try:
        from app.providers import provider_health as ph

        provider_health = ph.summary_for_status()
    except Exception as e:  # noqa: BLE001
        provider_health = {"error": str(e)[:120]}
    from app.runtime import lineage

    return {
        "lineage": lineage.fingerprint(),
        "ai_enabled": keystore.has_api_key(provider),
        "ai_provider": provider,
        "xiaoyan_room": str(paths.OUTPUT_WORKSPACE_PATH),
        "version": settings.version,
        # The number on the website, so the owner can tell what they are running
        # without opening a file. /api/status reported only 0.6.0-slice4, which
        # matches nothing they have ever seen.
        "release_version": _release_version(),
        "pid": os.getpid(),
        "project_root_hint": str(paths.PROJECT_ROOT),
        "paths": paths.summary(),
        "provider_health": provider_health,
    }


@api.get("/models")
def models() -> dict:
    """Which model serves which tier right now, and whether that was proven.

    ``verified`` is the distinction that matters: a pinned id is a guess about what
    the provider still runs, a verified one actually answered a call. A model listed
    by the provider but never called counts as neither.
    """
    from app.agent import model_availability, model_router

    provider = provider_config.active_provider()
    tiers = ("fast", "reasoning", "vision")
    return {
        "provider": provider,
        "tiers": {
            tier: {
                "model": model_router.select_model(provider, tier),
                "pinned": model_router._MODELS.get(provider, {}).get(tier),
                "verified": model_availability.preferred(provider, tier),
                "stale": model_availability.is_stale(provider, tier),
                "discovered": model_availability.discovered(provider, tier),
                "candidates": model_availability.candidates(
                    provider, tier, model_router._MODELS.get(provider, {}).get(tier, "")),
            }
            for tier in tiers
        },
        "unusable": model_availability.unusable(provider),
    }


@api.post("/models/refresh")
def refresh_models() -> dict:
    """Re-prove each tier by calling it. One tiny request per tier."""
    from app.agent import model_availability, model_router

    provider = provider_config.active_provider()
    tiers = ("fast", "reasoning", "vision")
    defaults = {t: model_router.select_model(provider, t) or "" for t in tiers}
    return model_availability.refresh(provider, tiers, defaults=defaults)


@api.get("/diagnostics")
def diagnostics() -> dict:
    checks = []

    provider = provider_config.active_provider()   # 單一來源(鎖 gemini),不讀可能過期的 DB 值
    if keystore.has_api_key(provider):
        checks.append({"status": "ok", "label": "AI 服務", "message": f"已設定（{provider}）"})
    else:
        checks.append({"status": "warning", "label": "AI 服務", "message": "尚未設定 API Key"})

    if browser_service.installed():
        bstate = browser_service.state()
        checks.append({"status": "ok", "label": "瀏覽器元件",
                       "message": f"已安裝（{bstate.get('state')}）"})
    else:
        checks.append({"status": "error", "label": "瀏覽器元件",
                       "message": "未安裝，請執行 playwright install chromium"})

    from app.desktop import service as desktop_service

    if desktop_service.capability_ok():
        checks.append({"status": "ok", "label": "桌面控制", "message": "已啟用（Windows）"})
    else:
        checks.append({"status": "warning", "label": "桌面控制", "message": "目前無法使用（非 Windows）"})

    from app import voice

    vstatus = voice.status()
    if vstatus["tts"]["available"]:
        checks.append({"status": "ok", "label": "語音回覆",
                       "message": f"可用（{vstatus['tts']['provider']}）"})
    else:
        checks.append({"status": "warning", "label": "語音回覆", "message": "尚未啟用"})

    exposed = registry.exposed_tool_names()
    checks.append({"status": "ok" if exposed else "warning", "label": "可用工具",
                   "message": f"{len(exposed)} 項已啟用" if exposed else "目前沒有啟用的工具"})

    checks.append({"status": "ok", "label": "資料位置", "message": str(paths.DATA_ROOT)})

    overall = "ok"
    if any(c["status"] == "error" for c in checks):
        overall = "error"
    elif any(c["status"] == "warning" for c in checks):
        overall = "warning"
    # AI 大腦連線健康 (賈維斯化 §二): honest per-provider status + a human label.
    provider_health = {}
    try:
        from app.providers import provider_health as ph

        provider_health = ph.summary_for_status()
    except Exception as e:  # noqa: BLE001
        provider_health = {"error": str(e)[:120]}
    return {"checks": checks, "version": get_settings().version, "overall": overall,
            "provider_health": provider_health}


@api.get("/capabilities")
def capabilities() -> dict:
    from app.agent import capabilities as caps

    return {"capabilities": caps.snapshot(), "summary": caps.summary_sentence()}


@api.get("/agent/info")
def agent_info() -> dict:
    return {
        "tasks": [],
        "reminders": [],
        "exposed_tools": registry.exposed_tool_names(),
    }


@api.get("/tools/contracts")
def tool_contracts() -> dict:
    return {"contracts": registry.validate_tool_contracts()}


@api.get("/cache/stats")
def cache_stats() -> dict:
    from app.agent import cache

    return {"caches": cache.all_stats()}


@api.post("/cache/clear")
def cache_clear() -> dict:
    from app.agent import cache

    return {"ok": True, "cleared": cache.clear_all()}


@api.post("/open-room")
def open_room() -> dict:
    room = paths.OUTPUT_WORKSPACE_PATH
    room.mkdir(parents=True, exist_ok=True)
    opened = False
    try:
        if sys.platform == "win32":
            os.startfile(str(room))  # type: ignore[attr-defined]
            opened = True
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(room)])
            opened = True
        else:
            subprocess.Popen(["xdg-open", str(room)])
            opened = True
    except Exception:  # noqa: BLE001
        opened = False
    return {"ok": True, "xiaoyan_room": str(room), "opened": opened}
