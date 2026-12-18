"""Reviewed declarative skills shipped with Xiaoyan.

Bundled skills contain only ``skill.json`` and ``SKILL.md``. They are copied to
the user's writable skill store on first use and updated only when the existing
copy is still Xiaoyan-managed. User-created skills are never overwritten.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from app import paths


BUNDLED_ROOT = Path(__file__).resolve().parent / "bundled"
_ALLOWED_FILES = {"skill.json", "SKILL.md"}


def sync() -> list[str]:
    """Install or refresh reviewed built-in skills and return changed ids."""
    paths.ensure_dirs()
    changed: list[str] = []
    if not BUNDLED_ROOT.exists():
        return changed

    for source in sorted(BUNDLED_ROOT.iterdir()):
        if not source.is_dir():
            continue
        files = {p.name for p in source.iterdir() if p.is_file()}
        if files != _ALLOWED_FILES:
            continue
        try:
            source_manifest = _manifest(source)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if source_manifest.get("managed_by") != "xiaoyan":
            continue

        destination = paths.SKILLS_PATH / source.name
        if destination.exists():
            try:
                installed_manifest = _manifest(destination)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            if installed_manifest.get("managed_by") != "xiaoyan":
                continue
            if installed_manifest.get("version") == source_manifest.get("version"):
                continue
            shutil.rmtree(destination)

        shutil.copytree(source, destination)
        changed.append(source.name)
    return changed


def _manifest(folder: Path) -> dict:
    data = json.loads((folder / "skill.json").read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("skill manifest must be an object")
    return data
