"""Blacklist-aware folder listing + search for the file_browse skill.

Reads are bounded by `safety.is_read_blocked` PER NODE: a blocked child is never
listed (its name is not even disclosed), and a recursive search never descends into
a blocked directory. Pure helpers; the skill calls them after the safety gate and
renders the COMPLETE result itself (no model summary).
"""

from __future__ import annotations

import os
import re
import stat as _stat
from pathlib import Path
from typing import Optional

MAX_LIST = 1000
MAX_SEARCH = 300

# A path written in a sentence: the one reader (files/path_text.py).
from app.files import path_text  # noqa: E402

_PATH_RE = path_text.PATH_RE

# Known-location words -> a folder under the user's home.
_LOC_KEYWORDS = (
    (("桌面", "desktop"), "Desktop"),
    (("下載", "downloads"), "Downloads"),
    (("文件", "我的文件", "documents"), "Documents"),
    (("圖片", "相片", "照片", "pictures"), "Pictures"),
)
# The user's HOME / user folder (C:\Users\<user>). Checked AFTER the specific
# location words so 「我的文件夾」still resolves to Documents, not home. Bare
# 「資料夾」is intentionally NOT a home cue (too ambiguous -> stays unresolved).
_HOME_WORDS_CJK = ("使用者資料夾", "使用者目錄", "使用者家目錄", "使用者主目錄",
                   "我的資料夾", "我的使用者資料夾", "家目錄", "主目錄",
                   "個人資料夾", "個人目錄")
# English home terms, word-boundary matched so "homepage"/"homework" never match.
_HOME_WORDS_EN = re.compile(
    r"\b(user folder|home folder|home directory|home dir|home)\b", re.IGNORECASE)

# Windows hidden/system attribute bits (st_file_attributes); absent on POSIX.
_FILE_ATTRIBUTE_HIDDEN = getattr(_stat, "FILE_ATTRIBUTE_HIDDEN", 0x2)
_FILE_ATTRIBUTE_SYSTEM = getattr(_stat, "FILE_ATTRIBUTE_SYSTEM", 0x4)


def _named_child(base: Path, text: str) -> str:
    """A folder the user named inside a known location. 「列出下載資料夾裡 photos-0912
    資料夾的檔案」 means that folder; it listed all 251 items of Downloads instead."""
    try:
        children = [c for c in base.iterdir() if c.is_dir()]
    except OSError:
        return str(base)
    low = text.lower()
    best = None
    for child in children:
        name = child.name.lower()
        if len(name) < 2 or name not in low:
            continue
        # A short everyday word (a desktop folder called 檔案 or 照片) counts only
        # when the user calls it a folder; otherwise 「列出桌面的檔案」 would descend.
        # A name in quotes is a name too: 「列出我桌面「剪影片」資料夾裡有哪些影片」 listed the
        # whole Desktop (installed app, 2026-10-21) - the quote stood between the name
        # and 資料夾.
        if len(name) < 4 and not (
                re.search(re.escape(name) + r"[」』\"”'’]?\s*(資料夾|目錄|folder)", low)
                or re.search(r"[「『\"“'‘]" + re.escape(name) + r"[」』\"”'’]", low)):
            continue
        if best is None or len(name) > len(best.name):
            best = child
    return str(best) if best else str(base)


def resolve_location(text: str) -> Optional[str]:
    """Resolve the folder the user named: an explicit drive/UNC path, a known
    location word (桌面/下載/文件/圖片), the user's home/user folder
    (使用者資料夾/我的資料夾/家目錄/個人資料夾/user folder/home), or a bare drive
    (D槽 / D:). None if none."""
    t = text or ""
    m = _PATH_RE.search(t)
    if m:
        return path_text.trimmed(m.group(1)).rstrip("\\/ ")
    low = t.lower()
    for words, sub in _LOC_KEYWORDS:
        if any(w in t or w in low for w in words):
            from app.files import known_folders

            return _named_child(known_folders.real(sub), t)
    if any(w in t for w in _HOME_WORDS_CJK) or _HOME_WORDS_EN.search(t):
        return str(Path.home())
    dm = re.search(r"(?<![A-Za-z])([A-Za-z])\s*[:槽]", t)
    if dm:
        return dm.group(1).upper() + ":\\"
    return None


