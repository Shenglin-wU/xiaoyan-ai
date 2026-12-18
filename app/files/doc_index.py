"""A local index of the owner's own documents, so a question can be answered from them.

「我的租約什麼時候到期？」 had only file_search_text, which reads every file again on
each ask, ranks nothing, and needs the exact words the document uses. A folder the owner
names is read once into passages (Word, Excel, PDF page by page, CSV, text) kept in a
SQLite file under the data root; a file is read again only when it changed, and a file
that is gone is dropped. A question is matched against the passages with the words the
model gives (the question's own words plus the words a document would use), ranked by
how many of them a passage holds and how rare each one is, and the best passages go back
with their file and page. Offline: nothing leaves the computer, no new package.
"""

from __future__ import annotations

import math
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.files.doc_index")

_OLD_FORMATS = (".doc", ".rtf", ".xls", ".ppt", ".pps")       # document_reader.LEGACY_SUFFIXES
SUFFIXES = (".txt", ".md", ".csv", ".log", ".json", ".html", ".htm", ".docx", ".xlsx", ".pdf",
            ".pptx", ".odt", ".ods", ".odp")
MAX_FILE_BYTES = 30 * 1024 * 1024
# A walk looks at this many files at most; the TIME budget bounds the reading, and an
# unchanged file costs one stat, so a run cut short continues where it stopped.
MAX_FILES = 20000
CHUNK_CHARS = 500
OVERLAP_CHARS = 80
_SEARCH_ROWS = 20000
# One refresh of a folder at a time; nothing else waits for it. A process-wide lock held
# for a whole refresh (up to 4 minutes) stalled every other conversation's turn, which
# reads the folder list (review, 2026-10-21). SQLite in WAL mode does the rest.
_REFRESHING: dict[str, threading.Lock] = {}
_REFRESHING_GUARD = threading.Lock()


def _db_path() -> Path:
    return paths.DATA_ROOT / "doc_index" / "index.db"


def _connect() -> sqlite3.Connection:
    p = _db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, folder TEXT, mtime REAL,"
                " size INTEGER, chunks INTEGER, status TEXT, indexed_at REAL)")
    con.execute("CREATE TABLE IF NOT EXISTS chunks (id INTEGER PRIMARY KEY, path TEXT, part TEXT,"
                " text TEXT)")
    con.execute("CREATE INDEX IF NOT EXISTS chunks_path ON chunks(path)")
    con.execute("CREATE TABLE IF NOT EXISTS folders (folder TEXT PRIMARY KEY, refreshed_at REAL,"
                " files INTEGER)")
    return con


def _norm(folder: str) -> str:
    """A folder as it is on disk: resolve() gives Windows' own spelling of an existing
    path, so 「d:/家裡」 and 「D:/家裡」 are one folder and its files are stored once."""
    p = Path(str(folder or ""))
    try:
        return str(p.resolve())
    except OSError:
        return os.path.abspath(str(p))


def _prefix(folder: str) -> str:
    return folder.rstrip("\\/") + os.sep


def _under(path: str, folder: str) -> bool:
    return os.path.normcase(path).startswith(os.path.normcase(_prefix(folder)))


def _scope(folder: str) -> tuple[str, list]:
    """SQL limiting rows to files inside `folder` (nested folders share their files)."""
    return ("instr(path, ?) = 1", [_prefix(folder)]) if folder else ("1 = 1", [])


def _folder_lock(key: str) -> threading.Lock:
    with _REFRESHING_GUARD:
        return _REFRESHING.setdefault(os.path.normcase(key), threading.Lock())


