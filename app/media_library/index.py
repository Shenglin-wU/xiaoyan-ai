"""Indexing the approved folders, read-only (M5).

DATA_ROOT/media_library/library.sqlite:
  files  one row per file seen in an approved folder: path, folder, name, kind
         (image/video), format, size, modified time, content hash (whole file for
         pictures, start+end+size for videos - "quick"), a picture's 64-bit difference
         hash (to find near copies), width, height, orientation (EXIF rotation applied),
         duration (video), thumbnail, status (ok / unreadable / inaccessible / missing)
  usage  which account used which file, when, for which post, and what happened
         (selected / approved / published / skipped)

Thumbnails go to DATA_ROOT/media_library/thumbs (320 px JPEG). The original file is only
ever opened for reading.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from app import paths

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic", ".heif")
VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm")
MAX_DEPTH = 2
MAX_FILES = 3000
THUMB_PX = 320
QUICK_BYTES = 4 * 1024 * 1024
_LOCK = threading.RLock()
_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  path TEXT PRIMARY KEY, folder TEXT, name TEXT, kind TEXT, format TEXT, size INTEGER, mtime REAL,
  hash TEXT, hash_kind TEXT, dhash TEXT, width INTEGER, height INTEGER, orientation TEXT, duration REAL,
  thumb TEXT, status TEXT, error TEXT, indexed_at REAL, missing_since REAL);
CREATE TABLE IF NOT EXISTS usage (
  id INTEGER PRIMARY KEY AUTOINCREMENT, assignment_id INTEGER, path TEXT, hash TEXT, event TEXT,
  draft_id TEXT, slot TEXT, at REAL, note TEXT);
CREATE INDEX IF NOT EXISTS usage_acct ON usage(assignment_id, path);
"""
STATUS_ZH = {"ok": "可以用", "unreadable": "檔案讀不出來（可能損壞或格式不支援）", "inaccessible": "沒有權限讀取",
             "missing": "檔案不見了（被移走或刪除）"}


def root() -> Path:
    return Path(paths.DATA_ROOT) / "media_library"


def thumbs_dir() -> Path:
    return root() / "thumbs"


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    root().mkdir(parents=True, exist_ok=True)
    with _LOCK:
        con = sqlite3.connect(str(root() / "library.sqlite"), timeout=10)
        con.row_factory = sqlite3.Row
        try:
            con.executescript(_SCHEMA)
            yield con
            con.commit()
        finally:
            con.close()


def kind_of(path: str) -> str:
    ext = Path(path).suffix.lower()
    return "image" if ext in IMAGE_EXTS else "video" if ext in VIDEO_EXTS else ""


def _norm_folder(folder: str) -> str:
    try:
        return str(Path(folder).resolve())
    except OSError:
        return str(folder)


def _walk(folder: str) -> list[Path]:
    base = Path(folder)
    out: list[Path] = []
    stack = [(base, 0)]
    while stack and len(out) < MAX_FILES:
        d, depth = stack.pop()
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for p in entries:
            try:
                if p.is_dir() and depth < MAX_DEPTH and not p.name.startswith("."):
                    stack.append((p, depth + 1))
                elif p.is_file() and kind_of(str(p)):
                    out.append(p)
            except OSError:
                continue
    return out


def _hash(p: Path, kind: str, size: int) -> tuple[str, str]:
    h = hashlib.sha1()
    with open(p, "rb") as f:                                   # read only
        if kind == "image" and size <= 50 * 1024 * 1024:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
            return h.hexdigest(), "full"
        h.update(str(size).encode())
        h.update(f.read(QUICK_BYTES))
        if size > QUICK_BYTES * 2:
            f.seek(size - QUICK_BYTES)
            h.update(f.read(QUICK_BYTES))
        return h.hexdigest(), "quick"


def _orientation(w: int, h: int) -> str:
    if not w or not h:
        return ""
    r = w / h
    return "square" if 0.9 <= r <= 1.1 else "landscape" if r > 1.1 else "portrait"


def _image_facts(p: Path, thumb: Path) -> dict[str, Any]:
    from PIL import Image, ImageOps

    with Image.open(p) as im:                                  # read only
        fmt = (im.format or "").lower()
        w, h = im.size
        try:
            if im.getexif().get(274) in (5, 6, 7, 8):          # rotated by EXIF: as people see it
                w, h = h, w
        except Exception:  # noqa: BLE001
            pass
        small = ImageOps.exif_transpose(im.copy())
        gray = small.convert("L").resize((9, 8))
        px = list(gray.getdata())
        bits = "".join("1" if px[r * 9 + c] > px[r * 9 + c + 1] else "0" for r in range(8) for c in range(8))
        dhash = f"{int(bits, 2):016x}"
        if not thumb.exists():
            small = small.convert("RGB")
            small.thumbnail((THUMB_PX, THUMB_PX))
            small.save(thumb, "JPEG", quality=80)
    return {"format": fmt, "width": w, "height": h, "dhash": dhash, "duration": None}


