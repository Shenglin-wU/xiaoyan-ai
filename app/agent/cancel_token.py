"""Cancellation token (開發指令 §3) — a small object that carries a task's cancel
signal DOWN through every layer (loop → executor → tool dispatch → browser /
desktop / file / web / TTS) so a long operation can stop promptly instead of
running to completion.

It is a thin, dependency-light view over `cancellation`: the registry holds the
authoritative state (so an HTTP cancel on another thread is visible here), and
the token is what gets passed around and polled. `throw_if_cancelled()` raises
`CancelledError` which callers convert into a clean, honest stop — they must NOT
swallow it and keep going.
"""

from __future__ import annotations

from app.agent import cancellation


class CancelledError(Exception):
    """Raised by CancelToken.throw_if_cancelled() when a task was cancelled."""

    def __init__(self, task_id: str = "") -> None:
        super().__init__(f"task cancelled: {task_id}")
        self.task_id = task_id


class CancelToken:
    """A pollable cancel signal bound to a task id. `NULL` never cancels."""

    __slots__ = ("task_id", "generation")

    def __init__(self, task_id: str = "") -> None:
        self.task_id = task_id or ""
        self.generation = cancellation.generation(self.task_id) if self.task_id else 0

    def is_cancelled(self) -> bool:
        return cancellation.is_cancelled(self.task_id, generation=self.generation)

    def publish_revoked(self) -> bool:
        return cancellation.publish_revoked(self.task_id)

    def throw_if_cancelled(self) -> None:
        if self.is_cancelled():
            raise CancelledError(self.task_id)

    def __bool__(self) -> bool:  # truthy only when bound to a real task
        return bool(self.task_id)


# Shared no-op token for call sites that have no task context.
NULL = CancelToken("")
