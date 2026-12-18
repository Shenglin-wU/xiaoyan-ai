"""Service lifecycle state (開發指令 Phase 1, §三).

ONE authoritative service state that the desktop UI, the tray and the mobile
client all read, so they never disagree. This is the *service* state (is 小言
online / paused / busy / locked), distinct from a single task's status (which the
cancellation registry owns). It does NOT replace the Interrupt Channel — an
interrupt is always accepted even when `busy` or `paused`.

States: starting → ready → listening/busy/waiting_confirmation/paused/locked/
offline/error/stopping.

`paused` means "stop accepting NEW tasks" (暫停接收新任務) — interrupts and the
currently-running task are unaffected. Thread-safe; process-local.
"""

from __future__ import annotations

import threading
from typing import Any

STARTING = "starting"
READY = "ready"
LISTENING = "listening"
BUSY = "busy"
WAITING_CONFIRMATION = "waiting_confirmation"
PAUSED = "paused"
LOCKED = "locked"
OFFLINE = "offline"
ERROR = "error"
STOPPING = "stopping"

# States in which a NEW task may be started (interrupts bypass this entirely).
_ACCEPTS_NEW = {READY, LISTENING, BUSY}

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {
    "state": STARTING,
    "accepting_new_tasks": True,
    "paused": False,
    "current_task": None,
    "last_error": None,
    "detail": "",
}


def set_state(state: str, *, detail: str = "") -> None:
    with _LOCK:
        _STATE["state"] = state
        if detail:
            _STATE["detail"] = detail
        if state == ERROR and detail:
            _STATE["last_error"] = detail


def get_state() -> str:
    with _LOCK:
        return _STATE["state"]


def pause() -> dict[str, Any]:
    """暫停接收新任務 — running task + interrupts unaffected."""
    with _LOCK:
        _STATE["paused"] = True
        _STATE["accepting_new_tasks"] = False
        if _STATE["state"] in (READY, LISTENING):
            _STATE["state"] = PAUSED
        return dict(_STATE)


def resume() -> dict[str, Any]:
    with _LOCK:
        _STATE["paused"] = False
        _STATE["accepting_new_tasks"] = True
        if _STATE["state"] == PAUSED:
            _STATE["state"] = READY
        return dict(_STATE)


def is_paused() -> bool:
    with _LOCK:
        return bool(_STATE["paused"])


def accepts_new_task() -> bool:
    """Whether a NEW task may start now. An interrupt is NEVER gated by this."""
    with _LOCK:
        if _STATE["paused"]:
            return False
        return _STATE["state"] in _ACCEPTS_NEW or _STATE["state"] == STARTING


def set_current_task(task_id: str | None) -> None:
    with _LOCK:
        _STATE["current_task"] = task_id
        if task_id and _STATE["state"] in (READY, LISTENING):
            _STATE["state"] = BUSY
        elif not task_id and _STATE["state"] == BUSY and not _STATE["paused"]:
            _STATE["state"] = READY


def current_task() -> str | None:
    with _LOCK:
        return _STATE["current_task"]


def snapshot() -> dict[str, Any]:
    with _LOCK:
        return dict(_STATE)