# --- reading a file into passages -----------------------------------------------------
def _split(text: str) -> list[str]:
    """Passages of about CHUNK_CHARS, broken at a line or sentence end when one is near,
    overlapping a little so an answer across a break is still in one passage."""
    text = "\n".join(line.strip() for line in str(text or "").splitlines() if line.strip())
    out: list[str] = []
    i = 0
    while i < len(text):
        end = min(len(text), i + CHUNK_CHARS)
        if end < len(text):
            window = text[i + CHUNK_CHARS // 2:end]
            cut = max(window.rfind("\n"), window.rfind("。"), window.rfind("."))
            if cut >= 0:
                end = i + CHUNK_CHARS // 2 + cut + 1
        piece = text[i:end].strip()
        if piece:
            out.append(piece)
        if end >= len(text):
            break
        i = max(end - OVERLAP_CHARS, i + 1)
    return out


def _pdf_pages(path: Path) -> list[tuple[str, str]] | None:
    try:
        import pypdf

        reader = pypdf.PdfReader(str(path))
        return [(f"第 {n} 頁", page.extract_text() or "") for n, page in enumerate(reader.pages, 1)]
    except Exception:  # noqa: BLE001 - a PDF that cannot be read is reported, not raised
        return None


def _parts(path: Path) -> list[tuple[str, str]] | None:
    """(where in the file, text) pieces, or None when the file cannot be read."""
    if path.suffix.lower() == ".pdf":
        return _pdf_pages(path)
    from app.files import document_reader

    op = document_reader.read_document(str(path), max_chars=400_000, max_rows=20_000, through_suite=False)
    if not op.ok:
        return None
    d = op.data
    if d.get("rows") is not None and not (d.get("text") or d.get("content")):
        # A sheet: each passage carries its header row, so 「金額」 is not a bare number.
        parts: list[tuple[str, str]] = []
        sheet, header, lines = "", "", []

        def flush() -> None:
            if lines:
                body = "\n".join(lines)
                parts.append((f"工作表 {sheet}" if sheet else "",
                              (header + "\n" + body) if header else body))

        for row in d.get("rows") or []:
            cells = [str(c) for c in (row if isinstance(row, (list, tuple)) else [row])]
            line = " | ".join(c for c in cells if c != "")
            if len(cells) == 1 and line.startswith("【工作表："):
                flush()
                sheet, header, lines = line.strip("【】").replace("工作表：", ""), "", []
                continue
            if not header:
                header = line
                continue
            lines.append(line)
            if sum(len(x) for x in lines) > CHUNK_CHARS:
                flush()
                lines = []
        flush()
        return parts
    return [("", str(d.get("text") or d.get("content") or ""))]


def _skip_dirs() -> set[str]:
    from app.files.service import _SEARCH_SKIP_DIRS

    return set(_SEARCH_SKIP_DIRS)


# --- keeping a folder's index up to date ---------------------------------------------
def _stopped() -> bool:
    try:
        from app.agent import cancellation

        return cancellation.active_cancelled()
    except Exception:  # noqa: BLE001 - no cancellation registry is no stop
        return False


def refresh(folder: str, *, budget_s: float = 240.0, progress: Callable[[str], None] | None = None,
            can_read: Callable[[str], bool] | None = None) -> dict:
    """Bring the index of `folder` up to date. Counts what was added / updated / dropped
    / left as it was / could not be read, and whether it stopped early (time ran out or
    the owner said 停) - a later run continues, unchanged files cost one stat each."""
    base = Path(folder)
    if not base.is_dir():
        return {"ok": False, "error": "not_found"}
    key = _norm(str(base))
    base = Path(key)
    deadline = time.monotonic() + budget_s
    stats = {"added": 0, "updated": 0, "removed": 0, "unchanged": 0, "unreadable": [],
             "too_large": [], "not_allowed": 0, "truncated": False, "files": 0,
             # .doc / .xls / .ppt are not indexed (seconds each through an office suite):
             # counted, so 「已建好索引」 is not said of files nobody opened.
             "old_format": []}
    skip = _skip_dirs()
    seen: set[str] = set()
    where, args = _scope(key)
    with _folder_lock(key):
        con = _connect()
        try:
            known = {row[0]: (row[1], row[2]) for row in
                     con.execute(f"SELECT path, mtime, size FROM files WHERE {where}", args)}
            for current, dirnames, filenames in os.walk(base):
                dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith(".")]
                for name in filenames:
                    p = Path(current) / name
                    if p.suffix.lower() in _OLD_FORMATS and not name.startswith("~$"):
                        if len(stats["old_format"]) < 200:
                            stats["old_format"].append(name)
                        continue
                    if p.suffix.lower() not in SUFFIXES or name.startswith("~$"):
                        continue
                    if stats["files"] >= MAX_FILES or time.monotonic() > deadline or _stopped():
                        stats["truncated"] = True
                        break
                    path = str(p)
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    if can_read and not can_read(path):
                        stats["not_allowed"] += 1
                        continue
                    stats["files"] += 1
                    seen.add(path)
                    if st.st_size > MAX_FILE_BYTES:
                        stats["too_large"].append(p.name)
                        continue
                    old = known.get(path)
                    if old and abs(float(old[0]) - st.st_mtime) < 1e-6 and int(old[1]) == st.st_size:
                        stats["unchanged"] += 1
                        continue
                    parts = _parts(p)
                    con.execute("DELETE FROM chunks WHERE path = ?", (path,))
                    if parts is None:
                        stats["unreadable"].append(p.name)
                        status, count = "unreadable", 0
                    else:
                        rows = [(path, part, piece) for part, text in parts for piece in _split(text)]
                        con.executemany("INSERT INTO chunks (path, part, text) VALUES (?, ?, ?)", rows)
                        status, count = ("empty" if not rows else "ok"), len(rows)
                    con.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (path, key, st.st_mtime, st.st_size, count, status, time.time()))
                    stats["updated" if old else "added"] += 1
                    if progress and (stats["added"] + stats["updated"]) % 10 == 0:
                        progress(f"已讀 {stats['added'] + stats['updated']} 個檔案")
                    con.commit()
                if stats["truncated"]:
                    break
            if not stats["truncated"]:
                # Only a full walk may say a file is gone.
                for path in set(known) - seen:
                    con.execute("DELETE FROM chunks WHERE path = ?", (path,))
                    con.execute("DELETE FROM files WHERE path = ?", (path,))
                    stats["removed"] += 1
            con.execute("INSERT OR REPLACE INTO folders VALUES (?, ?, ?)",
                        (key, time.time(), stats["files"]))
            con.commit()
        finally:
            con.close()
    stats["ok"] = True
    logger.info("doc index refreshed: %d files, +%d ~%d -%d, %d unreadable, truncated=%s",
                stats["files"], stats["added"], stats["updated"], stats["removed"],
                len(stats["unreadable"]), stats["truncated"])
    return stats


