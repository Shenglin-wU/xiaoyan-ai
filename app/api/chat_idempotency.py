"""Durable idempotency for chat transport retries and process restarts."""
from __future__ import annotations

import copy
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass, field

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from app.db import database
from app.db.models import ChatRequestRecord


_TTL_S = 600.0
_MAX_ENTRIES = 256
# The durable table exists so a transport retry that outlives the process is not
# executed twice. Completed rows were never deleted, so on a machine that is meant
# to run all day the table grew without limit -- and every row holds the full reply
# JSON, so it also kept every answer indefinitely. A day is far longer than any
# retry window and keeps a restart-and-retry working.
_DURABLE_TTL_S = 24 * 3600.0
_PRUNE_EVERY_S = 600.0
_lock = threading.Lock()
# Its own lock: the sweep must not wait behind, or hold up, claim traffic.
_prune_lock = threading.Lock()
_last_prune = 0.0


@dataclass
class _Entry:
    request_id: str
    fingerprint: str
    created_at: float = field(default_factory=time.monotonic)
    event: threading.Event = field(default_factory=threading.Event)
    result: dict | None = None


_entries: dict[str, _Entry] = {}
# Requests THIS process took and is still working on. A durable row left 「pending」 by a
# process that is gone (a restart while it worked) is not still running: lookup says it was
# interrupted, so a client asking for its result is told so instead of waiting a day.
# Kept apart from _entries, which are swept after _TTL_S while a long film is still cutting.
_running: set[str] = set()


def _cleanup(now: float) -> None:
    for key in [
        key for key, entry in _entries.items()
        if now - entry.created_at > _TTL_S
    ]:
        _entries.pop(key, None)
    if len(_entries) > _MAX_ENTRIES:
        oldest = sorted(_entries, key=lambda key: _entries[key].created_at)
        for key in oldest[:len(_entries) - _MAX_ENTRIES]:
            _entries.pop(key, None)


def _prune_durable(now: float) -> int:
    """Drop durable rows older than the retry window. Never fatal.

    Deliberately NOT called from _cleanup: that runs while `_lock` is held, so a
    sweep there would block every concurrent chat and SSE turn behind a database
    write -- worst on exactly the old, large installs the sweep exists for. It runs
    from `claim` before the lock is taken, deletes in one indexed statement instead
    of loading every expired reply into memory, and swallows failures: an un-pruned
    table is housekeeping, a raised exception is an outage.
    """
    global _last_prune
    with _prune_lock:
        if _last_prune and now - _last_prune < _PRUNE_EVERY_S:
            return 0
        _last_prune = now or 1e-9
    # created_at is timezone-aware (models._now), so the cutoff must be too:
    # comparing it against a naive utcnow() is a TypeError waiting for the first
    # row old enough to reach the comparison.
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=_DURABLE_TTL_S)
    try:
        database.init_db()
        with Session(database.get_engine()) as session:
            from sqlmodel import delete

            result = session.exec(
                delete(ChatRequestRecord).where(ChatRequestRecord.created_at < cutoff)
            )
            session.commit()
            return int(getattr(result, "rowcount", 0) or 0)
    except Exception:  # noqa: BLE001 - housekeeping must never break a reply
        return 0


def _conversation_from_fingerprint(fingerprint: str) -> str:
    return str(fingerprint or "").split("\x1f", 1)[0]


def _durable_get(request_id: str) -> ChatRequestRecord | None:
    database.init_db()
    with Session(database.get_engine()) as session:
        return session.get(ChatRequestRecord, request_id)


def _durable_result(request_id: str) -> dict | None:
    row = _durable_get(request_id)
    if row is None or row.status != "completed" or not row.result_json:
        return None
    try:
        result = json.loads(row.result_json)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    return result if isinstance(result, dict) else None


