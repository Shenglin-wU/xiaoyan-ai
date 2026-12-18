"""Artifact cleanup (開發指令 Phase 2, §七.8) — expire + remove old artifacts.

Called on a schedule by the supervisor / a lifespan hook; also exposed so the
tray's 修復 and tests can trigger it. Never deletes user output saved into a
workspace — only the transient store.
"""

from __future__ import annotations

from typing import Any

from app.artifacts import store


def run(now: float | None = None) -> dict[str, Any]:
    return store.cleanup_expired(now)
