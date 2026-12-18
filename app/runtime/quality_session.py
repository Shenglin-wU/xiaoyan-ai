"""Bind release evidence to one version, commit, and test session.

The session file contains no user or device data.  It prevents historical,
unversioned telemetry from being counted as evidence for the current build.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any

from app import RELEASE_VERSION, paths


logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
# Serialises "no valid window -> open one". Two first samples at the same moment
# both found no window and each opened its own; the file kept only the second, so
# the first sample was stamped with a session id that no longer existed.
_CREATE_LOCK = threading.Lock()
_FILENAME = "quality_session.json"
_RESET_LOG = "quality_session_resets.json"
_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_cached_commit = ""


def _path() -> Path:
    return paths.LOGS_PATH / _FILENAME


def release_version() -> str:
    return str(RELEASE_VERSION or "dev").strip() or "dev"


def git_commit() -> str:
    """The commit this build actually is.

    Git first, so a developer tree always reports its real HEAD. A packaged
    install has no repository, and without a fallback it reported `unknown`,
    which blocked the evidence window entirely — every field sample a real person
    produced was orphaned. `build_identity` is that fallback.
    """
    global _cached_commit
    override = str(os.getenv("XIAOYAN_GIT_COMMIT", "")).strip().lower()
    if _SHA.fullmatch(override):
        return override
    if _cached_commit:
        return _cached_commit
    try:
        value = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=paths.PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        ).stdout.strip().lower()
    except (OSError, subprocess.SubprocessError):
        value = ""
    if not _SHA.fullmatch(value):
        from app.runtime import build_identity

        value = build_identity.commit()
    _cached_commit = value if _SHA.fullmatch(value) else "unknown"
    return _cached_commit


def owner_root() -> str:
    """Which installation this process belongs to.

    The window belongs to the build that owns the DATA ROOT. Comparing bare commits
    let a foreign process end it: a script run from the dev tree against an installed
    copy's data root reports the tree's HEAD, which does not match the packaged
    commit, so the window was superseded and the gate reported BLOCKED. The samples
    themselves were never lost — the record survives and the install still reads it —
    but the reset log filled with entries nobody caused and the report misled.

    Provenance alone was not enough to tell them apart: a dev tree carries a stale
    build_info.json from an earlier build, so both sides looked 「packaged」. The
    install root does not have that problem.
    """
    try:
        return str(paths.PROJECT_ROOT).rstrip(chr(92) + "/").lower()
    except Exception:  # noqa: BLE001
        return ""


def start(*, checkpoint_commit: str | None = None) -> dict[str, Any]:
    commit = str(checkpoint_commit or git_commit()).strip().lower()
    if not _SHA.fullmatch(commit):
        raise ValueError("checkpoint_commit must be a Git commit SHA")
    payload = {
        "schema_version": 1,
        "quality_session_id": uuid.uuid4().hex,
        "release_version": release_version(),
        "git_commit": commit,
        "owner_root": owner_root(),
        "started_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        path.write_text(json.dumps(payload, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    return payload


def current(*, create: bool = False) -> dict[str, Any] | None:
    payload = _valid_current()
    if payload is not None or not create:
        return payload
    with _CREATE_LOCK:
        # Another thread may have opened the window while this one waited.
        payload = _valid_current()
        if payload is not None:
            return payload
        commit = git_commit()
        if _SHA.fullmatch(commit):
            return start(checkpoint_commit=commit)
    return None


def _valid_current() -> dict[str, Any] | None:
    """The window on disk if it belongs to this build, else None (a superseded
    window is recorded in the reset log)."""
    path = _path()
    with _LOCK:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            payload = None
    if isinstance(payload, dict):
        session_id = str(payload.get("quality_session_id") or "").strip()
        commit = str(payload.get("git_commit") or "").strip().lower()
        version = str(payload.get("release_version") or "").strip()
        running = git_commit()
        # A window may only be ended by a process from the SAME kind of build. A dev
        # tree pointed at an installed copy's data root is a different build looking
        # in, and letting it supersede the window threw away field evidence that a
        # person had spent real time producing.
        owner = str(payload.get("owner_root") or "").strip()
        foreign = bool(owner) and owner != owner_root()
        same_build = version == release_version() and (
            commit == running or foreign or not _SHA.fullmatch(running))
        if session_id and _SHA.fullmatch(commit) and same_build:
            return payload
        if session_id and version:
            # The window belongs to one build, so a version bump OR a new commit
            # ends it. Both used to pass silently — a commit drift kept stamping
            # samples with the OLD commit, labelling evidence as belonging to code
            # that was no longer running. Superseding is recorded either way, so a
            # run of 「keep changing, keep testing」 can see why the count restarted.
            _record_reset(payload, release_version())
    return None


def _record_reset(previous: dict[str, Any], new_version: str) -> None:
    """Append the superseded window so the reset is auditable, never silent."""
    entry = {
        "release_version": str(previous.get("release_version") or ""),
        "git_commit": str(previous.get("git_commit") or ""),
        "quality_session_id": str(previous.get("quality_session_id") or ""),
        "started_at": str(previous.get("started_at") or ""),
        "superseded_by": new_version,
        "superseded_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    path = paths.LOGS_PATH / _RESET_LOG
    with _LOCK:
        try:
            history = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            history = []
        if not isinstance(history, list):
            history = []
        if any(row.get("quality_session_id") == entry["quality_session_id"]
               for row in history if isinstance(row, dict)):
            return
        history.append(entry)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(history[-50:], ensure_ascii=True, indent=2) + "\n",
                        encoding="utf-8")
    was, now = entry["release_version"], new_version
    what = (f"version {was} -> {now}" if was != now
            else f"commit {entry['git_commit'][:12]} -> {git_commit()[:12]}")
    logger.warning(
        "quality evidence window reset (%s); samples collected before this no "
        "longer count toward the release gate", what)


def resets() -> list[dict[str, Any]]:
    """Evidence windows that were superseded by a version bump."""
    try:
        history = json.loads((paths.LOGS_PATH / _RESET_LOG).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    return [row for row in history if isinstance(row, dict)] if isinstance(history, list) else []


def window() -> dict[str, Any]:
    """The evidence window a sample recorded right now would belong to.

    `resets_when` is stated explicitly because it is the whole trap: samples are
    bound to one build, so the version has to be frozen while they accumulate.
    """
    session = current(create=False)
    return {
        "active": session is not None,
        "release_version": release_version(),
        "git_commit": str((session or {}).get("git_commit") or ""),
        "quality_session_id": str((session or {}).get("quality_session_id") or ""),
        "started_at": str((session or {}).get("started_at") or ""),
        "resets_when": "app.RELEASE_VERSION or the running commit changes",
        "previous_windows": resets(),
    }


def event_identity(*, create: bool = True) -> dict[str, str]:
    session = current(create=create)
    return {
        "release_version": release_version(),
        "git_commit": str((session or {}).get("git_commit") or git_commit()),
        "quality_session_id": str((session or {}).get("quality_session_id") or ""),
    }


def matches(row: dict[str, Any], session: dict[str, Any] | None = None) -> bool:
    session = session or current(create=False)
    if not session:
        return False
    return all(
        str(row.get(key) or "").strip() == str(session.get(key) or "").strip()
        for key in ("release_version", "git_commit", "quality_session_id")
    )