def claim(request_id: str, fingerprint: str) -> tuple[str, _Entry | None]:
    """Return owner, wait, replay, conflict, or disabled."""
    key = (request_id or "").strip()
    if not key:
        return "disabled", None
    # Before the lock, never inside it.
    _prune_durable(time.monotonic())
    with _lock:
        _cleanup(time.monotonic())
        entry = _entries.get(key)
        if entry is None:
            row = _durable_get(key)
            if row is not None:
                entry = _Entry(request_id=key, fingerprint=row.fingerprint)
                if row.status == "completed":
                    entry.result = _durable_result(key)
                    entry.event.set()
                _entries[key] = entry
                if row.fingerprint != fingerprint:
                    return "conflict", entry
                return ("replay" if entry.result is not None else "wait"), entry
            database.init_db()
            try:
                with Session(database.get_engine()) as session:
                    session.add(ChatRequestRecord(
                        request_id=key,
                        fingerprint=fingerprint,
                        conversation_id=_conversation_from_fingerprint(fingerprint),
                        status="pending",
                    ))
                    session.commit()
            except IntegrityError:
                # Another worker/process claimed the same durable request after
                # our first lookup. Re-read the winner instead of executing twice.
                row = _durable_get(key)
                if row is None:
                    raise
                entry = _Entry(request_id=key, fingerprint=row.fingerprint)
                if row.status == "completed":
                    entry.result = _durable_result(key)
                    entry.event.set()
                _entries[key] = entry
                if row.fingerprint != fingerprint:
                    return "conflict", entry
                return ("replay" if entry.result is not None else "wait"), entry
            entry = _Entry(request_id=key, fingerprint=fingerprint)
            _entries[key] = entry
            _running.add(key)
            return "owner", entry
        if entry.fingerprint != fingerprint:
            return "conflict", entry
        return ("replay" if entry.result is not None else "wait"), entry


def complete(request_id: str, result: dict) -> None:
    key = (request_id or "").strip()
    if not key:
        return
    with _lock:
        entry = _entries.get(key)
        if entry is not None:
            entry.result = copy.deepcopy(result)
            entry.event.set()
        _running.discard(key)
    database.init_db()
    with Session(database.get_engine()) as session:
        row = session.get(ChatRequestRecord, key)
        if row is not None:
            row.status = "completed"
            row.result_json = json.dumps(result, ensure_ascii=False)
            row.updated_at = datetime.now(timezone.utc)
            session.add(row)
            session.commit()


def abandon(request_id: str, *, preserve: bool = False) -> None:
    key = (request_id or "").strip()
    if not key:
        return
    with _lock:
        entry = _entries.get(key)
        if entry is not None and entry.result is None:
            _entries.pop(key, None)
            entry.event.set()
        if not preserve:
            # preserve=True: the client went away but the work goes on (its result is
            # completed later), so it is still running here.
            _running.discard(key)
    if not preserve:
        database.init_db()
        with Session(database.get_engine()) as session:
            row = session.get(ChatRequestRecord, key)
            if row is not None and row.status == "pending":
                session.delete(row)
                session.commit()


def await_result(entry: _Entry | None, timeout: float = 185.0) -> dict | None:
    if entry is None:
        return None
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        with _lock:
            if entry.result is not None:
                return copy.deepcopy(entry.result)
            request_id = entry.request_id
        durable = _durable_result(request_id) if request_id else None
        if durable is not None:
            return copy.deepcopy(durable)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        entry.event.wait(min(0.15, remaining))


def lookup(request_id: str, conversation_id: str = "") -> dict:
    key = (request_id or "").strip()
    row = _durable_get(key) if key else None
    if row is None or (conversation_id and row.conversation_id != conversation_id):
        return {"status": "not_found", "result": None}
    if row.status == "pending":
        with _lock:
            running = key in _running
        if not running:
            # Taken by a process that is gone: it will never be completed, and it is never
            # run again by asking - the client is told it was interrupted.
            return {"status": "interrupted", "result": None}
    return {"status": row.status, "result": _durable_result(key)}


def reset_for_tests(*, clear_persistent: bool = False) -> None:
    global _last_prune
    with _lock:
        _entries.clear()
        _running.clear()
    # The rate-limit stamp is process-global too. Leaving it set meant a test whose
    # predecessor had just claimed would silently skip pruning -- the same
    # order-dependence this reset exists to remove.
    with _prune_lock:
        _last_prune = 0.0
    if clear_persistent:
        database.init_db()
        with Session(database.get_engine()) as session:
            from sqlmodel import select

            for row in session.exec(select(ChatRequestRecord)).all():
                session.delete(row)
            session.commit()
