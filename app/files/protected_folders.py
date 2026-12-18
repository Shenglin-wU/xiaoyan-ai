"""Folders Windows will not let 小言 write to, and where the file goes instead.

Windows Security's ransomware protection (Controlled Folder Access) guards Pictures,
Videos, Documents and others against programs it does not trust. A blocked write
does not say "blocked": os.mkdir in Pictures raised FileNotFoundError [WinError 2]
(event 1123 in the Defender log), so a finished picture was lost and the reply read
「處理失敗（FileNotFoundError）」 - and 小言 then told the owner the file was in a
protected AppData folder, which was not the reason.

Changing that setting is the owner's to do. So: try the folder (create it, write a
tiny file, remove it); when Windows refuses, use Downloads\\小言作品 - not guarded by
default - and remember why, so the reply can say where the file went and how to let
小言 save in the folder that was asked for.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Optional

_NOTES: dict[str, str] = {}          # resolved fallback path -> why it is there


def can_write_into(folder: Path) -> bool:
    """Create the folder if needed and prove a file can be written there."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f".xiaoyan_write_test_{uuid.uuid4().hex[:8]}"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def fallback_folder() -> Path:
    """Downloads\\小言作品 (unguarded by default), else 小言's own output folder."""
    from app import paths
    from app.files import workspace_policy

    from app.files import known_folders

    downloads = known_folders.real("Downloads")
    downloads = downloads if downloads.is_dir() else next(
        (f for f in workspace_policy.standard_user_folders() if f.name == "Downloads"), None)
    if downloads is not None:
        folder = downloads / "小言作品"
        if can_write_into(folder):
            return folder
    folder = paths.ARTIFACTS_PATH / "generated"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def place(target: Path) -> Path:
    """`target` when its folder takes files; else the same name in the fallback
    folder (versioned, never over an existing file), with the reason remembered."""
    from app.files.service import _versioned

    target = Path(target)
    if can_write_into(target.parent):
        return target
    moved = _versioned(fallback_folder() / target.name)
    _NOTES[_key(moved)] = (
        f"Windows 安全性的「勒索軟體防護（受控資料夾存取）」不讓小言寫進「{target.parent.name}」資料夾，"
        f"所以這次存到「{moved.parent}」。想讓小言直接存到那裡，可以在 Windows 安全性 → "
        "病毒與威脅防護 → 勒索軟體防護 → 允許應用程式通過受控資料夾存取，把小言加入。")
    return moved


def note_for(path) -> Optional[str]:
    """Why a file is not where it was asked to go (None when it is)."""
    return _NOTES.get(_key(Path(path)))


def _key(path: Path) -> str:
    return os.path.normcase(str(path))
