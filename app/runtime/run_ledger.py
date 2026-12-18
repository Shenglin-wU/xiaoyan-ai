"""A written record of every run of work that happens on its own.

Phase 0 (owner, 2026-11-15): 「An uncertain publishing result must never trigger automatic
reposting」. A routine's next time was moved on only AFTER its turn finished, so a post
pressed and then cut off by a crash or a restart was still due when 小言 came back - and
was run, and posted, again. Nothing anywhere remembered that a press had happened.

So each run of a scheduled job is written down here BEFORE it starts, and the moment
before anything leaves this computer (the publish press) is written down too, before the
press. Both are on disk first. When 小言 starts again and finds a run that never finished:

  * nothing had gone out yet  → it may run again (the caller decides: in time, not paused);
  * something may have gone out → the result is UNCERTAIN: never run again by itself; the
    owner is told to look, and the job goes on at its next normal time.

Not social-only: any long-running job (a routine, a helper, later a background task)
keys its runs here; `kind` and `platform` only let a caller ask about one sort of job.
Nothing secret is kept: titles and states, never the text that was posted.
"""

from __future__ import annotations

import contextvars
import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from app import paths
from app.files import atomic

STARTED = "started"
COMMITTING = "committing"          # an outward action was about to happen (written first)
DONE = "done"
FAILED = "failed"
UNCERTAIN = "uncertain"            # may have gone out; never run again by itself
SKIPPED_LATE = "skipped_late"
SKIPPED_PAUSED = "skipped_paused"
FINISHED = frozenset({DONE, FAILED, UNCERTAIN, SKIPPED_LATE, SKIPPED_PAUSED})
UNFINISHED = frozenset({STARTED, COMMITTING})

# What leaves this computer when it runs: written down BEFORE it is dispatched.
OUTWARD_TOOLS = frozenset({"browser_commit_action"})

KEEP = 500                         # newest runs kept

_LOCK = threading.RLock()
_CURRENT: contextvars.ContextVar[str] = contextvars.ContextVar("xiaoyan_current_run", default="")
_LIVE: set[str] = set()            # runs in progress in THIS process


def _path() -> Path:
    return Path(paths.DATA_ROOT) / "runs" / "ledger.json"


def _load() -> list[dict[str, Any]]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _save(entries: list[dict[str, Any]]) -> None:
    atomic.write_text(_path(), json.dumps(entries[-KEEP:], ensure_ascii=False, indent=1))


def occurrence_key(job: str, scheduled_at: str) -> str:
    """One run of one job: the job and the time it was due."""
    return f"{job}@{scheduled_at}"


def get(key: str) -> Optional[dict[str, Any]]:
    with _LOCK:
        return next((dict(e) for e in reversed(_load()) if e.get("key") == key), None)


def _update(key: str, **changes: Any) -> Optional[dict[str, Any]]:
    with _LOCK:
        entries = _load()
        for e in reversed(entries):
            if e.get("key") == key:
                e.update(changes)
                e["updated_at"] = time.time()
                _save(entries)
                return dict(e)
    return None


def begin(key: str, *, job: str, title: str = "", kind: str = "task", platform: str = "",
          scheduled_at: str = "") -> dict[str, Any]:
    """Write the run down before it starts (a run already there is started again)."""
    with _LOCK:
        entries = [e for e in _load() if e.get("key") != key or e.get("status") in FINISHED]
        entry = {"key": key, "job": job, "title": title[:80], "kind": kind, "platform": platform,
                 "scheduled_at": scheduled_at, "status": STARTED, "outward_attempts": 0,
                 "started_at": time.time(), "updated_at": time.time(), "note": ""}
        entries.append(entry)
        _save(entries)
        _LIVE.add(key)
        return dict(entry)


@contextmanager
def running(key: str) -> Iterator[None]:
    """While this run's turn executes: outward actions are written down against it."""
    token = _CURRENT.set(key)
    try:
        yield
    finally:
        _CURRENT.reset(token)


def current() -> str:
    return _CURRENT.get()


def note_outward(tool_name: str) -> None:
    """Called right before a tool is dispatched: an outward action of a recorded run is
    written down first, so a crash after it can never be mistaken for 「nothing sent」."""
    key = _CURRENT.get()
    if not key or tool_name not in OUTWARD_TOOLS:
        return
    with _LOCK:
        entry = get(key)
        if entry is None:
            return
        _update(key, status=COMMITTING,
                outward_attempts=int(entry.get("outward_attempts") or 0) + 1,
                note=f"{tool_name} 已執行（結果尚未確認）")


