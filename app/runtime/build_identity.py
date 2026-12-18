"""Which build is this, when there is no Git repository to ask.

A packaged install ships without `.git`, so `git rev-parse` fails and the commit
reads as `unknown`. That is not cosmetic: `quality_session` refuses to open an
evidence window without a real commit, so every sample a real person produced on
an installed build was stamped with an empty session id and could never count
toward the release gate. The build writes its identity here instead.

Git still wins wherever a repository exists — a developer tree must report its
actual HEAD, not the identity of whatever was packaged last.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

from app import paths

FILENAME = "build_info.json"
_SHA = re.compile(r"^[0-9a-f]{7,40}$")


def path() -> Path:
    return paths.PROJECT_ROOT / FILENAME


def read() -> dict[str, Any]:
    """The packaged build identity, or an empty dict when running from source."""
    try:
        payload = json.loads(path().read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def commit() -> str:
    value = str(read().get("git_commit") or "").strip().lower()
    return value if _SHA.fullmatch(value) else ""


def write(*, version: str, git_commit: str) -> dict[str, Any]:
    """Stamp the identity into the tree so the packaged copy carries it."""
    commit_value = str(git_commit or "").strip().lower()
    if not _SHA.fullmatch(commit_value):
        raise ValueError("git_commit must be a Git commit SHA")
    from app.runtime import lineage

    payload = {
        "schema_version": 1,
        "release_version": str(version or "").strip(),
        "git_commit": commit_value,
        "lineage": lineage.fingerprint(),
        "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=True, indent=2) + "\n",
                      encoding="utf-8")
    return payload
