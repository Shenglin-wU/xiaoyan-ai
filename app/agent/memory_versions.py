"""Versions of what 小言 remembers about the owner, and going back to one.

Memory only ever moved forward: a fact noticed wrongly, a tidy that merged two things
that were not the same, a 「忘記…」 said by mistake - the old value was noted in the
history, but there was no way to have yesterday's memory back as a whole. (Idea after
HKUDS/nanobot, MIT, whose long-term memory is versioned and restorable; none of its
code is used.)

A version is the whole `user_memories` table at one moment, written as one JSON file
under DATA_ROOT/memory/versions. One is taken before anything changes memory in bulk
(the daily digest, a tidy, a restore) and at most once per state: an unchanged memory
makes no new version. Restoring first keeps the present as a version of its own, so
going back can itself be taken back.
"""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.agent.memory_versions")

KEEP_RECENT = 30            # the newest versions, whatever day they are from
KEEP_DAYS = 60              # older than those: the first version of each day, this many days
_LOCK = threading.Lock()
_QUIET = threading.local()
_TAIPEI = timezone(timedelta(hours=8))
_FIELDS = ("kind", "key", "value", "confidence", "source", "mention_count", "created_at", "updated_at")
REASONS = {"daily": "每日", "before_tidy": "整理前", "before_restore": "還原前", "manual": "手動",
           "before_digest": "每日整理前", "before_change": "改動前"}


class bulk:
    """Many changes that belong together (a tidy, a restore, the daily digest): the caller
    keeps ONE version before them, and the changes inside make none of their own."""

    def __enter__(self):
        _QUIET.depth = getattr(_QUIET, "depth", 0) + 1
        return self

    def __exit__(self, *exc):
        _QUIET.depth = max(0, getattr(_QUIET, "depth", 1) - 1)
        return False


def before_change() -> None:
    """Called by the store right before one memory is written or forgotten: the present is
    kept first, so a 「忘記…」 said by mistake can be taken back."""
    if getattr(_QUIET, "depth", 0):
        return
    snapshot("before_change")


def _prune() -> None:
    files = _files()
    seen_days: set[str] = set()
    for path in reversed(files[KEEP_RECENT:]):          # oldest first: the day's FIRST version stays
        day = path.stem[:8]
        if day in seen_days:
            path.unlink(missing_ok=True)
        seen_days.add(day)
    for path in _files()[KEEP_RECENT + KEEP_DAYS:]:
        path.unlink(missing_ok=True)


def _dir() -> Path:
    return paths.DATA_ROOT / "memory" / "versions"


def _now() -> datetime:
    return datetime.now(_TAIPEI)


def current_rows() -> list[dict]:
    """What is remembered now, in a stable order."""
    from app.db import database

    rows = [{f: m.get(f) for f in _FIELDS} for m in database.list_user_memories()]
    return sorted(rows, key=lambda r: (str(r["kind"]), str(r["key"]), str(r["value"])))


