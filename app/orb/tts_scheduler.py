"""Generation-safe TTS state machine keyed by stable reply_id."""

from __future__ import annotations

import threading
from collections import deque

_FINAL = {"completed"}
_ACTIVE = {"pending", "started"}


class ReplyTTSScheduler:
    def __init__(self, speak_fn, stop_fn, *, history_size: int = 512):
        self._speak_fn = speak_fn
        self._stop_fn = stop_fn
        self._lock = threading.Lock()
        self._states: dict[str, dict] = {}
        self._order = deque(maxlen=max(32, int(history_size)))
        self._generation = 0

    def _reserve(self, reply_id: str, *, chained: bool = False) -> int | None:
        with self._lock:
            current = self._states.get(reply_id) if reply_id else None
            if current and current.get("state") in (_ACTIVE | _FINAL):
                return None
            if current and current.get("state") == "failed" and not current.get("retryable"):
                return None
            # A chained piece (the rest of a reply whose first sentence is playing)
            # belongs to the same generation: superseding it would make the first
            # sentence's start callback stop the speech it is part of.
            if not (chained and self._generation):
                self._generation += 1
            generation = self._generation
            if reply_id:
                if reply_id not in self._states and len(self._order) == self._order.maxlen:
                    oldest = self._order.popleft()
                    self._states.pop(oldest, None)
                if reply_id not in self._states:
                    self._order.append(reply_id)
                self._states[reply_id] = {
                    "state": "pending", "generation": generation, "retryable": False,
                }
            return generation

    def _transition(self, reply_id: str, generation: int, state: str) -> bool:
        if not reply_id:
            return generation == self._generation
        with self._lock:
            item = self._states.get(reply_id)
            if (not item or item.get("generation") != generation
                    or generation != self._generation):
                return False
            item["state"] = state
            return True

    def speak_once(self, reply_id: str, text: str, *, on_started=None,
                   after_current: bool = False) -> bool | None:
        logical_id = str(reply_id or "")
        generation = self._reserve(logical_id, chained=after_current)
        if generation is None:
            return None

        def started() -> None:
            if not self._transition(logical_id, generation, "started"):
                self._stop_fn()
                return
            if on_started is not None:
                on_started()

        def completed() -> None:
            self._transition(logical_id, generation, "completed")

        def failed() -> None:
            if not logical_id:
                return
            with self._lock:
                item = self._states.get(logical_id)
                if (not item or item.get("generation") != generation
                        or generation != self._generation):
                    return
                item["retryable"] = item.get("state") == "pending"
                item["state"] = "failed"

        try:
            if after_current:
                queued = bool(self._speak_fn(
                    text, on_started=started, on_completed=completed, on_failed=failed,
                    after_current=True))
            else:
                queued = bool(self._speak_fn(
                    text, on_started=started, on_completed=completed, on_failed=failed
                ))
        except TypeError:
            queued = bool(self._speak_fn(text, on_started=started))
        except Exception:  # noqa: BLE001
            failed()
            return False
        if not queued:
            failed()
        return queued

    def cancel_for_new_input(self) -> None:
        with self._lock:
            self._generation += 1
            for item in self._states.values():
                if item.get("state") in _ACTIVE:
                    item["state"] = "failed"
        self._stop_fn()

    def state(self, reply_id: str) -> str:
        with self._lock:
            return str((self._states.get(str(reply_id or "")) or {}).get("state") or "unknown")
