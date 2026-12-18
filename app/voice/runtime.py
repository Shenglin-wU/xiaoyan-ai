"""Voice runtime state and auto-submit policy."""

from __future__ import annotations

import threading
from typing import Any

from app.voice import session as _session
from app.voice.session import VoiceSession

MIN_AUTOSUBMIT_CONFIDENCE = 0.55

_LOCK = threading.Lock()
_SESSION = VoiceSession()
_SETTINGS: dict[str, Any] = {
    "standby": False,
    "continuous": True,
    "voice_reply": True,
    "night_mute": False,
    "save_recording": False,
    "allow_background_wakeword": False,
    "voice_auto_submit": True,
    "wakeword": "",           # "" = the assistant's name (Settings / 幫小言改名)
}


def _wake_name() -> str:
    """The name the owner gave the assistant. A fixed 「小言」 here outlived a rename
    to FRIDAY: cloud STT kept being told the user would say 小言 and turned faint
    noise into 「小言」 while nobody was at the computer."""
    explicit = str(_SETTINGS.get("wakeword") or "").strip()
    if explicit:
        return explicit
    try:
        from app.voice import wake_names

        return wake_names.configured_name()
    except Exception:  # noqa: BLE001
        return "小言"


def get() -> VoiceSession:
    return _SESSION


def configure(**kw: Any) -> dict[str, Any]:
    with _LOCK:
        for k, v in kw.items():
            if k in _SETTINGS:
                _SETTINGS[k] = v
        _SESSION.continuous_enabled = bool(_SETTINGS["continuous"])
        _SESSION.wakeword = _wake_name()
    return settings()


def settings() -> dict[str, Any]:
    with _LOCK:
        out = dict(_SETTINGS)
    out["wakeword"] = _wake_name()
    return out


def should_auto_submit(transcript: str, confidence: float, *,
                       high_risk_incomplete: bool = False) -> dict[str, Any]:
    from app.voice import transcript_filter

    t = (transcript or "").strip()
    if not t:
        return {"auto_submit": False, "reason": "empty_transcript"}
    if not _SETTINGS["voice_auto_submit"]:
        return {"auto_submit": False, "reason": "auto_submit_disabled"}
    if high_risk_incomplete or transcript_filter.high_risk_incomplete(t):
        return {"auto_submit": False, "reason": "high_risk_incomplete"}
    gate = transcript_filter.assess(t, confidence=confidence,
                                    wake_name=_wake_name())
    if not gate.get("ok"):
        return {"auto_submit": False, "reason": gate.get("reason", "transcript_rejected")}
    return {"auto_submit": True, "reason": "ok"}


def calibration_report(*, noise_rms: list[float] | None = None,
                       speech_rms: list[float] | None = None) -> dict[str, Any]:
    """Evaluate mic gain/noise separation from client/native calibration samples."""
    noise = [max(0.0, float(v)) for v in (noise_rms or []) if v is not None]
    speech = [max(0.0, float(v)) for v in (speech_rms or []) if v is not None]

    def _median(vals: list[float]) -> float:
        if not vals:
            return 0.0
        vals = sorted(vals)
        mid = len(vals) // 2
        if len(vals) % 2:
            return vals[mid]
        return (vals[mid - 1] + vals[mid]) / 2

    noise_floor = _median(noise)
    speech_level = _median(speech)
    ratio = (speech_level / noise_floor) if noise_floor > 0 else (99.0 if speech_level > 0 else 0.0)
    threshold = max(0.015, min(0.12, noise_floor * 3.2))
    if not noise or not speech:
        status, advice = "needs_samples", "請先錄一段安靜環境音，再用正常音量說一句測試。"
    elif speech_level < 0.018:
        status, advice = "mic_too_quiet", "麥克風輸入太小，請靠近麥克風或提高系統麥克風音量。"
    elif ratio < 2.4:
        status, advice = "noisy_environment", "語音和背景音太接近，請降低背景音或靠近麥克風。"
    else:
        status, advice = "good", "麥克風音量可用，適合語音待命。"
    return {
        "ok": status == "good",
        "status": status,
        "noise_floor": round(noise_floor, 5),
        "speech_level": round(speech_level, 5),
        "speech_to_noise_ratio": round(ratio, 2),
        "recommended_threshold": round(threshold, 5),
        "advice": advice,
    }


def mark_activity(kind: str, active: bool, *, source: str = "", ttl_s: float | None = None) -> None:
    with _LOCK:
        if ttl_s is None:
            _SESSION.mark_activity(kind, active, source=source)
        else:
            _SESSION.mark_activity(kind, active, source=source, ttl_s=ttl_s)


def wait_until_owner_is_quiet(timeout_s: float = 20.0, poll_s: float = 0.25) -> bool:
    """Before 小言 speaks on its own (a routine reporting), let the owner finish what
    they are saying. True when the owner is quiet, False when the wait ran out."""
    import time

    deadline = time.time() + max(0.0, timeout_s)
    # The orb speaking a reply counts too: two processes talked over each other.
    while _SESSION.active("recording") or _SESSION.active("speaking"):
        if time.time() >= deadline:
            return False
        time.sleep(poll_s)
    return True


def owner_put_xiaoyan_to_rest() -> bool:
    """The orb is resting (待機): its state is kept in DATA_ROOT/voice/resting.json
    (voice_native._set_resting), which this process can read."""
    import os

    from app import paths

    try:
        return os.path.exists(os.path.join(str(paths.DATA_ROOT), "voice", "resting.json"))
    except OSError:
        return False


def server_may_speak() -> bool:
    """Whether 小言's own reports may be spoken now: the owner's voice switch, and never
    while resting - owner, 2026-11-20: 「待機就是無論如何都不能回復 除非主人叫他」. The
    notice still reaches the panel; only the voice waits for the name."""
    return bool(settings().get("voice_reply", True)) and not owner_put_xiaoyan_to_rest()


def status() -> dict[str, Any]:
    snap = _SESSION.snapshot()
    try:
        from app.interfaces.input import voice_input

        stt = voice_input.stt_status()
    except Exception:  # noqa: BLE001
        stt = {"server_stt_enabled": False}
    label = {
        _session.IDLE: "麥克風已關閉",
        _session.ALWAYS_READY: "待命中",
        _session.ALWAYS_LISTENING: "正在聆聽",
        _session.ACTIVE_RECORDING: "正在聆聽",
        _session.SPEAKING: "正在回覆",
    }.get(snap["state"], "待命中")
    return {
        **snap,
        "label": label,
        "settings": settings(),
        "server_stt_enabled": bool(stt.get("server_stt_enabled")),
        "client_layer": "web_speech_api",
        "input_policy": {
            "primary": "desktop_native_voice",
            "fallback": "web_speech_api",
            "server_stt": "available_when_installed_not_default",
        },
        "honest_note": "待機不等於錄音；只有使用者授權的語音路徑才會送出逐字稿。",
    }