def refreshed_at(folder: str) -> float:
    con = _connect()
    try:
        row = con.execute("SELECT refreshed_at FROM folders WHERE folder = ?", (_norm(folder),)).fetchone()
        return float(row[0]) if row else 0.0
    finally:
        con.close()


def folders() -> list[dict]:
    con = _connect()
    try:
        return [{"folder": f, "refreshed_at": r, "files": n}
                for f, r, n in con.execute("SELECT folder, refreshed_at, files FROM folders")]
    finally:
        con.close()


def forget(folder: str) -> int:
    """Drop a folder's index; files that another indexed folder also holds stay.
    Returns how many files were forgotten."""
    key = _norm(folder)
    where, args = _scope(key)
    with _folder_lock(key):
        con = _connect()
        try:
            others = [f for (f,) in con.execute("SELECT folder FROM folders WHERE folder != ?", (key,))]
            gone = [p for (p,) in con.execute(f"SELECT path FROM files WHERE {where}", args)
                    if not any(_under(p, o) for o in others)]
            for path in gone:
                con.execute("DELETE FROM chunks WHERE path = ?", (path,))
                con.execute("DELETE FROM files WHERE path = ?", (path,))
            con.execute("DELETE FROM folders WHERE folder = ?", (key,))
            con.commit()
            return len(gone)
        finally:
            con.close()


# --- finding the passages ------------------------------------------------------------
def _clean_terms(terms: list[str]) -> list[str]:
    out: list[str] = []
    for t in terms or []:
        t = " ".join(str(t or "").split()).strip()
        if len(t) >= 2 and t.lower() not in (x.lower() for x in out):
            out.append(t[:40])
    return out[:12]


def search(terms: list[str], *, folder: str = "", limit: int = 8) -> dict:
    """The passages holding the most of `terms`, the rarer words counting more."""
    words = _clean_terms(terms)
    if not words:
        return {"passages": [], "terms": []}
    where, args = _scope(_norm(folder) if folder else "")
    con = _connect()
    try:
        total = con.execute(f"SELECT COUNT(*) FROM chunks WHERE {where}", args).fetchone()[0] or 0
        weight: dict[str, float] = {}
        # A word in the FILE NAME counts as found in each of its passages: 「租約什麼時候到期」
        # found nothing in 租約.docx, whose text says 租賃期間…止 (five-jobs benchmark,
        # 2026-11-15) - the name is what the owner calls the document.
        in_text_or_path = "(instr(lower(text), ?) > 0 OR instr(lower(path), ?) > 0)"
        for w in words:
            df = con.execute(f"SELECT COUNT(*) FROM chunks WHERE {where} AND {in_text_or_path}",
                             args + [w.lower(), w.lower()]).fetchone()[0]
            weight[w] = math.log(1 + total / (1 + df)) if df else 0.0
        present = [w for w in words if weight[w] > 0]
        if not present:
            return {"passages": [], "terms": words, "searched": total}
        cond = " OR ".join(in_text_or_path for _ in present)
        rows = con.execute(f"SELECT path, part, text FROM chunks WHERE {where} AND ({cond}) "
                           f"LIMIT {_SEARCH_ROWS}",
                           args + [x for w in present for x in (w.lower(), w.lower())]).fetchall()
    finally:
        con.close()
    scored = []
    for path, part, text in rows:
        low = text.lower()
        name = os.path.basename(path).lower()
        hits = {w: low.count(w.lower()) for w in present}
        named = {w for w in present if w.lower() in name}
        found = [w for w in present if hits[w] or w in named]
        if not found:
            continue                 # matched only a folder name higher up the path
        score = sum(weight[w] * (1 + math.log(n)) for w, n in hits.items() if n)
        score += sum(weight[w] for w in named if not hits[w])
        score *= (len(found) / len(present)) ** 0.5 + len(found) / len(present)
        score += sum(0.5 * weight[w] for w in named)
        scored.append((score, path, part, text, found))
    scored.sort(key=lambda x: x[0], reverse=True)
    passages, per_file = [], {}
    for score, path, part, text, found in scored:
        if per_file.get(path, 0) >= 3:
            continue           # several files beat one file's every passage
        per_file[path] = per_file.get(path, 0) + 1
        passages.append({"file": os.path.basename(path), "path": path, "where": part,
                         "text": text, "matched": found, "score": round(score, 2)})
        if len(passages) >= limit:
            break
    return {"passages": passages, "terms": words, "searched": total}
