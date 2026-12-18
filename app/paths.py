"""Central path resolution for 小言 AI (Xiaoyan AI).

HARD RULE: every runtime path is derived dynamically from this file's location
or from an explicit environment override. Nothing is ever hard-coded to an
absolute folder, and nothing points at the legacy ``xiaoyan`` project.

The project root is the parent of the ``app`` package. All runtime state
(database, logs, browser profile, output workspace) lives under ``data_root``,
which defaults to ``<project_root>/runtime`` but can be redirected with the
``XIAOYAN_DATA_ROOT`` environment variable (e.g. to a per-user AppData dir for
a packaged build).
"""

from __future__ import annotations

import os
from pathlib import Path

# project_root = the folder that contains the `app/` package, computed from
# this file's own location. Never hard-coded.
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

# data_root: all writable runtime state. Default lives inside the project so a
# fresh checkout is self-contained; override via env for packaged installs.
_data_override = os.environ.get("XIAOYAN_DATA_ROOT", "").strip()
DATA_ROOT: Path = (
    Path(_data_override).expanduser().resolve()
    if _data_override
    else (PROJECT_ROOT / "runtime").resolve()
)

DATABASE_PATH: Path = DATA_ROOT / "db" / "xiaoyan.db"
RUNTIME_PATH: Path = DATA_ROOT
LOGS_PATH: Path = DATA_ROOT / "logs"
BROWSER_PROFILE_PATH: Path = DATA_ROOT / "browser_profile"
OUTPUT_WORKSPACE_PATH: Path = DATA_ROOT / "workspace"
SKILLS_PATH: Path = DATA_ROOT / "skills"
SKILL_DRAFTS_PATH: Path = DATA_ROOT / "skill_drafts"

# Artifacts produced by tools (screenshots, etc.). Kept out of the LLM payload.
ARTIFACTS_PATH: Path = DATA_ROOT / "artifacts"
SCREENSHOTS_PATH: Path = ARTIFACTS_PATH / "screenshots"

# Files the USER uploads (from the chat composer, PC or phone) for 小言 to read/use.
# A dedicated readable root added to the agent's allowed_roots so file_read/_document work.
UPLOADS_PATH: Path = DATA_ROOT / "uploads"

# Secrets live in their own tree, separate from the DB, per keystore safety
# rules (key and ciphertext must not share a folder).
SECRETS_ROOT: Path = DATA_ROOT / "secrets"

# Static / template assets (read-only, shipped with the app).
WEB_STATIC_PATH: Path = PROJECT_ROOT / "app" / "static"
WEB_TEMPLATES_PATH: Path = PROJECT_ROOT / "app" / "templates"


def ensure_dirs() -> None:
    """Create every writable runtime directory if missing. Idempotent."""
    for d in (
        DATA_ROOT,
        DATABASE_PATH.parent,
        LOGS_PATH,
        BROWSER_PROFILE_PATH,
        OUTPUT_WORKSPACE_PATH,
        SKILLS_PATH,
        SKILL_DRAFTS_PATH,
        ARTIFACTS_PATH,
        SCREENSHOTS_PATH,
        SECRETS_ROOT,
    ):
        d.mkdir(parents=True, exist_ok=True)


def summary() -> dict[str, str]:
    """Return the canonical path set, shown in the startup banner."""
    return {
        "project_root": str(PROJECT_ROOT),
        "data_root": str(DATA_ROOT),
        "database_path": str(DATABASE_PATH),
        "runtime_path": str(RUNTIME_PATH),
        "logs_path": str(LOGS_PATH),
        "browser_profile_path": str(BROWSER_PROFILE_PATH),
        "output_workspace_path": str(OUTPUT_WORKSPACE_PATH),
        "skills_path": str(SKILLS_PATH),
        "skill_drafts_path": str(SKILL_DRAFTS_PATH),
    }


def assert_not_legacy() -> None:
    """Fail fast if any resolved path leaks into the legacy ``xiaoyan`` tree.

    The new project must never read or write the old folder. The check is a
    case-insensitive match on a path segment named exactly ``xiaoyan`` (the new
    project is ``newxiaoyan``, which must not trip it).
    """
    for name, value in summary().items():
        segments = [seg.lower() for seg in Path(value).parts]
        if "xiaoyan" in segments:  # exact segment, not substring
            raise RuntimeError(
                f"Path rule violation: {name}={value} points into the legacy "
                "xiaoyan project. All runtime paths must stay under newxiaoyan."
            )
