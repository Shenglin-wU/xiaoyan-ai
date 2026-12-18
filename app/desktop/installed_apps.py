"""Dynamic index of the apps actually installed on THIS machine — so 小言 knows what it
can open, instead of a tiny hard-coded name map.

Read-only discovery from two generic Windows sources (no per-app hardcoding):
  • Start Menu shortcuts (*.lnk) under ProgramData + the user's AppData — the .lnk filename
    is the app's friendly display name (e.g. "LINE.lnk" → "LINE"), and the .lnk itself is a
    launchable target.
  • Registry `App Paths` (HKLM/HKCU) — canonical exe launch entries (chrome.exe, …).

Nothing here writes, installs, or inspects file CONTENT; it only reads names + launch paths.
Resolution is fuzzy by name so "打開LINE" finds the LINE shortcut without a special case.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from app.logging_setup import get_logger

logger = get_logger("app.desktop.installed_apps")

# Shortcuts that are not "an app you'd open" — uninstallers, help/website links, etc.
_NOISE = ("uninstall", "解除安裝", "移除安裝", "移除 ", "readme", "read me", "說明文件",
          "help", "website", "官網", "homepage", "home page", "documentation", "文件",
          "license", "授權", "release notes", "更新日誌", "回報問題", "report")

_CACHE: Optional[dict[str, dict]] = None


def _start_menu_dirs() -> list[Path]:
    dirs: list[Path] = []
    pd = os.environ.get("ProgramData", r"C:\ProgramData")
    ap = os.environ.get("APPDATA", "")
    dirs.append(Path(pd) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    if ap:
        dirs.append(Path(ap) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    return [d for d in dirs if d.exists()]


def _is_noise(name: str) -> bool:
    low = name.lower()
    return any(n in low for n in _NOISE)


def _scan_start_menu() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for base in _start_menu_dirs():
        try:
            for root, _dirs, files in os.walk(base):
                for f in files:
                    if not f.lower().endswith(".lnk"):
                        continue
                    name = f[:-4].strip()           # strip ".lnk"
                    if not name or _is_noise(name):
                        continue
                    key = name.lower()
                    if key not in out:
                        out[key] = {"name": name, "path": str(Path(root) / f),
                                    "source": "start_menu"}
        except OSError:  # noqa: BLE001 — a single unreadable dir must not kill discovery
            continue
    return out


def _scan_app_paths() -> dict[str, dict]:
    out: dict[str, dict] = {}
    try:
        import winreg  # type: ignore
    except ImportError:
        return out
    sub_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            key = winreg.OpenKey(hive, sub_path)
        except OSError:
            continue
        try:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(key, i)
                    i += 1
                except OSError:
                    break
                if not sub.lower().endswith(".exe"):
                    continue
                name = sub[:-4].strip()
                if not name:
                    continue
                path = sub
                try:
                    sk = winreg.OpenKey(key, sub)
                    try:
                        val, _ = winreg.QueryValueEx(sk, None)   # default value = exe path
                        if val:
                            path = val.strip('"')
                    finally:
                        winreg.CloseKey(sk)   # close even if QueryValueEx raised
                except OSError:
                    pass
                key_l = name.lower()
                if key_l not in out:
                    out[key_l] = {"name": name, "path": path, "source": "app_paths"}
        finally:
            winreg.CloseKey(key)
    return out


def scan(force: bool = False) -> dict[str, dict]:
    """Build (and cache) the installed-app index: {name_lower: {name, path, source}}."""
    global _CACHE
    if _CACHE is not None and not force:
        return _CACHE
    idx: dict[str, dict] = {}
    idx.update(_scan_app_paths())     # canonical exes first
    idx.update(_scan_start_menu())    # friendlier Start-Menu names win on collision
    _CACHE = idx
    logger.info("installed_apps indexed: %d", len(idx))
    return idx


def resolve(name: str) -> Optional[dict]:
    """Find an installed app's launch entry by fuzzy name. None when nothing matches.

    Exact name first, then contains-match (shortest display name wins as the closest)."""
    if not name:
        return None
    q = name.strip().lower()
    idx = scan()
    if q in idx:
        return idx[q]
    cands = [v for k, v in idx.items() if q and (q in k or k in q)]
    if not cands:
        return None
    cands.sort(key=lambda v: len(v["name"]))
    return cands[0]


def list_names(limit: int = 250) -> list[str]:
    """Sorted, de-duplicated friendly names of installed apps (for 「我有哪些軟體可開」)."""
    idx = scan()
    names = sorted({v["name"] for v in idx.values()}, key=str.lower)
    return names[:limit]