def friendly_label(path: str) -> str:
    """A human name for a location (reverse of resolve_location): a known folder
    (您的桌面 / 下載 / 文件 / 圖片 / 使用者資料夾) or a drive root (D 槽) reads as plain
    words; an unfamiliar path is shown as the path itself in 「」 (so the listing says
    『您的桌面有 52 個項目』, not a cold C:\\Users\\... path). Never raises."""
    try:
        p = Path(path)
        home = Path.home()
        from app.files import known_folders

        labels = {"Desktop": "您的桌面", "Downloads": "您的下載資料夾",
                  "Documents": "您的文件資料夾", "Pictures": "您的圖片資料夾"}
        if known_folders.name_of(p) in labels:
            return labels[known_folders.name_of(p)]
        known = {
            home / "Desktop": "您的桌面",
            home / "Downloads": "您的下載資料夾",
            home / "Documents": "您的文件資料夾",
            home / "Pictures": "您的圖片資料夾",
            home: "您的使用者資料夾",
        }
        for target, label in known.items():
            if p == target:
                return label
        s = str(p)
        if re.fullmatch(r"[A-Za-z]:[\\/]?", s):   # a bare drive root -> 「D 槽」
            return f"{s[0].upper()} 槽"
        return f"「{s}」"
    except Exception:  # noqa: BLE001
        return f"「{path}」"


def _is_hidden_entry(p: Path) -> bool:
    """A dot-prefixed (.vscode/.config/.ssh) or Windows hidden/system entry — the
    settings/noise an ordinary user does not mean by 「列出有什麼」, and which the
    general loop leaked. Filtered from listings so the names are never disclosed."""
    if p.name.startswith("."):
        return True
    try:
        attrs = p.stat(follow_symlinks=False).st_file_attributes  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        return False  # POSIX / unreadable: only the dot rule applies
    return bool(attrs & (_FILE_ATTRIBUTE_HIDDEN | _FILE_ATTRIBUTE_SYSTEM))


def _entry(p: Path) -> dict:
    return {"name": p.name, "path": str(p), "is_dir": p.is_dir()}


def list_folder(path: str, *, max_entries: int = MAX_LIST) -> dict:
    """Single-level listing with per-node blacklist filtering (a blocked child is
    omitted, its name not disclosed)."""
    from app.agent import safety

    if safety.is_read_blocked(path):
        return {"ok": False, "error": "blocked"}
    p = Path(path)
    if not p.exists():
        return {"ok": False, "error": "not_found"}
    if not p.is_dir():
        return {"ok": False, "error": "not_a_directory"}
    items: list[dict] = []
    hidden_blocked = 0
    try:
        for child in sorted(p.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower())):
            if safety.is_read_blocked(str(child)) or _is_hidden_entry(child):
                hidden_blocked += 1
                continue
            items.append(_entry(child))
            if len(items) >= max_entries:
                break
    except PermissionError:
        return {"ok": False, "error": "permission_denied"}
    return {"ok": True, "path": str(p), "items": items, "count": len(items),
            "hidden_blocked": hidden_blocked, "mode": "list"}


# How long a name search may walk. Enough for everything near the folder asked about;
# a Desktop that holds whole code projects is not walked to its end.
SEARCH_BUDGET_S = 6.0
# Trees a program put there. Nothing the owner means by a file name lives in them.
_PROGRAM_TREES = frozenset({"node_modules", "__pycache__", "site-packages", "venv", "env",
                            "$recycle.bin", "dist-packages"})


