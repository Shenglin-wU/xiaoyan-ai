"""Find the video the owner means: 「昨天拍的那支」「下載資料夾最新的影片」「檔名有台南的」.

A person names a video by when it was made, where it sits or a word in its name - not
by its path. This walks the places videos live on a Windows PC (the user's own
folders, OneDrive's copies of them, 小言's uploads and its own output, any authorised
workspace, then other drives), bounded in time and depth, never into system or
secret locations (the same read blacklist every file tool uses), and ranks what it
finds. The top few are measured and drawn as one numbered contact sheet, so the
owner can point at 「第二支」 instead of reading paths.
"""

from __future__ import annotations

import os
import string
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable, Optional

VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm", ".wmv", ".mts", ".3gp"}
AUDIO_SUFFIXES = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma", ".opus"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp", ".gif"}
KINDS = {"video": VIDEO_SUFFIXES, "audio": AUDIO_SUFFIXES, "image": IMAGE_SUFFIXES}
_SKIP_DIRS = {"windows", "program files", "program files (x86)", "programdata", "appdata",
              "$recycle.bin", "system volume information", "node_modules", ".git", "__pycache__",
              ".venv", "site-packages", "recovery", "msocache", "perflogs"}
SCAN_SECONDS = 4.0
MAX_DEPTH = 5


@dataclass
class Found:
    path: Path
    modified: float
    size: int
    score: float = 0.0


def _user_folders() -> list[Path]:
    home = Path(os.path.expanduser("~"))
    names = ("Videos", "Desktop", "Downloads", "Pictures", "Documents", "Movies", "Music")
    from app.files import known_folders

    roots = [p for n in names if n in known_folders.NAMES for p in known_folders.all_places(n)]
    roots += [home / n for n in names]
    for one_drive in [Path(os.environ[k]) for k in ("OneDrive", "OneDriveConsumer") if os.environ.get(k)]:
        roots += [one_drive / n for n in names] + [one_drive / "圖片", one_drive / "桌面"]
    roots.append(home / "Pictures" / "Camera Roll")
    return roots


def _xiaoyan_folders() -> list[Path]:
    from app import paths

    roots = [paths.UPLOADS_PATH, paths.ARTIFACTS_PATH / "generated"]
    try:
        from app.db import database

        roots += [Path(r) for r in database.workspace_roots(None) or []]
    except Exception:  # noqa: BLE001 - no database is not a reason to find nothing
        pass
    return roots


def _other_drives() -> list[Path]:
    if os.name != "nt":
        return []
    home_drive = Path(os.path.expanduser("~")).drive.upper()
    found = []
    for letter in string.ascii_uppercase[2:]:
        root = Path(f"{letter}:\\")
        if f"{letter}:" != home_drive and root.exists():
            found.append(root)
    return found


def default_roots() -> list[Path]:
    seen, out = set(), []
    for root in _user_folders() + _xiaoyan_folders() + _other_drives():
        try:
            key = str(root.resolve()).lower()
        except OSError:
            continue
        if key not in seen and root.is_dir():
            seen.add(key)
            out.append(root)
    return out


def readable(path: Path) -> bool:
    """Anything a file tool may read (all but system and secret places), plus 小言's
    own uploads and output, which live under AppData and the general rule refuses."""
    from app.files import workspace_policy
    from app.tools.media import _resolve_within_allowed

    try:
        return workspace_policy.can_read(str(path)) or _resolve_within_allowed(Path(path)) is not None
    except Exception:  # noqa: BLE001
        return False


def scan(roots: Iterable[Path], *, deadline: float, max_depth: int = MAX_DEPTH,
         suffixes: Optional[set] = None) -> list[Found]:
    """Every file of the wanted kind under the roots, until the time budget runs out."""
    suffixes = suffixes or VIDEO_SUFFIXES
    out: list[Found] = []
    seen: set[str] = set()
    stack = [(Path(r), 0) for r in roots]
    while stack and time.monotonic() < deadline:
        folder, depth = stack.pop(0)
        if not readable(folder):
            continue
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    if depth < max_depth and not name.startswith(".") and name.lower() not in _SKIP_DIRS:
                        stack.append((Path(entry.path), depth + 1))
                    continue
                if Path(name).suffix.lower() not in suffixes:
                    continue
                key = entry.path.lower()
                if key in seen:
                    continue
                seen.add(key)
                st = entry.stat()
                if st.st_size < (50_000 if suffixes is VIDEO_SUFFIXES else 2_000):  # stubs
                    continue
                out.append(Found(Path(entry.path), st.st_mtime, st.st_size))
            except OSError:
                continue
    return out


def _day_window(on_date: str = "", within_days: Optional[int] = None) -> tuple[Optional[float], Optional[float]]:
    if on_date:
        try:
            day = date.fromisoformat(on_date[:10])
        except ValueError:
            return None, None
        start = datetime.combine(day, datetime.min.time()).timestamp()
        return start, start + 86_400
    if within_days:
        return time.time() - float(within_days) * 86_400, None
    return None, None


