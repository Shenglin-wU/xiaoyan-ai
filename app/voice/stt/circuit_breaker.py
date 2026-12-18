"""Small thread-safe circuit breaker shared by remote STT providers."""

from __future__ import annotations

import threading
import time


class CircuitBreaker:
    def __init__(self, *, threshold: int = 2, cooldown_s: float = 20.0):
        self.threshold = max(1, int(threshold))
        self.cooldown_s = max(0.1, float(cooldown_s))
        self._failures = 0
        self._open_until = 0.0
        self._reason = ""
        self._lock = threading.Lock()

    def allow(self, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else float(now)
        with self._lock:
            if self._open_until and current >= self._open_until:
                self._open_until = 0.0
                self._failures = 0
            return self._open_until <= 0.0

    def success(self) -> None:
        with self._lock:
            self._failures = 0
            self._open_until = 0.0
            self._reason = ""

    def failure(self, reason: str, *, cooldown_s: float | None = None) -> None:
        with self._lock:
            self._failures += 1
            self._reason = str(reason or "remote_failure")
            if self._failures >= self.threshold:
                self._open_until = time.monotonic() + (
                    self.cooldown_s if cooldown_s is None else max(0.1, float(cooldown_s))
                )

    def status(self) -> dict:
        with self._lock:
            remaining = max(0.0, self._open_until - time.monotonic())
            return {
                "state": "open" if remaining > 0 else "closed",
                "failure_count": self._failures,
                "cooldown_remaining_s": round(remaining, 2),
                "reason": self._reason,
            }

    def reset(self) -> None:
        self.success()
