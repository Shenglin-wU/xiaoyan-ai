"""What 小言 changed on disk, so 「復原剛剛那個」 can put it back.

小言 could move, rename, sort a folder into month folders and (now) edit a document,
and had no way at all to take any of it back: asked 「剛剛整理的照片幫我復原」, the
only honest answer was that it could not. Every reversible change is written here
as it happens - which file went where, and a backup of any document before it was
edited - and undo_last() walks the most recent change backwards.

It also remembers which files 小言 itself produced, so editing one of those can go
ahead without a question while editing one of the user's own files asks first.

Kept under DATA_ROOT, never in the user's folders. A file already sent to the
Recycle Bin is not covered: Windows restores those, and 小言 says so.
"""

from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from app import paths

MAX_ENTRIES = 50
PRODUCED_WINDOW_S = 7 * 24 * 3600
_LOCK = threading.Lock()


def _root() -> Path:
    return paths.DATA_ROOT / "undo"


def _journal_path() -> Path:
    return _root() / "journal.json"


def _load() -> list[dict[str, Any]]:
    # The last good copy is read when the journal itself is damaged: a write cut off
    # mid-way used to leave invalid JSON, read as an EMPTY history - every undo and the
    # backups of overwritten files were lost without a word.
    for path in (_journal_path(), _journal_path().with_suffix(".json.bak")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, list):
            return data
    return []


def _save(entries: list[dict[str, Any]]) -> None:
    from app.files import atomic

    _root().mkdir(parents=True, exist_ok=True)
    text = json.dumps(entries[-MAX_ENTRIES:], ensure_ascii=False)
    current = _journal_path()
    if current.exists():
        try:
            atomic.write_text(current.with_suffix(".json.bak"), current.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    atomic.write_text(current, text)


def _digest(path: str | Path) -> str:
    """sha256 of a file's content, or "" when it is not a readable file."""
    import hashlib

    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def record(kind: str, *, moves=(), backups=(), created=(), summary: str = "", group: str = "") -> str:
    """Remember one change. moves: (from, to) pairs; backups: (original, backup) pairs.
    group: the task the change belonged to, so one request's moves undo together.

    Each backup also keeps the hash of the ORIGINAL as it is now, right after the change,
    so undo can tell whether the file was edited again since and must not be overwritten."""
    entry = {"id": uuid.uuid4().hex, "at": time.time(), "kind": kind, "summary": summary,
             "group": group,
             "moves": [[str(a), str(b)] for a, b in moves],
             "backups": [[str(a), str(b), _digest(a)] for a, b in backups],
             "created": [str(p) for p in created], "undone": False}
    with _LOCK:
        entries = _load()
        entries.append(entry)
        _save(entries)
    return entry["id"]


def backup_file(path: str | Path) -> str:
    """Copy a file into the undo store before it is changed; return the copy's path."""
    source = Path(path)
    target = _root() / "backups" / f"{uuid.uuid4().hex[:8]}_{source.name}"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(source), str(target))
    return str(target)


def produced_by_xiaoyan(path: str | Path) -> bool:
    """Did 小言 create this file itself, recently?"""
    wanted = str(Path(path).resolve()).lower()
    cutoff = time.time() - PRODUCED_WINDOW_S
    for entry in _load():
        if entry.get("at", 0) < cutoff:
            continue
        for made in entry.get("created") or []:
            try:
                if str(Path(made).resolve()).lower() == wanted:
                    return True
            except OSError:
                continue
    return False


def recently_made_named(path: str | Path) -> str:
    """The file 小言 made lately that `path` means, when `path` itself is not there.

    A made file is saved as 「飲品清單_1794194683.xlsx」; the model then asked to change
    「飲品清單.xlsx」, which does not exist - the owner was asked to approve an edit that
    would have failed (free key, accuracy benchmark, 2026-11-09). The newest made file with
    the same name, or the same name plus a _number, is the one. '' when none or the path
    exists."""
    p = Path(str(path or ""))
    if not p.name or p.exists():
        return ""
    stem, suffix = p.stem.lower(), p.suffix.lower()
    cutoff = time.time() - PRODUCED_WINDOW_S
    for entry in reversed(_load()):
        if entry.get("at", 0) < cutoff:
            break
        for made in reversed(entry.get("created") or []):
            m = Path(made)
            if m.suffix.lower() != suffix or not m.exists():
                continue
            ms = m.stem.lower()
            if ms == stem or (ms.startswith(stem + "_") and ms[len(stem) + 1:].isdigit()):
                return str(m)
    return ""


def last_undoable() -> dict[str, Any] | None:
    for entry in reversed(_load()):
        if not entry.get("undone") and (entry.get("moves") or entry.get("backups")):
            return entry
    return None


# Tools whose result is a new file 小言 made (its path in data.local_path or data.path).
_CREATES = {"create_document", "create_spreadsheet", "create_presentation", "create_pdf",
            "desktop_save_as", "file_write", "image_edit", "pdf_merge", "file_zip",
            "spreadsheet_analyze"}


