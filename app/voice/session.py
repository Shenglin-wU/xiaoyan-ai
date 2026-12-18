"""Voice session state machine.

The session separates service readiness from recording:

  always_ready      - service is online, not recording
  always_listening  - user enabled low-power listening
  active_recording  - a phrase is being captured/transcribed
  speaking          - Xiaoyan is replying by voice

After a wake word or completed turn, a bounded conversation window lets the user
continue speaking without repeating the assistant name every sentence.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

IDLE = "idle"
ALWAYS_READY = "always_ready"
ALWAYS_LISTENING = "always_listening"
ACTIVE_RECORDING = "active_recording"
SPEAKING = "speaking"

DEFAULT_WINDOW_S = 180.0
# A client that said 「recording」 or 「speaking」 and then crashed must not leave the
# state stuck: a mark lasts this long unless it is renewed or ended.
ACTIVITY_TTL_S = 30.0
ACTIVITIES = ("recording", "speaking")


@dataclass
class VoiceSession:
    mic_authorized: bool = False
    standby_enabled: bool = False
    continuous_enabled: bool = True
    wakeword: str = "小言"
    state: str = IDLE
    window_active: bool = False
    window_expires_at: Optional[float] = None
    window_seconds: float = DEFAULT_WINDOW_S
    task_id: str = ""
    conversation_id: str = ""
    # What is happening right now, reported by whoever is doing it (the orb's
    # microphone and speaker, the web page, the server's own speech):
    # {kind: {"source", "until", "since"}} plus when each last ended.
    activity: dict = field(default_factory=dict)
    last_ended: dict = field(default_factory=dict)

    def mark_activity(self, kind: str, active: bool, *, source: str = "",
                      ttl_s: float = ACTIVITY_TTL_S, now: Optional[float] = None) -> None:
        """Recording / speaking started (or is still going) or ended. Only a mic the
        owner authorised can record, so a recording mark without one is ignored."""
        if kind not in ACTIVITIES:
            return
        at = now if now is not None else time.time()
        if active:
            if kind == "recording" and not self.mic_authorized and source == "web":
                return
            current = self.activity.get(kind) or {}
            self.activity[kind] = {"source": source, "since": current.get("since", at),
                                   "until": at + max(1.0, float(ttl_s))}
        elif kind in self.activity:
            self.activity.pop(kind, None)
            self.last_ended[kind] = at

    def active(self, kind: str, now: Optional[float] = None) -> bool:
        item = self.activity.get(kind)
        return bool(item) and (now if now is not None else time.time()) < item["until"]

    def current_state(self, now: Optional[float] = None) -> str:
        """The state as it is now: speaking, then recording, over the standing state.
        ACTIVE_RECORDING and SPEAKING were defined and shown as labels, but nothing
        ever set them."""
        if self.active("speaking", now):
            return SPEAKING
        if self.active("recording", now):
            return ACTIVE_RECORDING
        return self.state

    def authorize_mic(self, ok: bool = True) -> None:
        self.mic_authorized = bool(ok)
        if not ok:
            self.state = IDLE
            self.standby_enabled = False
            self.window_active = False

    def enable_standby(self) -> dict[str, Any]:
        if not self.mic_authorized:
            return {"ok": False, "reason": "mic_not_authorized", "state": self.state}
        self.standby_enabled = True
        self.state = ALWAYS_LISTENING
        return {"ok": True, "state": self.state}

    def disable_standby(self) -> dict[str, Any]:
        self.standby_enabled = False
        self.window_active = False
        self.state = ALWAYS_READY
        return {"ok": True, "state": self.state}

    def in_conversation_window(self, now: Optional[float] = None) -> bool:
        if not self.window_active or self.window_expires_at is None:
            return False
        return (now if now is not None else time.time()) < self.window_expires_at

    def open_window(self, conversation_id: str, task_id: str = "",
                    now: Optional[float] = None) -> None:
        self.conversation_id = conversation_id
        self.task_id = task_id
        self.window_active = True
        self.window_expires_at = (now if now is not None else time.time()) + self.window_seconds

    def needs_wakeword(self, now: Optional[float] = None) -> bool:
        if not self.continuous_enabled:
            return True
        return not self.in_conversation_window(now)

    def snapshot(self, now: Optional[float] = None) -> dict[str, Any]:
        return {
            "state": self.current_state(now),
            "standing_state": self.state,
            "activity": {k: {"source": v.get("source", ""), "since": v.get("since")}
                         for k, v in self.activity.items() if self.active(k, now)},
            "mic_authorized": self.mic_authorized,
            "standby_enabled": self.standby_enabled,
            "continuous_enabled": self.continuous_enabled,
            "wakeword": self.wakeword,
            "conversation_window_active": self.in_conversation_window(now),
            "needs_wakeword": self.needs_wakeword(now),
            "task_id": self.task_id,
            "conversation_id": self.conversation_id,
        }
