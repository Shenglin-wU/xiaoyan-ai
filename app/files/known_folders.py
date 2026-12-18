"""Where the owner's everyday folders really are - asked of Windows, not guessed.

Another computer (2026-11-02): its Desktop is OneDrive's 「C:\\Users\\otheruser\\OneDrive\\桌面」
(OneDrive backup moves Desktop / Documents / Pictures, and names them in the display
language), while 小言 assumed 「C:\\Users\\otheruser\\Desktop」 in a dozen places. The folder it
registered for organizing was the empty old one, so 「幫我整理桌面」 could look at the real
desktop but move nothing in it. Windows knows where each folder went
(SHGetKnownFolderPath); home + the English name is only the fallback.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

# FOLDERID_* GUIDs (KnownFolders.h).
_GUIDS = {
    "Desktop": (0xB4BFCC3A, 0xDB2C, 0x424C, (0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41)),
    "Documents": (0xFDD39AD0, 0x238F, 0x46AF, (0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7)),
    "Downloads": (0x374DE290, 0x123F, 0x4565, (0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B)),
    "Pictures": (0x33E28130, 0x4E1E, 0x4676, (0x83, 0x5A, 0x98, 0x39, 0x5C, 0x3B, 0xC3, 0xBB)),
    "Videos": (0x18989B1D, 0x99B5, 0x455B, (0x84, 0x1C, 0xAB, 0x7C, 0x74, 0xE4, 0xDD, 0xFC)),
    "Music": (0x4BD8D571, 0x6D19, 0x48D3, (0xBE, 0x97, 0x42, 0x22, 0x20, 0x08, 0x0E, 0x43)),
}
NAMES = tuple(_GUIDS)
_CACHE: dict[str, Optional[Path]] = {}


def _ask_windows(name: str) -> Optional[Path]:
    if sys.platform != "win32" or name not in _GUIDS:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        d1, d2, d3, d4 = _GUIDS[name]
        guid = _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))
        out = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) != 0:
            return None
        try:
            return Path(out.value) if out.value else None
        finally:
            ctypes.windll.ole32.CoTaskMemFree(out)
    except Exception:  # noqa: BLE001 - fall back to the usual place
        return None


def real(name: str) -> Path:
    """The folder Windows uses for `name` (Desktop, Documents, Downloads, Pictures,
    Videos, Music); home + name when Windows does not say or it is not there."""
    if name not in _CACHE:
        found = _ask_windows(name)
        _CACHE[name] = found if found is not None and found.is_dir() else None
    return _CACHE[name] or (Path.home() / name)


def all_places(name: str) -> list[Path]:
    """The real folder first, then home + name when that is a different folder that
    exists (an old Desktop left behind when OneDrive took it over)."""
    out = [real(name)]
    plain = Path.home() / name
    if plain.is_dir() and _norm(plain) != _norm(out[0]):
        out.append(plain)
    return out


def name_of(path) -> str:
    """Which everyday folder this path is (its English name), or ""."""
    p = _norm(Path(path))
    for name in NAMES:
        if any(_norm(f) == p for f in all_places(name)):
            return name
    return ""


def _norm(p: Path) -> str:
    try:
        return os.path.normcase(str(p.resolve()))
    except OSError:
        return os.path.normcase(str(p))


# The owner's everyday folders a person removed on purpose are never added back.
DECLINED_SETTING = "workspaces_declined"
_LABELS = {"Desktop": "桌面", "Documents": "文件", "Downloads": "下載", "Pictures": "圖片",
           "Videos": "影片", "Music": "音樂"}


def declined() -> set[str]:
    try:
        from app.db import database

        return {_norm(Path(p)) for p in database.get_setting(DECLINED_SETTING, []) or []}
    except Exception:  # noqa: BLE001
        return set()


def note_declined(path: str) -> None:
    """A workspace the owner removed: remembered so startup does not register it again."""
    try:
        from app.db import database

        kept = list(database.get_setting(DECLINED_SETTING, []) or [])
        if _norm(Path(path)) not in {_norm(Path(p)) for p in kept}:
            database.set_setting(DECLINED_SETTING, (kept + [str(path)])[-50:])
    except Exception:  # noqa: BLE001
        pass


def ensure_everyday_folders() -> int:
    """Register the owner's everyday folders (where Windows really keeps them) as places
    小言 may organize, unless the owner removed one. Returns how many were added.

    They used to be registered only by the web settings page's 「設定常用資料夾」, and
    that page was taken away on 2026-10-22 - so every install since had none, and
    「幫我整理桌面」 was answered 「我沒有存取桌面的權限，請新增授權」, with no way left
    to add it (another computer, 2026-11-02). An older install's guessed home + name
    folder lends its own permission level to the real one."""
    try:
        from app.db import database
    except Exception:  # noqa: BLE001
        return 0
    try:
        listed = database.list_workspaces()
    except Exception:  # noqa: BLE001
        return 0
    have = {_norm(Path(w["path"])): w for w in listed}
    removed = declined()
    home = Path.home()
    added = 0
    for name in NAMES:
        actual = real(name)
        key = _norm(actual)
        if key in have or key in removed or not actual.is_dir():
            continue
        guessed = have.get(_norm(home / name))
        level = str(guessed.get("permission_level") or "organize") if guessed else "organize"
        label = str(guessed.get("display_name") or guessed.get("name") or "") if guessed else ""
        try:
            database.add_workspace(label or _LABELS.get(name, name), str(actual), level)
            added += 1
        except Exception:  # noqa: BLE001
            continue
    return added
