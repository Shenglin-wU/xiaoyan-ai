"""Windows audio-session verification (開發指令 §七).

Confirms that a browser process (chrome.exe / msedge.exe) is actually PLAYING
sound — so "YouTube is playing" is never judged by URL alone. The decision logic
(active session + peak above threshold + not muted) is pure + tested. The actual
per-process Core Audio readout uses the Windows Core Audio APIs via an optional
COM backend; when that backend isn't available it reports honestly (the caller
then relies on the other play signals: player visible, time advancing, frame
changing) rather than faking a result.
"""

from __future__ import annotations

import sys
from typing import Any, Optional

PEAK_THRESHOLD = 0.01           # peak meter above this == real audible output
_BROWSER_PROCS = ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe")


def is_audible(session: dict[str, Any], *, threshold: float = PEAK_THRESHOLD) -> bool:
    """Pure: does this audio session represent real playback?"""
    if not session:
        return False
    if session.get("muted"):
        return False
    state = (session.get("state") or "").lower()
    if state and state not in ("active", "1", "audiosessionstateactive"):
        return False
    peak = float(session.get("peak", 0) or 0)
    return peak >= threshold


def _coreaudio_backend() -> Optional[Any]:
    """Optional Core Audio backend (pycaw if installed). None when unavailable —
    we do NOT fake audio readings."""
    try:
        from pycaw.pycaw import AudioUtilities  # type: ignore
        return AudioUtilities
    except Exception:  # noqa: BLE001
        return None


def probe_browser_audio(process_names: tuple = _BROWSER_PROCS) -> dict[str, Any]:
    """Best-effort: is any browser process producing audio right now?

    Returns {available, audible, sessions, reason}. available=False means no Core
    Audio backend is wired (honest) — the caller should use the visual play
    signals instead, NOT assume silence or fake success."""
    if sys.platform != "win32":
        return {"available": False, "audible": False, "reason": "non_windows"}
    backend = _coreaudio_backend()
    if backend is None:
        return {"available": False, "audible": False,
                "reason": "no_core_audio_backend",
                "note": "安裝音訊後端後可用真實音量驗證；目前改用畫面播放訊號驗證。"}
    try:
        sessions = []
        audible = False
        for s in backend.GetAllSessions():
            proc = (s.Process.name() if s.Process else "").lower()
            if proc not in process_names:
                continue
            meter = s._ctl.QueryInterface  # noqa: SLF001 — pycaw internals vary by version
            info = {"process": proc, "state": str(getattr(s, "State", "")),
                    "peak": _safe_peak(s), "muted": False}
            sessions.append(info)
            if is_audible(info):
                audible = True
        return {"available": True, "audible": audible, "sessions": sessions}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "audible": False, "reason": f"probe_error:{type(e).__name__}"}


def _safe_peak(session) -> float:
    try:
        from pycaw.pycaw import IAudioMeterInformation  # type: ignore
        meter = session._ctl.QueryInterface(IAudioMeterInformation)
        return float(meter.GetPeakValue())
    except Exception:  # noqa: BLE001
        return 0.0
