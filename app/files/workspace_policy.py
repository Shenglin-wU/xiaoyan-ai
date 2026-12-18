"""Per-workspace permission policy (開發指令 §6).

A path is operable only if it sits inside a workspace the user authorized in
Settings, and the operation is allowed by that workspace's permission level:

  read_only — read only
  organize  — read, create folders, copy, move, rename (no permanent delete)
  output    — 小言 may create new files / write output

The authoritative list lives in the DB (Workspace rows). This module never
hard-codes a path; it only classifies a candidate path against the user's
authorized workspaces. The global safety white-wall (app.agent.safety) still
applies on top of this (protected paths are refused even inside a workspace).
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

LEVELS = ("read_only", "organize", "output")
_WRITABLE = ("organize", "output")
_ORGANIZE = ("organize", "output")


def _canon(path: str) -> Optional[Path]:
    try:
        return Path(path).expanduser().resolve()
    except Exception:  # noqa: BLE001
        return None


def _workspaces() -> list[tuple[Path, str]]:
    from app.db import database

    out = []
    for w in database.list_workspaces():
        c = _canon(w["path"])
        if c is not None:
            out.append((c, w.get("permission_level", "organize")))
    return out


def level_for(path: str) -> Optional[str]:
    """Most-permissive permission level among workspaces containing `path`.

    Returns None if the path is not inside any authorized workspace.
    """
    c = _canon(path)
    if c is None:
        return None
    best: Optional[str] = None
    rank = {"read_only": 0, "organize": 1, "output": 2}
    for root, level in _workspaces():
        inside = c == root
        if not inside:
            try:
                c.relative_to(root)
                inside = True
            except ValueError:
                inside = False
        if inside and (best is None or rank.get(level, 0) > rank.get(best, 0)):
            best = level
    return best


def can_read(path: str) -> bool:
    """Reading is bounded by the system/sensitive BLACKLIST (safety.is_read_blocked),
    NOT by the workspace allow-list: the user can read the Desktop, Documents, other
    user folders and D:/E: … — everything except Windows/Program Files/ProgramData/
    AppData/recycle/restore, 小言's own secrets+db+profile, and credential files.
    Write/move/delete stay gated by the workspace level (can_write/can_organize)."""
    from app.agent import safety  # deferred: avoid an import cycle at module load

    return not safety.is_read_blocked(path)


def can_write(path: str) -> bool:
    """Create / write a (new) file or directory: organize or output."""
    return level_for(path) in _WRITABLE


# The owner's own everyday folders. 「想直接存到桌面，要先在設定裡授權桌面」 - a finished
# video, sheet or document could not be saved to the Desktop of a machine with no
# workspace set up, and the owner asked for that to just work.
_STANDARD_FOLDERS = ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music")


def standard_user_folders() -> list[Path]:
    import os

    from app.files import known_folders

    home = Path(os.path.expanduser("~"))
    # The folders Windows really uses first (OneDrive moves and renames them: 桌面),
    # then the usual places.
    roots = [p for name in _STANDARD_FOLDERS for p in known_folders.all_places(name)]
    roots += [home / name for name in _STANDARD_FOLDERS]
    for key in ("OneDrive", "OneDriveConsumer"):
        if os.environ.get(key):
            roots += [Path(os.environ[key]) / name for name in _STANDARD_FOLDERS]
    out = []
    for root in roots:
        c = _canon(str(root))
        if c is not None and c.is_dir() and c not in out:
            out.append(c)
    return out


def in_standard_user_folder(path: str) -> bool:
    c = _canon(path)
    if c is None:
        return False
    for root in standard_user_folders():
        try:
            c.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def can_create_new(path: str) -> bool:
    """May 小言 put a NEW file it made here?

    Anywhere it may write, and also the owner's everyday folders (Desktop, Documents,
    Downloads, Pictures, Videos, Music). Only for creating: the callers version the
    name so nothing existing is replaced. Moving, renaming and deleting are not this.
    """
    if can_write(path):
        return True
    from app.agent import safety  # deferred: avoid an import cycle at module load

    return (in_standard_user_folder(path) and not safety.is_read_blocked(path)
            and not safety.is_forbidden_path(path))


def authorize(folders) -> int:
    """Register folders the owner agreed 小言 may organize (a yes in the conversation).
    Already registered ones are left as they are. Returns how many were added."""
    from app.db import database

    have = {str(c) for c in (_canon(w["path"]) for w in database.list_workspaces()) if c}
    added = 0
    for folder in folders or []:
        c = _canon(str(folder))
        if c is None or str(c) in have:
            continue
        database.add_workspace(c.name or str(c), str(c), "organize")
        have.add(str(c))
        added += 1
    return added


def can_organize(path: str) -> bool:
    """Move / rename / copy-destination: organize or output."""
    return level_for(path) in _ORGANIZE


def can_recycle(path: str) -> bool:
    """Move to recycle bin (reversible): organize or output, with confirmation."""
    return level_for(path) in _WRITABLE


def deny_reason(path: str, need: str) -> str:
    """Human-free machine reason for a denied operation (for ToolResult.error_type)."""
    if need == "read":
        # Reads are denied only by the system/sensitive blacklist now.
        return "read_path_blocked"
    lvl = level_for(path)
    if lvl is None:
        return "path_not_in_authorized_workspace"
    return f"workspace_is_{lvl}_cannot_{need}"
