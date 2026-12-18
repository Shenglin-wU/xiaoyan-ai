"""Where a computer's disk space went, and taking back what is safe to take back.

Owner, 2026-11-15, choosing what 小言 does next for ordinary people: 「電腦空間不夠、變慢」.
An ordinary person sees 「磁碟空間不足」 and does not know what may be deleted; the
answer is usually not their own files at all but what programs leave behind.

`scan()` only reads. It measures, each within a time budget:
* every fixed drive's free space;
* the user's temporary files (older than a day: the ones no running program still uses);
* the Recycle Bin;
* old installers in Downloads (.exe / .msi / .msix older than 30 days);
* the browsers' caches (Chrome / Edge / Brave), cleanable only with that browser closed;
* 小言's own caches (voice, footage looks, transcripts, cards, deck pictures, old updates);
* Windows Update's download cache (read only: cleaning it needs administrator rights);
* the largest files in the owner's own folders (listed, never cleaned in bulk).

`clean(kinds)` takes back only what scan calls cleanable, and reads back how much was
freed. The owner's own files are never in it: installers go to the Recycle Bin; temporary
files, browser caches and 小言's caches are removed; the Recycle Bin is emptied only when
asked for by name. The tool asks first (safety `disk_clean`), naming what and how much.
"""
from __future__ import annotations

import ctypes
import os
import shutil
import time
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Optional

from app import paths

TEMP_OLDER_THAN_S = 24 * 3600
INSTALLERS_OLDER_THAN_S = 30 * 24 * 3600
INSTALLER_EXTS = (".exe", ".msi", ".msix", ".msixbundle")
BIG_FILE_BYTES = 300 * 1024 * 1024
WALK_BUDGET_S = 4.0
SCAN_BUDGET_S = 20.0
KINDS = ("temp", "recycle_bin", "installers", "browser_cache", "xiaoyan_cache")
NAMES = {"temp": "暫存檔", "recycle_bin": "資源回收筒", "installers": "下載資料夾裡的舊安裝檔",
         "browser_cache": "瀏覽器快取", "xiaoyan_cache": "小言自己的快取",
         "windows_update": "Windows 更新下載檔", "big_files": "大檔案"}
# 小言's own folders that only hold what can be made again.
_OWN_CACHES = ("tts_cache", "footage_watch", "video_transcripts", "stabilize", "html_cards",
               "speech_mistakes", "deck_pictures")
_BROWSERS = {
    "chrome.exe": ("Google", "Chrome"), "msedge.exe": ("Microsoft", "Edge"),
    "brave.exe": ("BraveSoftware", "Brave-Browser"),
}
_CACHE_PARTS = ("Cache", "Code Cache", "GPUCache", "Service Worker\\CacheStorage")

_LAST: dict = {}


def human(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TB"


# ── measuring ────────────────────────────────────────────────────────────────

def _walk(root: Path, deadline: float, keep: Optional[Callable] = None, cancelled=None) -> dict:
    """Bytes and files under root (only those `keep(path, stat)` accepts), within the
    deadline; `complete` False when the walk ran out of time."""
    total, files, complete = 0, 0, True
    stack = [root]
    while stack:
        if time.monotonic() > deadline or (cancelled and cancelled()):
            complete = False
            break
        here = stack.pop()
        try:
            with os.scandir(here) as entries:
                for e in entries:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(Path(e.path))
                        elif e.is_file(follow_symlinks=False):
                            st = e.stat(follow_symlinks=False)
                            if keep is None or keep(e.path, st):
                                total += st.st_size
                                files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return {"bytes": total, "files": files, "complete": complete}


def drives() -> list:
    out = []
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
    except Exception:  # noqa: BLE001
        mask = 1 << 2
    for i in range(26):
        if not mask & (1 << i):
            continue
        root = f"{chr(65 + i)}:\\"
        try:
            if ctypes.windll.kernel32.GetDriveTypeW(root) != 3:     # fixed disks only
                continue
            u = shutil.disk_usage(root)
        except Exception:  # noqa: BLE001
            continue
        out.append({"drive": root[:2], "total": u.total, "free": u.free, "used": u.used,
                    "free_percent": round(100.0 * u.free / max(1, u.total), 1)})
    return out


class _RecycleInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]