def find(*, query: str = "", on_date: str = "", within_days: Optional[int] = None,
         folders: Optional[list[str]] = None, limit: int = 6, kind: str = "video") -> dict:
    """Ranked candidates: the more of the query's words a path holds, the higher; then
    the newest. Dates narrow by when the file was last written (a copy from a phone
    keeps the day it was copied).

    Every word used to be required, so 「台南 安平老街」 for two videos - one called
    台南旅遊, one 安平老街 - found nothing and took three searches."""
    roots = [Path(f) for f in folders or [] if f] or default_roots()
    started = time.monotonic()
    found = scan(roots, deadline=started + SCAN_SECONDS, suffixes=KINDS.get(kind, VIDEO_SUFFIXES))
    timed_out = time.monotonic() - started >= SCAN_SECONDS
    words = [w for w in str(query or "").lower().replace("，", " ").replace(",", " ").split() if w]
    lo, hi = _day_window(on_date, within_days)
    hits = []
    for f in found:
        text = str(f.path).lower()
        matched = sum(1 for w in words if w in text)
        if words and not matched:
            continue
        if lo is not None and f.modified < lo:
            continue
        if hi is not None and f.modified >= hi:
            continue
        f.score = matched * 1e10 + f.modified
        hits.append(f)
    hits.sort(key=lambda f: f.score, reverse=True)
    return {"candidates": hits[:max(1, min(int(limit or 6), 12))], "total": len(hits),
            "scanned": len(found), "timed_out": timed_out,
            "roots": [str(r) for r in roots]}


def finder(kinds: tuple = ("image", "video"), folders: Optional[list[str]] = None):
    """A lookup for the owner's own pictures and videos by words (「台南 牛肉湯」): the
    folders are walked once (bounded, like find), then every query is matched against
    that one listing - a storyboard with five cut-aways does not walk the disk five
    times. A file must hold at least half of the query's words in its path."""
    listing: list[Found] = []
    walked = False

    def lookup(query: str) -> Optional[Path]:
        nonlocal listing, walked
        words = [w for w in str(query or "").lower().replace("，", " ").replace(",", " ").split() if w]
        if not words:
            return None
        if not walked:
            suffixes = set().union(*(KINDS.get(k, set()) for k in kinds))
            roots = [Path(f) for f in folders or [] if f] or default_roots()
            listing = scan(roots, deadline=time.monotonic() + SCAN_SECONDS, suffixes=suffixes)
            walked = True
        need = max(1, (len(words) + 1) // 2)
        best, best_key = None, None
        for f in listing:
            text = str(f.path).lower()
            matched = sum(1 for w in words if w in text)
            if matched < need:
                continue
            key = (matched, f.modified)
            if best_key is None or key > best_key:
                best, best_key = f.path, key
        return best

    return lookup


def thumbnail(path: Path, *, at: float = 1.0, width: int = 320):
    """One frame (PIL image) about `at` seconds in, or None."""
    import av

    try:
        with av.open(str(path)) as box:
            video = next(s for s in box.streams if s.type == "video")
            if at > 0 and box.duration:
                box.seek(int(min(at, float(box.duration) / 1_000_000 / 2) * 1_000_000))
            for frame in box.decode(video):
                img = frame.to_image()
                img.thumbnail((width, width * 2))
                return img
    except Exception:  # noqa: BLE001 - an unreadable file just has no picture
        return None
    return None


def contact_sheet(rows: list[dict], out_path: Path) -> Optional[Path]:
    """The candidates side by side, numbered, so 「第二支」 is easy to say."""
    from PIL import Image, ImageDraw

    from app.media.video_editor import _font

    if not rows:
        return None
    cell_w, cell_h, label_h, cols = 320, 180, 54, 3
    n = len(rows)
    sheet = Image.new("RGB", (cell_w * min(cols, n), (cell_h + label_h) * ((n + cols - 1) // cols)),
                      (24, 24, 28))
    draw = ImageDraw.Draw(sheet)
    small, big = _font(15), _font(26)
    for i, row in enumerate(rows):
        x, y = (i % cols) * cell_w, (i // cols) * (cell_h + label_h)
        thumb = thumbnail(Path(row["path"]))
        if thumb is not None:
            thumb.thumbnail((cell_w - 8, cell_h - 8))
            sheet.paste(thumb, (x + (cell_w - thumb.width) // 2, y + (cell_h - thumb.height) // 2))
        draw.text((x + 8, y + 6), str(i + 1), font=big, fill=(255, 255, 255),
                  stroke_width=3, stroke_fill=(0, 0, 0))
        name = row["name"] if len(row["name"]) <= 22 else row["name"][:21] + "…"
        meta = row.get("when", "") + (f"　{row['length']}" if row.get("length") else "")
        draw.text((x + 8, y + cell_h + 4), name, font=small, fill=(235, 235, 235))
        draw.text((x + 8, y + cell_h + 26), meta, font=small, fill=(160, 170, 185))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return out_path