def _fingerprint(rows: list[dict]) -> str:
    said = sorted((str(r.get("kind")), str(r.get("key")), str(r.get("value")), str(r.get("source"))) for r in rows)
    return hashlib.sha1(json.dumps(said, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def _files() -> list[Path]:
    try:
        return sorted(_dir().glob("*.json"), reverse=True)        # the id is the moment: newest first
    except OSError:
        return []


def _read(path: Path) -> Optional[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("rows"), list) else None


def _public(data: dict) -> dict:
    at = str(data.get("at") or "")
    try:
        when = datetime.fromisoformat(at).astimezone(_TAIPEI).strftime("%m/%d %H:%M")
    except ValueError:
        when = at[:16]
    return {"id": str(data.get("id") or ""), "at": at, "when": when,
            "reason": REASONS.get(str(data.get("reason") or ""), str(data.get("reason") or "")),
            "count": len(data.get("rows") or [])}


def snapshot(reason: str = "manual") -> Optional[dict]:
    """Keep the present memory as a version. None when it could not be written; the
    newest version itself when memory has not changed since it was taken."""
    from app.files import atomic

    with _LOCK:
        try:
            rows = current_rows()
            mark = _fingerprint(rows)
            files = _files()
            if files:
                newest = _read(files[0])
                if newest and newest.get("fingerprint") == mark:
                    return _public(newest)
            now = _now()
            version_id = now.strftime("%Y%m%d-%H%M%S")
            while (_dir() / f"{version_id}.json").exists():        # two in one second
                now += timedelta(seconds=1)
                version_id = now.strftime("%Y%m%d-%H%M%S")
            data = {"id": version_id, "at": now.isoformat(timespec="seconds"), "reason": reason,
                    "fingerprint": mark, "rows": rows}
            atomic.write_text(_dir() / f"{version_id}.json", json.dumps(data, ensure_ascii=False, indent=1))
            _prune()
            return _public(data)
        except Exception as exc:  # noqa: BLE001 - a version never costs the change it guards
            logger.info("memory version not kept: %s", type(exc).__name__)
            return None


def versions() -> list[dict]:
    """Every kept version, newest first: {id, at, when, reason, count, same_as_now}."""
    mark = _fingerprint(current_rows())
    out = []
    for path in _files():
        data = _read(path)
        if data:
            out.append({**_public(data), "same_as_now": data.get("fingerprint") == mark})
    return out


def load(version_id: str) -> Optional[dict]:
    path = _dir() / f"{str(version_id or '').strip()}.json"
    return _read(path) if path.name != ".json" and path.exists() else None


def pick(*, version: str = "", days_ago: Optional[int] = None) -> Optional[dict]:
    """The version meant: by id; as memory stood at the end of `days_ago` days back
    (1 = yesterday); else the newest one that differs from now."""
    if version:
        return load(version)
    if days_ago is not None:
        # Memory as it stood when that day ENDED. A version is taken BEFORE a change, so
        # the first one of the following day holds it; with none that day, the newest
        # one before it is the closest there is.
        start_of_today = _now().replace(hour=0, minute=0, second=0, microsecond=0)
        day_after = start_of_today - timedelta(days=max(1, int(days_ago)) - 1)
        lower = day_after.strftime("%Y%m%d-%H%M%S")
        # Memory at a moment is what the FIRST version taken after it holds (a version is
        # the state before a change). With none after it, nothing has changed since: the
        # present is that memory. An EARLIER version is older than what was asked for and
        # would undo a real change made before that day.
        later = [p for p in _files() if p.stem >= lower]
        if later:
            return _read(later[-1])                     # the earliest one after that moment
        same = snapshot("asked")
        return load(same["id"]) if same else None
    mark = _fingerprint(current_rows())
    for path in _files():
        data = _read(path)
        if data and data.get("fingerprint") != mark:
            return data
    return None


def difference(then: list[dict], now: list[dict]) -> dict[str, list]:
    """What going from `now` back to `then` does: {back, gone, changed}.
    `back` returns, `gone` is no longer remembered, `changed` is [(now, then)]."""
    def by_key(rows):
        return {(str(r.get("kind")), str(r.get("key")) or str(r.get("value"))): r for r in rows}

    a, b = by_key(then), by_key(now)
    back = [str(a[k].get("value")) for k in a if k not in b]
    gone = [str(b[k].get("value")) for k in b if k not in a]
    changed = [(str(b[k].get("value")), str(a[k].get("value"))) for k in a
               if k in b and str(a[k].get("value")) != str(b[k].get("value"))]
    return {"back": back, "gone": gone, "changed": changed}


def restore(version_id: str) -> dict[str, Any]:
    """Memory as it was in this version. {ok, reason?, version, undo, back, gone, changed}."""
    from app.agent import memory_history
    from app.db import database

    data = load(version_id)
    if data is None:
        return {"ok": False, "reason": "version_not_found"}
    now_rows = current_rows()
    diff = difference(data["rows"], now_rows)
    if not (diff["back"] or diff["gone"] or diff["changed"]):
        return {"ok": True, "unchanged": True, "version": _public(data), **diff}
    undo = snapshot("before_restore")
    if undo is None:
        # Without the present kept there would be no way back from the way back.
        return {"ok": False, "reason": "could_not_keep_the_present"}
    with bulk():
        database.replace_user_memories(data["rows"])
    try:
        # The home / work region is also kept as a setting the place rules read.
        from app.agent import user_memory

        user_memory.mirror_default_region()
    except Exception:  # noqa: BLE001 - the memory itself is restored either way
        pass
    after = current_rows()
    if _fingerprint(after) != _fingerprint(data["rows"]):
        return {"ok": False, "reason": "restore_not_verified", "undo": undo}
    for value in diff["gone"]:
        memory_history.note_change("restore", "", value, "", why=f"restored:{version_id}")
    for now_value, then_value in diff["changed"]:
        memory_history.note_change("restore", "", now_value, then_value, why=f"restored:{version_id}")
    return {"ok": True, "version": _public(data), "undo": undo, **diff}