def recycle_bin() -> dict:
    info = _RecycleInfo()
    info.cbSize = ctypes.sizeof(_RecycleInfo)
    try:
        if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) != 0:
            return {"bytes": 0, "files": 0, "readable": False}
    except Exception:  # noqa: BLE001
        return {"bytes": 0, "files": 0, "readable": False}
    return {"bytes": int(info.i64Size), "files": int(info.i64NumItems), "readable": True}


def _temp_root() -> Path:
    return Path(os.environ.get("TEMP") or os.environ.get("TMP") or (Path.home() / "AppData" / "Local" / "Temp"))


def _changed_at(st) -> float:
    """When a file was last written or created here: a temporary file copied in a minute
    ago keeps its old date, and the later of the two keeps it."""
    return max(st.st_mtime, st.st_ctime)


def _old(seconds: float):
    now = time.time()
    return lambda _p, st: now - _changed_at(st) > seconds


def _downloads() -> Path:
    from app.files import known_folders

    return known_folders.real("Downloads")


def _installer(p: str, st) -> bool:
    return p.lower().endswith(INSTALLER_EXTS) and time.time() - st.st_mtime > INSTALLERS_OLDER_THAN_S


def _browser_cache_dirs() -> dict:
    """{browser exe: [cache folders]} for the browsers on this computer."""
    local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    out: dict = {}
    for exe, (vendor, product) in _BROWSERS.items():
        data = local / vendor / product / "User Data"
        if not data.is_dir():
            continue
        dirs = []
        try:
            profiles = [p for p in data.iterdir() if p.is_dir() and (p.name == "Default" or p.name.startswith("Profile "))]
        except OSError:
            profiles = []
        for prof in profiles:
            for part in _CACHE_PARTS:
                d = prof / part
                if d.is_dir():
                    dirs.append(d)
        if dirs:
            out[exe] = dirs
    return out


def _running(exe: str) -> bool:
    try:
        import subprocess

        r = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/NH"], capture_output=True, text=True,
                           timeout=8, creationflags=0x08000000)
        return exe.lower() in (r.stdout or "").lower()
    except Exception:  # noqa: BLE001 - unsure: treat it as running (its cache stays)
        return True


def _own_cache_dirs() -> list:
    root = Path(paths.DATA_ROOT)
    out = [root / name for name in _OWN_CACHES if (root / name).is_dir()]
    return out


def _old_updates() -> list:
    """Installers of earlier 小言 updates, all but the newest."""
    folder = Path(paths.DATA_ROOT) / "updates"
    try:
        found = sorted((f for f in folder.glob("*.exe") if f.is_file()), key=lambda f: f.stat().st_mtime)
    except OSError:
        return []
    return found[:-1]


def _owner_folders() -> list:
    """The owner's everyday folders, where Windows really keeps them (OneDrive included)."""
    from app.files import known_folders

    out: list = []
    for name in known_folders.NAMES:
        for p in known_folders.all_places(name):
            if p.is_dir() and p not in out:
                out.append(p)
    return out


def _program_tree(name: str) -> bool:
    """A folder of a program's own files (a Python environment, packages): its big files
    are a program's, not the owner's to tidy - torch's dnnl.lib led the list (live)."""
    n = name.lower()
    return (n.startswith(".") or n in ("node_modules", "appdata", "__pycache__", "site-packages", "dist-packages")
            or "venv" in n)


def _big_files(deadline: float, cancelled=None, limit: int = 10) -> list:
    found: list = []
    for root in _owner_folders():
        stack = [root]
        while stack and time.monotonic() < deadline and not (cancelled and cancelled()):
            here = stack.pop()
            try:
                with os.scandir(here) as entries:
                    for e in entries:
                        try:
                            if e.is_symlink():
                                continue
                            if e.is_dir(follow_symlinks=False):
                                if not _program_tree(e.name):
                                    stack.append(Path(e.path))
                            elif e.is_file(follow_symlinks=False):
                                st = e.stat(follow_symlinks=False)
                                if st.st_size >= BIG_FILE_BYTES:
                                    found.append({"path": e.path, "bytes": st.st_size,
                                                  "modified": time.strftime("%Y-%m-%d", time.localtime(st.st_mtime))})
                        except OSError:
                            continue
            except OSError:
                continue
    found.sort(key=lambda f: f["bytes"], reverse=True)
    return found[:limit]