def note_tool_result(name: str, result, group: str = "") -> None:
    """Journal what a finished tool call changed. Called by the executor for every
    call; a failure here must never turn a change that happened into an error."""
    try:
        if not (result.success and result.executed):
            return
        data = result.data or {}
        # An overwrite kept the file it replaced (service._back_up_replaced): undo moves
        # the file back AND puts the replaced one where it was.
        replaced = ([(data["replaced"], data["replaced_backup"])]
                    if data.get("replaced") and data.get("replaced_backup") else [])
        if name in ("file_move", "file_rename") and data.get("src") and data.get("dst"):
            verb = "移動" if name == "file_move" else "改名"
            record("move", moves=[(data["src"], data["dst"])], backups=replaced,
                   summary=f"{verb}「{Path(data['src']).name}」", group=group)
        elif name == "file_copy" and replaced:
            record("overwrite", backups=replaced,
                   summary=f"複製時覆蓋了「{Path(data['replaced']).name}」", group=group)
        elif name == "file_move_many" and data.get("moves"):
            if data.get("created_dirs"):
                record("mkdir", created=data["created_dirs"], group=group)
            record("move", moves=[tuple(m) for m in data["moves"]],
                   summary=f"搬移 {len(data['moves'])} 個檔案", group=group)
        elif name == "file_create_directory" and data.get("path"):
            # The 「照片」 folder made for a move is part of that move: undo removes it
            # again once it is empty.
            record("mkdir", created=[data["path"]], group=group)
        elif name == "file_organize_by_date" and data.get("moves"):
            record("organize", moves=[tuple(m) for m in data["moves"]],
                   summary=f"依月份整理「{Path(str(data.get('folder') or '')).name}」")
        elif name in _CREATES:
            made = data.get("local_path") or data.get("path")
            if made:
                record("create", created=[made])
    except Exception:  # noqa: BLE001 - bookkeeping at the tool boundary
        pass


def _free_beside(original: Path) -> Path:
    """「報價單（復原前的版本）.docx」, or _1, _2 … when that name is taken."""
    base = original.with_name(f"{original.stem}（復原前的版本）{original.suffix}")
    if not base.exists():
        return base
    for i in range(1, 1000):
        cand = original.with_name(f"{original.stem}（復原前的版本）_{i}{original.suffix}")
        if not cand.exists():
            return cand
    return original.with_name(f"{original.stem}（復原前的版本）_{uuid.uuid4().hex[:6]}{original.suffix}")


MOVE_BATCH_GAP_S = 60


def _batch(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The latest change, plus the moves made with it. A request like 「把 jpg 都搬到
    照片資料夾」 is carried out one file_move per file; 「剛剛搬的全部復原」 means all of
    them, not the last one. Consecutive moves of the same task, close in time."""
    pending = [e for e in entries if not e.get("undone") and (e.get("moves") or e.get("backups"))]
    if not pending:
        return []
    batch = [pending[-1]]
    if batch[0].get("kind") != "move":
        return batch
    for earlier in reversed(pending[:-1]):
        later = batch[-1]
        # The same task is one request however long the user took to confirm a pause
        # in the middle; without a task, only moves close together belong together.
        same_group = earlier.get("group", "") == later.get("group", "")
        if (earlier.get("kind") != "move" or not same_group
                or (not later.get("group") and later.get("at", 0) - earlier.get("at", 0) > MOVE_BATCH_GAP_S)):
            break
        batch.append(earlier)
    return batch


def undo_last() -> dict[str, Any]:
    """Reverse the most recent change. Never overwrites a file that is in the way."""
    with _LOCK:
        entries = _load()
        batch = _batch(entries)
        if not batch:
            return {"ok": False, "reason": "nothing_to_undo"}
        entry = batch[0]
        moves = [m for e in batch for m in reversed(e.get("moves") or [])]
        restored, skipped, emptied = 0, [], set()
        stuck: set[str] = set()   # moved files that could not go back and still sit there
        for src, dst in moves:
            moved_to, back_to = Path(dst), Path(src)
            if not moved_to.exists():
                skipped.append({"file": str(moved_to), "why": "不在原本搬過去的地方了"})
                continue
            if back_to.exists():
                skipped.append({"file": str(back_to), "why": "原位置已經有同名檔案，沒有覆蓋"})
                stuck.add(str(moved_to).lower())
                continue
            back_to.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(moved_to), str(back_to))
            emptied.add(moved_to.parent)
            restored += 1
        for item in [b for e in batch for b in (e.get("backups") or [])]:
            original, backup = item[0], item[1]
            after = item[2] if len(item) > 2 else ""
            if not Path(backup).is_file():
                skipped.append({"file": original, "why": "備份不見了"})
                continue
            in_the_way = str(Path(original)).lower() in stuck
            if Path(original).exists() and (in_the_way or (after and _digest(original) != after)):
                # Changed again since 小言's change: copying the backup over it would
                # destroy that later work. Keep it; put the old version beside it.
                beside = _free_beside(Path(original))
                shutil.copy2(backup, str(beside))
                now = ("搬過去的檔案沒辦法搬回原位，還放在這裡" if in_the_way
                       else "之後又被改過")
                skipped.append({"file": original, "conflict": True, "restored_as": str(beside),
                                "why": f"{now}，保留現在的版本；原本的版本另存成「{beside.name}」"})
                continue
            Path(original).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup, original)
            restored += 1
        began = min(e.get("at", 0) for e in batch) - 2
        made_dirs = {Path(p) for e in entries
                     if e.get("kind") == "mkdir" and entry.get("group") and e.get("group") == entry.get("group")
                     for p in e.get("created") or []}
        for folder in sorted(made_dirs, key=lambda d: len(str(d)), reverse=True):
            try:
                if folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
            except OSError:
                pass
        for folder in emptied:
            # Only a folder the change itself made (a month folder, a new 照片); an
            # empty folder the user already had stays.
            try:
                if folder.is_dir() and not any(folder.iterdir()) and folder.stat().st_ctime >= began:
                    folder.rmdir()
            except OSError:
                pass
        for e in batch:
            e["undone"] = True
        _save(entries)
    summary = entry.get("summary")
    if len(batch) > 1:
        summary = f"移動 {len(moves)} 個檔案"
    return {"ok": True, "kind": entry.get("kind"), "summary": summary,
            "restored": restored, "skipped": skipped}
