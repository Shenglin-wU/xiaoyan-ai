"""Runtime / service-status API (開發指令 Phase 1, §三/§十三).

One honest, shared view of the SERVICE state (online / paused / busy / locked /
…) + per-subsystem heartbeats that the desktop UI, the tray and the mobile
client all read. Pause / resume gate NEW tasks only — they never touch the
Interrupt Channel (a running task can always be stopped).
"""

from __future__ import annotations

from fastapi import APIRouter

from app import RELEASE_VERSION, __version__
from app.logging_setup import get_logger
from app.runtime import heartbeat, keepalive, lifecycle, process_metrics, service_manager, session_state

logger = get_logger("app.api.runtime")
api = APIRouter(prefix="/api")


def _status_payload() -> dict:
    agg = heartbeat.aggregate()
    sess = session_state.detect()
    return {
        "version": __version__,
        "release_version": RELEASE_VERSION,
        "service_state": lifecycle.get_state(),
        "accepting_new_tasks": lifecycle.accepts_new_task(),
        "paused": lifecycle.is_paused(),
        "current_task": lifecycle.current_task(),
        "session": sess,
        "desktop_available": sess["interactive"],
        "autostart_enabled": _autostart_enabled(),
        "supervised": service_manager.is_running(),
        "supervisor": service_manager.read_state(),
        "keepalive": keepalive.status(),
        "process_resources": process_metrics.snapshot(),
        **agg,
    }


# Whether 小言 starts with Windows is asked by running schtasks.exe (~36 ms and a new
# process). The orb reads this status every 2 s and looks only at `service_state`: that was
# about 1,800 process launches an hour for an answer that changes when the owner changes
# it (measured 2026-11-11). Kept for a minute; switching it here asks again at once.
AUTOSTART_KEPT_S = 60.0
_AUTOSTART: dict = {"asked": None, "at": 0.0, "value": False}


def _autostart_enabled() -> bool:
    import time

    ask = service_manager.is_autostart_enabled
    now = time.monotonic()
    if _AUTOSTART["asked"] is ask and now - _AUTOSTART["at"] < AUTOSTART_KEPT_S:
        return bool(_AUTOSTART["value"])
    value = bool(ask())
    _AUTOSTART.update({"asked": ask, "at": now, "value": value})
    return value


def _autostart_changed() -> None:
    _AUTOSTART["asked"] = None


@api.get("/runtime/status")
def runtime_status() -> dict:
    return {"ok": True, **_status_payload()}


@api.get("/runtime/diagnostics")
def runtime_diagnostics() -> dict:
    from app.runtime import startup_diagnostics

    return {"ok": True, "diagnostics": startup_diagnostics.run()}


@api.post("/runtime/diagnostic-bundle")
def runtime_diagnostic_bundle() -> dict:
    from app.runtime import diagnostic_bundle

    res = diagnostic_bundle.write_bundle()
    return {"ok": True, "bundle": {k: v for k, v in res.items() if k != "payload"}}


@api.get("/runtime/doctor")
def runtime_doctor() -> dict:
    from app.runtime import doctor

    return doctor.run()


@api.post("/runtime/doctor/repair/{repair_id}")
def runtime_doctor_repair(repair_id: str) -> dict:
    from app.runtime import doctor

    return doctor.repair(repair_id)


@api.get("/runtime/voice-latency")
def runtime_voice_latency() -> dict:
    from app.voice import latency_metrics

    return {"ok": True, "voice_latency": latency_metrics.summary()}


@api.get("/runtime/quality-scorecard")
def runtime_quality_scorecard() -> dict:
    from app.runtime import quality_metrics

    return {"ok": True, "quality_scorecard": quality_metrics.scorecard()}


@api.get("/runtime/release-status")
def runtime_release_status() -> dict:
    from app.runtime import release_status

    return {"ok": True, "release_status": release_status.summary()}


@api.get("/runtime/voice-acceptance-session")
def runtime_voice_acceptance_session() -> dict:
    from app.db import database
    from app.runtime import voice_acceptance

    assistant_name = database.get_setting("assistant_nickname", "小言") or "小言"
    return {"ok": True, "voice_acceptance": voice_acceptance.plan(assistant_name=assistant_name)}


@api.get("/runtime/field-acceptance-session")
def runtime_field_acceptance_session() -> dict:
    from app.runtime import field_acceptance

    return {"ok": True, "field_acceptance": field_acceptance.plan()}


@api.get("/runtime/skill-marketplace-status")
def runtime_skill_marketplace_status() -> dict:
    from app.runtime import skill_marketplace_status

    return {"ok": True, "skill_marketplace_status": skill_marketplace_status.summary()}


@api.get("/runtime/goal-status")
def runtime_goal_status() -> dict:
    from app.runtime import goal_status

    return {"ok": True, "goal_status": goal_status.summary()}


@api.get("/runtime/update-preservation")
def runtime_update_preservation() -> dict:
    from app.runtime import upgrade_guard

    return {"ok": True, "update_preservation": upgrade_guard.verify_after_update()}


@api.post("/runtime/pause")
def runtime_pause() -> dict:
    st = lifecycle.pause()
    logger.info("runtime paused (accepting_new_tasks=%s)", st["accepting_new_tasks"])
    return {"ok": True, "state": st["state"], "accepting_new_tasks": st["accepting_new_tasks"]}


@api.post("/runtime/resume")
def runtime_resume() -> dict:
    st = lifecycle.resume()
    return {"ok": True, "state": st["state"], "accepting_new_tasks": st["accepting_new_tasks"]}


@api.post("/runtime/autostart/enable")
def autostart_enable() -> dict:
    _autostart_changed()
    try:
        return {"ok": True, **service_manager.install_autostart()}
    finally:
        _autostart_changed()


@api.post("/runtime/autostart/disable")
def autostart_disable() -> dict:
    _autostart_changed()
    try:
        return {"ok": True, **service_manager.uninstall_autostart()}
    finally:
        _autostart_changed()
