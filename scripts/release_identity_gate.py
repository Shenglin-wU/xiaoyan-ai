"""Require one clean, reproducible identity before building an installer."""

from __future__ import annotations

import subprocess
from pathlib import Path


def verify(root: Path) -> dict:
    from app import RELEASE_VERSION
    from app.runtime import quality_session

    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True,
        text=True, check=True, timeout=5,
    ).stdout.strip().lower()
    dirty = subprocess.run(
        ["git", "status", "--porcelain"], cwd=root, capture_output=True,
        text=True, check=True, timeout=5,
    ).stdout.strip()
    session = quality_session.current(create=False) or {}
    reasons = []
    if dirty:
        reasons.append("dirty_worktree")
    if str(session.get("git_commit") or "").lower() != head:
        reasons.append("quality_session_commit_mismatch")
    if str(session.get("release_version") or "") != RELEASE_VERSION:
        reasons.append("quality_session_version_mismatch")
    if not session.get("quality_session_id"):
        reasons.append("quality_session_missing")
    return {
        "ok": not reasons,
        "release_version": RELEASE_VERSION,
        "git_commit": head,
        "quality_session_id": str(session.get("quality_session_id") or ""),
        "reasons": reasons,
    }