def scan(cancelled=None) -> dict:
    """What takes space, measured. Nothing is changed."""
    started = time.monotonic()
    end = started + SCAN_BUDGET_S

    def budget() -> float:
        return min(end, time.monotonic() + WALK_BUDGET_S)

    places: list = []
    temp = _walk(_temp_root(), budget(), _old(TEMP_OLDER_THAN_S), cancelled)
    places.append({"kind": "temp", "bytes": temp["bytes"], "files": temp["files"], "complete": temp["complete"],
                   "cleanable": temp["bytes"] > 0, "how": "刪除（只刪一天以前、沒有程式在用的暫存檔）"})
    rb = recycle_bin()
    places.append({"kind": "recycle_bin", "bytes": rb["bytes"], "files": rb["files"], "complete": rb["readable"],
                   "cleanable": rb["bytes"] > 0, "how": "清空（清空後就找不回來）"})
    inst = _walk(_downloads(), budget(), _installer, cancelled)
    places.append({"kind": "installers", "bytes": inst["bytes"], "files": inst["files"], "complete": inst["complete"],
                   "cleanable": inst["bytes"] > 0, "how": "移到資源回收筒（30 天以前下載的安裝程式）"})
    browsers = _browser_cache_dirs()
    b_bytes = b_files = 0
    open_ones = []
    for exe, dirs in browsers.items():
        for d in dirs:
            got = _walk(d, budget(), None, cancelled)
            b_bytes += got["bytes"]
            b_files += got["files"]
        if _running(exe):
            open_ones.append(exe.replace(".exe", ""))
    places.append({"kind": "browser_cache", "bytes": b_bytes, "files": b_files, "complete": True,
                   "cleanable": b_bytes > 0 and not open_ones, "open_browsers": open_ones,
                   "how": ("刪除（網頁下次會重新下載；登入狀態、書籤、密碼都不受影響）" if not open_ones
                           else "要先把 " + "、".join(open_ones) + " 關掉才能清")})
    own = 0
    for d in _own_cache_dirs():
        own += _walk(d, budget(), None, cancelled)["bytes"]
    updates = _old_updates()
    own += sum(f.stat().st_size for f in updates if f.exists())
    places.append({"kind": "xiaoyan_cache", "bytes": own, "files": 0, "complete": True, "cleanable": own > 0,
                   "how": "刪除（語音、影片分析、簡報插圖這類可以再做出來的檔案，和舊版更新檔）"})
    wu = _walk(Path(os.environ.get("WINDIR") or "C:\\Windows") / "SoftwareDistribution" / "Download",
               budget(), None, cancelled)
    places.append({"kind": "windows_update", "bytes": wu["bytes"], "files": wu["files"], "complete": wu["complete"],
                   "cleanable": False,
                   "how": "要系統管理員權限，請用 Windows 的「磁碟清理」→「清理系統檔案」"})
    big = _big_files(min(end, time.monotonic() + 6.0), cancelled)
    result = {"drives": drives(), "places": places, "big_files": big,
              "cleanable_bytes": sum(p["bytes"] for p in places if p["cleanable"]),
              "seconds": round(time.monotonic() - started, 1)}
    _LAST.clear()
    _LAST.update(result, at=time.time())
    return result


def last_scan(max_age_s: float = 900.0) -> dict:
    if _LAST and time.time() - float(_LAST.get("at") or 0) <= max_age_s:
        return dict(_LAST)
    return {}


# ── cleaning ─────────────────────────────────────────────────────────────────

def _remove_files(root: Path, keep: Optional[Callable], deadline: float, cancelled=None) -> dict:
    """Removes the files under root that `keep` accepts; a file in use is left. Empty
    folders it leaves behind are removed too (never root itself)."""
    freed, removed, skipped = 0, 0, 0
    dirs: list = []
    stack = [root]
    while stack and time.monotonic() < deadline and not (cancelled and cancelled()):
        here = stack.pop()
        try:
            with os.scandir(here) as entries:
                for e in entries:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(Path(e.path))
                            dirs.append(Path(e.path))
                        elif e.is_file(follow_symlinks=False):
                            st = e.stat(follow_symlinks=False)
                            if keep is not None and not keep(e.path, st):
                                continue
                            try:
                                os.remove(e.path)
                                freed += st.st_size
                                removed += 1
                            except OSError:
                                skipped += 1
                    except OSError:
                        continue
        except OSError:
            continue
    for d in sorted(dirs, key=lambda p: len(str(p)), reverse=True):
        try:
            d.rmdir()
        except OSError:
            pass
    return {"freed": freed, "removed": removed, "skipped": skipped}