def _video_facts(p: Path, thumb: Path) -> dict[str, Any]:
    import av

    with av.open(str(p)) as c:                                 # read only
        stream = c.streams.video[0] if c.streams.video else None
        if stream is None:
            raise ValueError("no video stream")
        w, h = int(stream.codec_context.width or 0), int(stream.codec_context.height or 0)
        rotate = str((stream.metadata or {}).get("rotate") or "")
        if rotate in ("90", "270", "-90"):
            w, h = h, w
        duration = float(c.duration) / 1e6 if c.duration else (float(stream.duration * stream.time_base)
                                                                if stream.duration else None)
        if not thumb.exists():
            for frame in c.decode(video=0):
                img = frame.to_image()
                img.thumbnail((THUMB_PX, THUMB_PX))
                img.convert("RGB").save(thumb, "JPEG", quality=80)
                break
        fmt = (c.format.name or "").split(",")[0]
    return {"format": fmt, "width": w, "height": h, "dhash": "", "duration": round(duration, 2) if duration else None}


def scan(folders: list[str]) -> dict[str, Any]:
    """Index the approved folders: new and changed files are read, files gone are marked."""
    thumbs_dir().mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    stats = {"files": 0, "new": 0, "changed": 0, "missing": 0, "problems": 0, "folders_missing": []}
    norm = [_norm_folder(f) for f in folders]
    for folder in norm:
        if not Path(folder).is_dir():
            stats["folders_missing"].append(folder)
            continue
        for p in _walk(folder):
            path = str(p)
            seen.add(path)
            stats["files"] += 1
            try:
                st = p.stat()
            except OSError as exc:
                _put(path, folder, status="inaccessible", error=type(exc).__name__)
                stats["problems"] += 1
                continue
            with connect() as con:
                row = con.execute("SELECT size, mtime, status FROM files WHERE path=?", (path,)).fetchone()
            if row and row["size"] == st.st_size and abs(float(row["mtime"] or 0) - st.st_mtime) < 1 and row["status"] == "ok":
                with connect() as con:
                    con.execute("UPDATE files SET missing_since=NULL WHERE path=?", (path,))
                continue
            stats["new" if not row else "changed"] += 1
            kind = kind_of(path)
            try:
                digest, hash_kind = _hash(p, kind, st.st_size)
                thumb = thumbs_dir() / f"{digest}.jpg"
                facts = _image_facts(p, thumb) if kind == "image" else _video_facts(p, thumb)
                _put(path, folder, kind=kind, size=st.st_size, mtime=st.st_mtime, hash=digest, hash_kind=hash_kind,
                     orientation=_orientation(facts["width"], facts["height"]),
                     thumb=str(thumb) if thumb.exists() else "", status="ok", error="", **facts)
            except PermissionError as exc:
                _put(path, folder, kind=kind, size=st.st_size, mtime=st.st_mtime, status="inaccessible", error=type(exc).__name__)
                stats["problems"] += 1
            except Exception as exc:  # noqa: BLE001 - a damaged or unsupported file is reported, not fatal
                _put(path, folder, kind=kind, size=st.st_size, mtime=st.st_mtime, status="unreadable",
                     error=f"{type(exc).__name__}: {str(exc)[:80]}")
                stats["problems"] += 1
    with connect() as con:
        for r in con.execute("SELECT path, folder FROM files WHERE missing_since IS NULL").fetchall():
            if r["folder"] in norm and r["path"] not in seen:
                con.execute("UPDATE files SET status='missing', missing_since=? WHERE path=?", (time.time(), r["path"]))
                stats["missing"] += 1
    return stats


