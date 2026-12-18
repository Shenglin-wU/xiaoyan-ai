"""Background standby voice — runtime manager (Stage 3).

One process-wide StandbyVoiceService that starts WITH the server when the user has enabled
it, so a logged-in boot brings 小言 up listening — no browser, no manual script. Enabling is
OFF by default (an always-on microphone is opt-in); once on, it auto-starts on every server
start, and the server itself already auto-starts at logon (Task Scheduler). The wake word is
the user's assistant name; enabling first PROBES that the name can be tokenised (a pure-digit
name like 「01」 can't), so the UI fails honestly instead of silently never waking.
"""

from __future__ import annotations

import re

import os
import threading

from app.db import database
from app.logging_setup import get_logger
from app.voice.standby_service import StandbyVoiceService
from app.voice import wake_names
from app.voice.wakeword import kws_bridge

logger = get_logger("app.voice.standby_runtime")

_SETTING = "voice_standby_enabled"
_lock = threading.Lock()
_service: StandbyVoiceService | None = None


def automatic_start_allowed() -> bool:
    """Legacy headless microphone ownership is opt-in.

    The desktop orb's NativeVoice is the normal product microphone owner.
    Starting this older server-side listener as well makes two processes compete
    for the same device. Keep headless mode available for deliberate deployments
    without allowing an old persisted setting to reactivate it on every boot.
    """
    return os.environ.get("XIAOYAN_HEADLESS_STANDBY_VOICE", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


def is_enabled() -> bool:
    return bool(database.get_setting(_SETTING, False))


def wake_word() -> str:
    """The assistant's name as the wake word; default 「小言」 when none is validly set
    (mirrors the rest of the app — never silently invents a different name)."""
    sentinel = "\x00__no_name__"
    stored = database.get_setting("assistant_nickname", sentinel)
    if stored == sentinel or not isinstance(stored, str) or not stored.strip():
        return "小言"
    return stored.strip()


def status() -> dict:
    """Report WHY wake-on-name is unavailable, not just that it is.

    「engine_available: False」 alone cannot be acted on. There are two distinct
    reasons and they need different fixes: the engine is not installed (run the
    voice-engine setup), or the chosen name cannot be turned into a keyword at
    all — 「01」 has nothing to pronounce. A Latin name is fine: the installer
    fetches the model that matches the name.
    """
    svc = _service
    name = wake_word()
    engine_ok = kws_bridge.live_available()
    blocked = ""
    if not engine_ok:
        blocked = "engine_not_installed"
    elif not (svc and svc.running):
        # Never probe here: probing spawns the spotter subprocess, and status is
        # polled. Standby also must not touch the engine while the user has it off.
        # So report what the last real start attempt found, and otherwise fall back
        # to a cheap check on the name itself.
        remembered = _last_blocker if _last_blocker_for == name else ""
        blocked = remembered or ("wake_word_not_pronounceable"
                                 if not wake_names.can_be_wake_word(name) else "")
    return {
        "enabled": is_enabled(),
        "running": bool(svc and svc.running),
        "state": svc.state if svc else "stopped",
        "wake_word": name,
        "engine_available": engine_ok,
        "blocked_by": blocked,
        "hint": _hint_for(blocked, name),
    }


# Set by the last real start attempt; status reports it instead of probing again.
# Bound to the name it was observed for: a blocker is a fact about one word, not
# about standby. Without the binding, failing with 「Friday」 and then renaming to
# 「小言」 kept reporting 「小言 cannot be a wake word」 — a false statement about a
# name that works fine — until a later start attempt happened to clear it.
_last_blocker = ""
_last_blocker_for = ""


def _hint_for(blocked: str, name: str) -> str:
    """One plain sentence the UI can show as-is."""
    if not blocked:
        return ""
    if blocked == "engine_not_installed":
        return "喚醒詞引擎還沒安裝，裝好之後才能喊名字叫我。"
    if blocked == "wake_word_not_pronounceable":
        # Not 「use a Chinese name」 any more: an English model exists, so the real
        # rule is that the name has to be pronounceable at all.
        return (f"「{name}」這個名字沒辦法當喚醒詞——名字要唸得出來，"
                "中文或英文都可以，例如「小言」或「Nova」。換個唸得出來的名字就能喊我了。")
    return "喚醒詞目前無法啟動。"


def _start_locked() -> dict:
    global _service
    if _service and _service.running:
        return {**status(), "started": True}
    name = wake_word()
    global _last_blocker, _last_blocker_for
    probe = kws_bridge.probe_wake_word(name)
    if not probe.get("ok"):
        # Honest: the name can't be tokenised (e.g. 「01」) or the engine isn't ready.
        error = str(probe.get("error") or "")
        _last_blocker = ("wake_word_not_pronounceable"
                         if error.startswith("spotter_init_failed") else error)
        _last_blocker_for = name
        logger.warning("standby voice not started: %s", error)
        return {**status(), "started": False, "error": probe.get("error")}
    _last_blocker = ""
    _last_blocker_for = ""
    _service = StandbyVoiceService(name)
    ok = _service.start()
    return {**status(), "started": ok}


def start_if_enabled() -> dict:
    """Called at server startup: start the service iff the user enabled it and the engine
    is installed. Never raises — a voice-engine problem must not block the server."""
    with _lock:
        try:
            if _service and _service.running:
                return status()
            if is_enabled() and not automatic_start_allowed():
                return {
                    **status(),
                    "suppressed": True,
                    "reason": "desktop_orb_owns_microphone",
                }
            if not is_enabled() or not kws_bridge.live_available():
                return status()
            return _start_locked()
        except Exception as e:  # noqa: BLE001
            logger.error("start_if_enabled failed: %s", e)
            return status()


def enable() -> dict:
    """Turn background standby ON and start it now — but PERSIST 'enabled' ONLY if it
    actually started. A wake word that can't tokenise (e.g. 「01」) or a missing engine leaves
    standby OFF, so it won't retry every boot, and a later rename to a usable name will NOT
    silently auto-start the mic without a fresh, successful enable."""
    with _lock:
        res = _start_locked()
        started = bool(res.get("started"))
        database.set_setting(_SETTING, started)
        out = {**status(), "started": started}
        if res.get("error"):
            out["error"] = res["error"]
        return out


def disable() -> dict:
    """Turn background standby OFF (persists) and stop listening now."""
    global _service
    with _lock:
        database.set_setting(_SETTING, False)
        if _service:
            _service.stop()
            _service = None
        return status()


def stop() -> None:
    """Server shutdown: stop the service without changing the enabled setting."""
    global _service
    with _lock:
        if _service:
            _service.stop()
            _service = None
