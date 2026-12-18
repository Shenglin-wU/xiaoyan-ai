"""Local media processing (video, pictures) that tools call; nothing here talks to a model."""

from __future__ import annotations

import os
from pathlib import Path


def _home(folder_name: str) -> Path:
    """The owner's standard folder (Videos / Pictures) under 小言作品.

    Finished work used to land in 小言's output folder under AppData, which nobody can
    find. XIAOYAN_MEDIA_OUTPUT moves it (the test suite points it at a temp folder).
    """
    override = os.environ.get("XIAOYAN_MEDIA_OUTPUT", "").strip()
    if override:
        folder = Path(override)
    else:
        from app.files import workspace_policy

        from app.files import known_folders

        base = next((f for f in workspace_policy.standard_user_folders()
                     if f.name == folder_name or known_folders.name_of(f) == folder_name), None)
        if base is None:
            from app import paths

            return paths.ARTIFACTS_PATH / "generated"
        folder = base / "小言作品"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass      # Windows' ransomware protection; callers place files via protected_folders
    return folder


def video_home() -> Path:
    """Where finished videos go by default: Videos\\小言作品."""
    return _home("Videos")


def picture_home() -> Path:
    """Where finished pictures go when they cannot sit next to the original: Pictures\\小言作品."""
    return _home("Pictures")