def _put(path: str, folder: str, **values: Any) -> None:
    cols = ["path", "folder", "name", "kind", "format", "size", "mtime", "hash", "hash_kind", "dhash", "width",
            "height", "orientation", "duration", "thumb", "status", "error", "indexed_at", "missing_since"]
    data = {"path": path, "folder": folder, "name": Path(path).name, "kind": kind_of(path), "indexed_at": time.time(),
            "missing_since": None, **values}
    with connect() as con:
        con.execute(f"INSERT OR REPLACE INTO files ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                    [data.get(c) for c in cols])


def files(folders: list[str], *, status: Optional[str] = None) -> list[dict[str, Any]]:
    norm = [_norm_folder(f) for f in folders]
    if not norm:
        return []
    with connect() as con:
        rows = con.execute(f"SELECT * FROM files WHERE folder IN ({','.join('?' * len(norm))}) ORDER BY folder, name",
                           norm).fetchall()
    out = [dict(r) for r in rows]
    for r in out:
        r["status_zh"] = STATUS_ZH.get(r.get("status") or "", r.get("status"))
    return [r for r in out if status is None or r["status"] == status]


def get(path: str) -> Optional[dict[str, Any]]:
    with connect() as con:
        row = con.execute("SELECT * FROM files WHERE path=?", (str(path),)).fetchone()
    return dict(row) if row else None


def still_the_same(path: str) -> tuple[bool, str]:
    """Is the file the one that was indexed (there, readable, unchanged)?"""
    row = get(path)
    p = Path(path)
    if not row:
        return False, "這個檔案不在素材索引裡"
    if not p.exists():
        return False, "檔案不見了（被移走或刪除）"
    try:
        st = p.stat()
    except OSError:
        return False, "沒有權限讀取這個檔案"
    if st.st_size != row["size"] or abs(st.st_mtime - float(row["mtime"] or 0)) >= 1:
        return False, "檔案在選好之後被改過了"
    return True, ""


def _hamming(a: str, b: str) -> int:
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except ValueError:
        return 64


def duplicates(folders: list[str], *, near: int = 4) -> list[dict[str, Any]]:
    """Groups of copies: the same content (hash), or pictures that look the same (dhash
    within `near` bits - a resized or re-saved copy)."""
    rows = files(folders, status="ok")
    groups: list[dict[str, Any]] = []
    by_hash: dict[str, list[dict]] = {}
    for r in rows:
        by_hash.setdefault(r["hash"], []).append(r)
    placed: set[str] = set()
    for h, rs in by_hash.items():
        if len(rs) > 1:
            groups.append({"kind": "exact", "kind_zh": "內容完全一樣", "files": [r["path"] for r in rs]})
            placed.update(r["path"] for r in rs[1:])
    pics = [r for r in rows if r["kind"] == "image" and r.get("dhash") and r["path"] not in placed]
    used: set[str] = set()
    for i, a in enumerate(pics):
        if a["path"] in used:
            continue
        twins = [b for b in pics[i + 1:] if b["path"] not in used and b["hash"] != a["hash"]
                 and _hamming(a["dhash"], b["dhash"]) <= near]
        if twins:
            groups.append({"kind": "similar", "kind_zh": "看起來幾乎一樣（可能是縮圖或另存的副本）",
                           "files": [a["path"]] + [b["path"] for b in twins]})
            used.update([a["path"]] + [b["path"] for b in twins])
    return groups


def duplicate_of(path: str, folders: list[str]) -> list[str]:
    for g in duplicates(folders):
        if path in g["files"]:
            return [p for p in g["files"] if p != path]
    return []


# ── usage per account ────────────────────────────────────────────────────────────
def record_use(assignment_id: int, path: str, event: str, *, draft_id: str = "", slot: str = "", note: str = "") -> None:
    row = get(path)
    with connect() as con:
        con.execute("INSERT INTO usage (assignment_id, path, hash, event, draft_id, slot, at, note) VALUES (?,?,?,?,?,?,?,?)",
                    (int(assignment_id), str(path), (row or {}).get("hash") or "", event, draft_id, slot, time.time(),
                     note[:200]))


def history(assignment_id: int, *, limit: int = 100) -> list[dict[str, Any]]:
    with connect() as con:
        rows = con.execute("SELECT * FROM usage WHERE assignment_id=? ORDER BY id DESC LIMIT ?",
                           (int(assignment_id), limit)).fetchall()
    return [dict(r) for r in rows]


def uses(assignment_id: int) -> dict[str, dict[str, Any]]:
    """path -> {published, approved, last_slot} for this account (by content, so a copy
    of a used picture counts as used)."""
    out: dict[str, dict[str, Any]] = {}
    with connect() as con:
        rows = con.execute("SELECT path, hash, event, slot FROM usage WHERE assignment_id=?", (int(assignment_id),)).fetchall()
    for r in rows:
        for key in (r["path"], "hash:" + (r["hash"] or "")):
            e = out.setdefault(key, {"published": 0, "approved": 0, "last_slot": ""})
            if r["event"] in ("published", "approved"):
                e[r["event"]] += 1
            if r["event"] == "published" and (r["slot"] or "") > e["last_slot"]:
                e["last_slot"] = r["slot"] or ""
    return out


def forget_all() -> None:
    import shutil

    try:
        shutil.rmtree(root(), ignore_errors=True)
    except Exception:  # noqa: BLE001
        pass

