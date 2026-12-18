"""Runtime keepalive for long standby sessions.

The app is expected to sit overnight. This loop keeps status honest and prevents
voice reply from paying cold-start latency after long idle periods.
"""

from __future__ import annotations

import os
import threading
import time

from app.logging_setup import get_logger

logger = get_logger("app.runtime.keepalive")

_STOP = threading.Event()
_THREAD: threading.Thread | None = None
_LAST_TTS_WARM = 0.0
_LAST_SKILL_QUEUE_RETRY = 0.0
_STATE_LOCK = threading.Lock()
_STATE = {
    "started_at": None,
    "last_tick_at": None,
    "last_success_at": None,
    "last_error": "",
    "tick_count": 0,
    "last_tts_warm_at": None,
    "last_tts_warm_result": None,
    "last_skill_queue_retry_at": None,
    "last_skill_queue_retry_result": None,
    "last_tick_monotonic": None,
    "resume_count": 0,
    "last_resume_at": None,
    "last_resume_gap_s": None,
}


def _interval_s(name: str, default: float) -> float:
    try:
        return max(5.0, float(os.environ.get(name, default)))
    except Exception:  # noqa: BLE001
        return default


def tick(*, force_tts_warm: bool = False) -> dict:
    """One keepalive pass. Purely best-effort; never raises."""
    global _LAST_TTS_WARM, _LAST_SKILL_QUEUE_RETRY
    out = {"ok": True, "tts_warm": None, "skill_queue_retry": None, "resume_detected": False}
    now_started = time.time()
    now_monotonic = time.monotonic()
    with _STATE_LOCK:
        previous_monotonic = _STATE.get("last_tick_monotonic")
        _STATE["last_tick_at"] = now_started
        _STATE["last_tick_monotonic"] = now_monotonic
        _STATE["tick_count"] = int(_STATE.get("tick_count") or 0) + 1
        expected_interval = _interval_s("XIAOYAN_RUNTIME_KEEPALIVE_S", 30)
        resume_gap = (now_monotonic - float(previous_monotonic)) if previous_monotonic else 0.0
        resume_detected = resume_gap > max(15.0, expected_interval * 2.5)
        if resume_detected:
            _STATE["resume_count"] = int(_STATE.get("resume_count") or 0) + 1
            _STATE["last_resume_at"] = now_started
            _STATE["last_resume_gap_s"] = round(resume_gap, 1)
    if resume_detected:
        out["resume_detected"] = True
        out["resume_gap_s"] = round(resume_gap, 1)
        force_tts_warm = True
        try:
            from app.orb import cloud_stt

            cloud_stt.reset_connection()
        except Exception as e:  # noqa: BLE001
            logger.info("resume STT transport reset skipped: %s", type(e).__name__)
        logger.info("system resume detected after %.1fs gap", resume_gap)
    try:
        from app.runtime import heartbeat, lifecycle

        heartbeat.beat("api", healthy=True, detail="keepalive")
        if lifecycle.accepts_new_task():
            heartbeat.beat("agent_loop", healthy=True, detail="ready")

        d = heartbeat.probe_desktop()
        heartbeat.beat("desktop", healthy=bool(d.get("healthy")),
                       detail=str(d.get("detail", "")))

        try:
            from app import paths

            heartbeat.beat("file", healthy=paths.DATA_ROOT.exists(), detail="data_root")
        except Exception as e:  # noqa: BLE001
            heartbeat.beat("file", healthy=False, detail=f"file_probe:{type(e).__name__}")

        try:
            from app.browser import existing_browser_executor as uia

            win = uia.find_normal_browser_window()
            heartbeat.beat("browser", healthy=bool(win),
                           detail=(win or {}).get("browser", "no_normal_browser"))
        except Exception as e:  # noqa: BLE001
            heartbeat.beat("browser", healthy=False, detail=f"browser_probe:{type(e).__name__}")

        try:
            from app.voice import standby_runtime

            st = standby_runtime.start_if_enabled()
            voice_ok = (bool(st.get("running")) or not bool(st.get("enabled"))
                        or bool(st.get("suppressed")))
            heartbeat.beat("voice", healthy=voice_ok,
                           detail=(f"standby={st.get('state', 'unknown')}"
                                   f" owner={st.get('reason', 'runtime')}"))
        except Exception as e:  # noqa: BLE001
            heartbeat.beat("voice", healthy=False, detail=f"voice_probe:{type(e).__name__}")

        now = time.time()
        warm_interval = _interval_s("XIAOYAN_TTS_KEEPWARM_S", 20 * 60)
        if force_tts_warm or now - _LAST_TTS_WARM >= warm_interval:
            try:
                from app.voice import runtime as voice_runtime
                from app.voice.tts import melo_daemon_client

                if voice_runtime.settings().get("voice_reply", True) and melo_daemon_client.available():
                    res = melo_daemon_client.warm_up()
                    _LAST_TTS_WARM = now
                    out["tts_warm"] = res
                    with _STATE_LOCK:
                        _STATE["last_tts_warm_at"] = now
                        _STATE["last_tts_warm_result"] = res
                    logger.info("TTS keepwarm: %s", res)
            except Exception as e:  # noqa: BLE001
                out["tts_warm"] = {"ok": False, "reason": f"{type(e).__name__}: {e}"}
                with _STATE_LOCK:
                    _STATE["last_tts_warm_at"] = now
                    _STATE["last_tts_warm_result"] = out["tts_warm"]
        retry_interval = _interval_s("XIAOYAN_SKILL_UPLOAD_RETRY_S", 5 * 60)
        if now - _LAST_SKILL_QUEUE_RETRY >= retry_interval:
            try:
                from app.agent import skill_share

                status = skill_share.queued_upload_status()
                if int(status.get("queued") or 0) > 0:
                    res = skill_share.process_upload_queue(limit=5)
                    _LAST_SKILL_QUEUE_RETRY = now
                    out["skill_queue_retry"] = res
                    with _STATE_LOCK:
                        _STATE["last_skill_queue_retry_at"] = now
                        _STATE["last_skill_queue_retry_result"] = res
                    logger.info("skill upload queue retry: %s", res)
            except Exception as e:  # noqa: BLE001
                out["skill_queue_retry"] = {"ok": False, "reason": f"{type(e).__name__}: {e}"}
                with _STATE_LOCK:
                    _STATE["last_skill_queue_retry_at"] = now
                    _STATE["last_skill_queue_retry_result"] = out["skill_queue_retry"]
        with _STATE_LOCK:
            _STATE["last_success_at"] = time.time()
            _STATE["last_error"] = ""
    except Exception as e:  # noqa: BLE001
        logger.warning("runtime keepalive tick failed: %s", e)
        out = {"ok": False, "reason": f"{type(e).__name__}: {e}"}
        with _STATE_LOCK:
            _STATE["last_error"] = out["reason"]
    return out