def mark_outward(label: str) -> None:
    """The same as note_outward, for an outward action that is not a tool call (a
    publisher the assignment engine calls directly)."""
    key = _CURRENT.get()
    if not key:
        return
    with _LOCK:
        entry = get(key)
        if entry is None:
            return
        _update(key, status=COMMITTING, outward_attempts=int(entry.get("outward_attempts") or 0) + 1,
                note=f"{label} 已執行（結果尚未確認）")


# What a run may keep about what it checked before acting outward. Names, kinds and times
# only: never a password, a code, page text or a picture.
EVIDENCE_KEYS = ("job_id", "platform", "destination_kind", "expected_identity", "identity_seen",
                 "identity_how", "identity_at", "stage", "stage_at", "authorization", "account_now")


def note_evidence(**info: Any) -> None:
    """Write down, against the run now executing, what it checked and how far it got. Kept
    in the ledger itself, so a run cut off after its outward step can still say WHO it had
    confirmed it was acting as (Phase 3, 2026-12-09: a post recovered after a crash was
    marked done with no word of the account it had been checked against)."""
    key = _CURRENT.get()
    if not key:
        return
    with _LOCK:
        entry = get(key)
        if entry is None:
            return
        kept = dict(entry.get("evidence") or {})
        for k, v in info.items():
            if k in EVIDENCE_KEYS and v is not None:
                kept[k] = v[:160] if isinstance(v, str) else v
        _update(key, evidence=kept)


def evidence(key: str) -> dict[str, Any]:
    entry = get(key) or {}
    kept = entry.get("evidence")
    return dict(kept) if isinstance(kept, dict) else {}


def finish(key: str, status: str, note: str = "", *, not_sent: bool = False) -> Optional[dict[str, Any]]:
    """The run ended. A run that reached an outward action without a verified result is
    UNCERTAIN, whatever the caller thought - unless the other side said plainly that it
    took nothing (`not_sent`: the platform refused the post before it went out)."""
    with _LOCK:
        entry = get(key)
        if entry is None:
            return None
        if status != DONE and int(entry.get("outward_attempts") or 0) > 0 and not not_sent:
            status = UNCERTAIN
        _LIVE.discard(key)
        return _update(key, status=status, note=note[:200] or entry.get("note", ""))


RELEASED = "released"               # given back before anything went out: may run again


def release(key: str, note: str = "") -> bool:
    """A run that stopped BEFORE anything left this computer, which the caller wants to be
    able to run again (it waits for the owner, or its window was lost before the press).
    Refused - and the run becomes UNCERTAIN - when an outward action was written down:
    something that may have gone out is never given back to be done again."""
    with _LOCK:
        entry = get(key)
        if entry is None:
            return True
        _LIVE.discard(key)
        if int(entry.get("outward_attempts") or 0) > 0 or entry.get("status") == COMMITTING:
            _update(key, status=UNCERTAIN, note=(note or "送出之後中斷")[:200])
            return False
        _update(key, status=RELEASED, note=note[:200])
        return True


def interrupted(key: str) -> Optional[dict[str, Any]]:
    """A run of this occurrence that started in an earlier process and never finished."""
    entry = get(key)
    if entry is None or entry.get("status") not in UNFINISHED or key in _LIVE:
        return None
    return entry


def may_have_gone_out(entry: dict[str, Any]) -> bool:
    return entry.get("status") == COMMITTING or int(entry.get("outward_attempts") or 0) > 0


def finished(key: str) -> Optional[dict[str, Any]]:
    entry = get(key)
    return entry if entry and entry.get("status") in FINISHED else None


def consecutive_failures(*, platform: str, kind: str = "post") -> int:
    """Runs of this kind on this platform that failed (or are uncertain) in a row, newest first."""
    count = 0
    for e in reversed(_load()):
        if e.get("kind") != kind or e.get("platform") != platform:
            continue
        status = e.get("status")
        if status in (FAILED, UNCERTAIN):
            count += 1
        elif status == DONE:
            break
    return count


def recent(limit: int = 20, *, kind: str = "") -> list[dict[str, Any]]:
    rows = [e for e in _load() if not kind or e.get("kind") == kind]
    return rows[-limit:][::-1]


def forget_all() -> None:
    """For tests."""
    with _LOCK:
        _LIVE.clear()
        try:
            _path().unlink()
        except Exception:  # noqa: BLE001 - missing, or a test pretending to be another OS
            pass
