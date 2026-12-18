"""Where an installed 小言 keeps the owner's data, and moving it there from old installs.

Mutable data lives under %LOCALAPPDATA%\\XiaoyanAI so an update that replaces the program
folder cannot replace it. Installs from before that kept it in <program>\\runtime; the
first start copies what is missing (never over newer data) and leaves a marker.
"""
from __future__ import annotations

import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import MutableMapping

MIGRATION_MARKER = ".legacy-install-data-migrated-v1"
PERSISTENT_DIRS = (
    "artifacts", "browser_profile", "chrome_cdp_profile", "db", "experience",
    "problem_reports", "secrets", "skills", "skill_drafts", "tts_cache", "uploads",
    "user_rules", "video_review", "vision_trace", "voice_engines", "webshots",
    "whisper_models", "workspace",
)
PERSISTENT_FILES = (
    "orb_state.json", "last_fathers_draft_response.json", "upgrade-preservation.json",
    "upgrade-preservation-result.json", ".req.stamp", ".voice.req.stamp",
    ".voice.model.stamp", "win-ca-bundle.pem",
)


def _product_home(environ: MutableMapping[str, str]) -> Path:
    base = environ.get("LOCALAPPDATA") or environ.get("USERPROFILE") or str(Path.home())
    return Path(base) / "XiaoyanAI"


def _copy_missing(source: Path, destination: Path) -> None:
    if not source.exists():
        return
    if source.is_file():
        if not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        return
    destination.mkdir(parents=True, exist_ok=True)
    for item in source.rglob("*"):
        target = destination / item.relative_to(source)
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def configure(app_root: Path, packaged: bool,
              environ: MutableMapping[str, str] | None = None) -> Path:
    """Set the data/state folders in `environ` (inherited by every process started
    after) and move legacy data; returns the data root."""
    environ = os.environ if environ is None else environ
    home = _product_home(environ)
    if packaged:
        # An installed copy never inherits test or updater overrides: an earlier updater
        # carried XIAOYAN_DATA_ROOT + XIAOYAN_BROWSER_RUNTIME=isolated into the installed
        # supervisor, which then used a test database and browser profile.
        environ["XIAOYAN_ORB_STATE_DIR"] = str(home / "state")
        environ["XIAOYAN_DATA_ROOT"] = str(home / "data")
        environ.pop("XIAOYAN_BROWSER_RUNTIME", None)
        environ.pop("XIAOYAN_BROWSER_MODE", None)
    elif not environ.get("XIAOYAN_DATA_ROOT"):
        environ.setdefault("XIAOYAN_ORB_STATE_DIR", str(home / "state"))
        environ["XIAOYAN_DATA_ROOT"] = str(home / "data")

    data_root = Path(os.path.abspath(environ["XIAOYAN_DATA_ROOT"]))
    data_root.mkdir(parents=True, exist_ok=True)
    legacy = Path(os.path.abspath(app_root)) / "runtime"
    marker = data_root / MIGRATION_MARKER
    if os.path.normcase(str(legacy)) != os.path.normcase(str(data_root)) and not marker.exists():
        for name in (*PERSISTENT_DIRS, *PERSISTENT_FILES):
            _copy_missing(legacy / name, data_root / name)
        marker.write_text(datetime.now(timezone.utc).isoformat(), encoding="ascii")
    return data_root