def status() -> dict:
    """Return diagnostic state for long-standby troubleshooting."""
    now = time.time()
    with _STATE_LOCK:
        state = dict(_STATE)
    thread_alive = bool(_THREAD and _THREAD.is_alive())
    last_tick = state.get("last_tick_at")
    last_success = state.get("last_success_at")
    return {
        "running": thread_alive,
        "started_at": state.get("started_at"),
        "last_tick_at": last_tick,
        "last_tick_age_s": round(now - last_tick, 1) if last_tick else None,
        "last_success_at": last_success,
        "last_success_age_s": round(now - last_success, 1) if last_success else None,
        "last_error": state.get("last_error", ""),
        "tick_count": int(state.get("tick_count") or 0),
        "last_tts_warm_at": state.get("last_tts_warm_at"),
        "last_tts_warm_result": state.get("last_tts_warm_result"),
        "last_skill_queue_retry_at": state.get("last_skill_queue_retry_at"),
        "last_skill_queue_retry_result": state.get("last_skill_queue_retry_result"),
        "resume_count": int(state.get("resume_count") or 0),
        "last_resume_at": state.get("last_resume_at"),
        "last_resume_gap_s": state.get("last_resume_gap_s"),
    }


def start_background() -> dict:
    global _THREAD
    if _THREAD and _THREAD.is_alive():
        return {"started": False, "already_running": True}
    _STOP.clear()
    with _STATE_LOCK:
        if not _STATE.get("started_at"):
            _STATE["started_at"] = time.time()

    def _loop() -> None:
        while not _STOP.is_set():
            tick()
            _STOP.wait(_interval_s("XIAOYAN_RUNTIME_KEEPALIVE_S", 30))

    _THREAD = threading.Thread(target=_loop, name="runtime-keepalive", daemon=True)
    _THREAD.start()
    return {"started": True}


def stop_background() -> None:
    _STOP.set()