def search_folder(root: str, query: str, *, max_results: int = MAX_SEARCH,
                  extension: str = "", max_depth: int | None = None,
                  budget_s: float | None = SEARCH_BUDGET_S, include_dirs: bool = False,
                  nearest_only: bool = False) -> dict:
    """Recursive name search that PRUNES blocked directories during the walk (never
    descends into them) and skips blocked hits — so no name under a blacklisted dir
    (AppData, secrets, …) is ever returned.

    ``extension`` matches the file's SUFFIX instead of any part of its name. Asking
    for PDFs on a desktop that holds source trees returned PdfImagePlugin.py,
    PdfParser.py and pdfdoc.py — Python files whose names merely contain "pdf".
    A file type is a suffix, so it is matched as one; the token is a prefix of it,
    which keeps xls/xlsx and doc/docx working from one word.

    ``max_depth`` bounds how far below the folder the walk goes. Unbounded, a search
    of the desktop descended into every project's site-packages and took 53 seconds
    to return 300 mostly-irrelevant hits.

    Nearest first, and never longer than ``budget_s``: 「打開桌面的報價單」 with the file
    lying on the Desktop took three minutes on a Desktop that also holds code projects
    (2026-11-11) - the walk went down the first deep tree before it looked at the
    folder it was asked about. The folder itself is read first, then one level down,
    and so on; when the time is up what was found so far is the answer
    (``timed_out``). Program trees (node_modules, site-packages…) are not gone into.
    ``include_dirs`` also returns folders whose name matches. ``nearest_only`` stops one
    level below the first match: to OPEN something by name, the matches near the top are
    the ones meant, and the rest of the tree need not be walked to know it.
    """
    import time
    from collections import deque

    from app.agent import safety

    if safety.is_read_blocked(root):
        return {"ok": False, "error": "blocked"}
    base = Path(root)
    if not base.exists() or not base.is_dir():
        return {"ok": False, "error": "not_found"}
    q = (query or "").strip().lower()
    if not q:
        return {"ok": False, "error": "empty_query"}
    ext = (extension or "").strip().lower().lstrip(".")
    deadline = time.monotonic() + budget_s if budget_s else None
    hits: list[dict] = []

    def done(*, truncated: bool, timed_out: bool = False) -> dict:
        return {"ok": True, "root": str(base), "query": query, "items": hits, "count": len(hits),
                "truncated": truncated, "timed_out": timed_out, "mode": "search"}

    def stopped() -> bool:
        try:
            from app.agent import cancellation

            return bool(cancellation.active_cancelled())
        except Exception:  # noqa: BLE001 - a search must not fail over the stop check
            return False

    def out_of_time() -> bool:
        return (deadline is not None and time.monotonic() > deadline) or stopped()

    def is_the_name(name: str) -> bool:
        """The whole name, with or without its file type: 「報價單」 is 報價單.xlsx and the
        folder 報價單, not 報價單舊版備份."""
        lowered = name.lower()
        return lowered == q or Path(lowered).stem == q

    queue: deque[tuple[str, int]] = deque([(str(base), 0)])
    # How deep the first match lay, and the first match that IS the name. To open
    # something by name the walk may stop early - one level below the name itself, but
    # two below a name that merely holds the words: 「報價單舊版備份」 on the Desktop must
    # not hide 客戶\A公司\報價單.xlsx (review, 2026-11-11).
    found_at: int | None = None
    exact_at: int | None = None
    while queue:
        if out_of_time():
            return done(truncated=True, timed_out=True)
        folder, depth = queue.popleft()
        if nearest_only and ((exact_at is not None and depth > exact_at + 1)
                             or (found_at is not None and depth > found_at + 2)):
            return done(truncated=False)       # the ones near the top are the ones meant
        # The blocked-place check costs ~4 ms (it resolves the path). It is made for
        # every folder gone INTO and every hit returned - not for every entry looked at:
        # a folder of 3,000 photos used up the whole time and the file beside it was
        # never reached (review, 2026-11-11).
        if safety.is_read_blocked(folder):
            continue
        try:
            with os.scandir(folder) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            continue
        deeper: list[str] = []
        for seen, entry in enumerate(entries):
            if seen % 400 == 399 and out_of_time():
                return done(truncated=True, timed_out=True)
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if _hidden(entry):
                continue
            if is_dir:
                if entry.name.lower() not in _PROGRAM_TREES and (max_depth is None or depth < max_depth):
                    deeper.append(entry.path)
                if not include_dirs or ext or q not in entry.name.lower():
                    continue
            else:
                suffix = Path(entry.name).suffix
                if not ((suffix.lower().lstrip(".").startswith(ext) and suffix != "") if ext
                        else (q in entry.name.lower())):
                    continue
            if safety.is_read_blocked(entry.path):
                continue
            hits.append({"name": entry.name, "path": entry.path, "is_dir": is_dir})
            if found_at is None:
                found_at = depth
            if exact_at is None and is_the_name(entry.name):
                exact_at = depth
            if len(hits) >= max_results:
                return done(truncated=True)
        queue.extend((path, depth + 1) for path in deeper)
    return done(truncated=False)


def _hidden(entry: os.DirEntry) -> bool:
    """`_is_hidden_entry` for a directory entry, without another trip to the disk."""
    if entry.name.startswith("."):
        return True
    try:
        attrs = entry.stat(follow_symlinks=False).st_file_attributes  # type: ignore[attr-defined]
    except (OSError, AttributeError):
        return False
    return bool(attrs & (_FILE_ATTRIBUTE_HIDDEN | _FILE_ATTRIBUTE_SYSTEM))