def _empty_recycle_bin() -> dict:
    before = recycle_bin()
    try:
        # SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
        ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x1 | 0x2 | 0x4)
    except Exception:  # noqa: BLE001
        pass
    after = recycle_bin()
    return {"freed": max(0, before["bytes"] - after["bytes"]), "removed": max(0, before["files"] - after["files"]),
            "skipped": after["files"]}


def _installers_to_recycle_bin(deadline: float, cancelled=None) -> dict:
    from app.files import service

    freed, removed, skipped = 0, 0, 0
    found = []
    stack = [_downloads()]
    while stack and time.monotonic() < deadline:
        here = stack.pop()
        try:
            with os.scandir(here) as entries:
                for e in entries:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(Path(e.path))
                    elif e.is_file(follow_symlinks=False):
                        st = e.stat(follow_symlinks=False)
                        if _installer(e.path, st):
                            found.append((e.path, st.st_size))
        except OSError:
            continue
    for path, size in found:
        if cancelled and cancelled():
            break
        r = service.move_to_recycle_bin(path)
        if r.success:
            freed += size
            removed += 1
        else:
            skipped += 1
    return {"freed": freed, "removed": removed, "skipped": skipped, "to_recycle_bin": True}


def clean(kinds: list, cancelled=None) -> dict:
    """Takes back the space of each kind asked for. {kind: {freed, removed, skipped, ...}}."""
    out: dict = {}
    for kind in [k for k in KINDS if k in (kinds or [])]:
        deadline = time.monotonic() + 90.0
        if kind == "temp":
            out[kind] = _remove_files(_temp_root(), _old(TEMP_OLDER_THAN_S), deadline, cancelled)
        elif kind == "recycle_bin":
            out[kind] = _empty_recycle_bin()
        elif kind == "installers":
            out[kind] = _installers_to_recycle_bin(deadline, cancelled)
        elif kind == "browser_cache":
            total = {"freed": 0, "removed": 0, "skipped": 0, "left_open": []}
            for exe, dirs in _browser_cache_dirs().items():
                if _running(exe):
                    total["left_open"].append(exe.replace(".exe", ""))
                    continue
                for d in dirs:
                    got = _remove_files(d, None, deadline, cancelled)
                    for key in ("freed", "removed", "skipped"):
                        total[key] += got[key]
            out[kind] = total
        elif kind == "xiaoyan_cache":
            total = {"freed": 0, "removed": 0, "skipped": 0}
            for d in _own_cache_dirs():
                got = _remove_files(d, None, deadline, cancelled)
                for key in ("freed", "removed", "skipped"):
                    total[key] += got[key]
            for f in _old_updates():
                try:
                    size = f.stat().st_size
                    f.unlink()
                    total["freed"] += size
                    total["removed"] += 1
                except OSError:
                    total["skipped"] += 1
            out[kind] = total
    _LAST.clear()
    return out


def summary_of(kinds: list) -> str:
    """The confirmation's words: what will be cleaned and how much, from the last scan."""
    last = last_scan()
    by_kind = {p["kind"]: p for p in last.get("places") or []}
    parts = []
    for kind in [k for k in KINDS if k in (kinds or [])]:
        place = by_kind.get(kind)
        size = f" 約 {human(place['bytes'])}" if place else ""
        tail = {"recycle_bin": "（清空後找不回來）", "installers": "（移到資源回收筒，還能救回）",
                "temp": "（只刪一天以前的）", "browser_cache": "（登入、書籤、密碼不受影響）",
                "xiaoyan_cache": "（可以再做出來的檔案）"}.get(kind, "")
        parts.append(f"{NAMES[kind]}{size}{tail}")
    return "清理：" + "、".join(parts) if parts else "清理電腦空間"
