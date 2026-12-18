"""Task cancellation registry (開發指令 §6).

A process-local, thread-safe registry of cancellation tokens keyed by task id
(the conversation id in this app). The loop registers a task at start, checks the
token between rounds and tool calls, and stops cleanly when a cancel is requested
— preserving safely-completed progress and NEVER continuing to publish in the
background after the front-end stopped.

States: running → cancelling → cancelled / completed / failed.

No DB: a cancel is an in-flight control signal; if the process restarts there is
nothing in flight to cancel. The HTTP layer (POST /api/tasks/{id}/cancel,
GET /api/tasks/{id}/status) is a thin wrapper over this.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Optional

RUNNING = "running"
CANCELLING = "cancelling"
CANCELLED = "cancelled"
COMPLETED = "completed"
FAILED = "failed"

_LOCK = threading.Lock()
_TASKS: dict[str, dict[str, Any]] = {}
_MAX_TASKS = 256
# The task currently driving the (singleton) browser/desktop worker, so a long
# atomic op (browser_wait) can poll cancellation without threading the id through
# the LLM-built tool args. Single active driver at a time by design.
# One entry per thread driving a task. A single slot was overwritten by a routine or a
# phone turn running beside the owner's, and cleared when THAT one finished - the
# owner's 停 was then no longer seen by the long waits (2026-10-17 review).
_ACTIVE: dict[int, dict[str, Any]] = {}
_GENERATION_COUNTER = 0
# A stop asked for a task with no turn of it registered yet: the request may already be
# in flight (the router reads and routes the sentence before it registers the turn). The
# live Facebook run of 2026-12-04 lost its stop exactly there: requested 0.x s before the
# turn registered, it found no record and was dropped. A turn whose request was accepted
# BEFORE such a stop starts stopped (`start(accepted_at=)`); a request accepted after it
# does not (a stop said earlier never stops the next request).
_PENDING_STOPS: dict[str, float] = {}
PENDING_STOP_S = 120.0


def set_active(task_id: Optional[str], *, watch: Optional[str] = None) -> None:
    """The task this thread drives. `watch`: a background job's thread works FOR a
    conversation (`active()` says which) but is stopped by its OWN id - the turn in front
    being taken over, or stopped, must not stop it, and stopping it must not look like a
    stop of the turn in front (background_jobs)."""
    import threading

    me = threading.get_ident()
    with _LOCK:
        if task_id:
            watched = watch or task_id
            _ACTIVE[me] = {"task_id": task_id, "watch": watched, "background": bool(watch),
                           "set_at": time.monotonic(),
                           "generation": int((_TASKS.get(watched) or {}).get("generation") or 0)}
        else:
            _ACTIVE.pop(me, None)


def _mine_or_latest() -> Optional[dict[str, Any]]:
    import threading

    with _LOCK:
        mine = _ACTIVE.get(threading.get_ident())
        if mine:
            return dict(mine)
        # From a thread that drives nothing: the turn in front, never a background job.
        latest = max((e for e in _ACTIVE.values() if not e.get("background")),
                     key=lambda e: e.get("set_at", 0), default=None)
        return dict(latest) if latest else None


def active() -> Optional[str]:
    """The task this thread drives; from any other thread (a worker, a probe), the
    newest task anyone drives, or None when nothing is running."""
    entry = _mine_or_latest()
    return entry["task_id"] if entry else None


def mine() -> Optional[str]:
    """The task THIS thread drives, or None. Never another thread's: what a task is bound to
    (its browser window, its authorizations) must not be read through 「the newest task anyone
    drives」 (`active`) by a thread that drives nothing."""
    import threading

    with _LOCK:
        entry = _ACTIVE.get(threading.get_ident())
        return str(entry["task_id"]) if entry and entry.get("task_id") else None


def newer_turn_started() -> bool:
    """A later turn of the same conversation has registered since this thread's turn
    began. The turn that takes over starts a NEW record (`start`), which forgets the
    interrupt kind noted on the old one: a turn held in a slow tool for another ten
    seconds then read 「no interrupt」 and saved 「好的，我已經停下來了…」 between the
    owner's sentence and its answer (installed log, 2026-11-11)."""
    import threading

    with _LOCK:
        mine = _ACTIVE.get(threading.get_ident())
        if not mine:
            return False
        now = int((_TASKS.get(mine.get("watch") or mine["task_id"]) or {}).get("generation") or 0)
        return bool(now) and now != int(mine.get("generation") or 0)


def active_cancelled() -> bool:
    """True if the task this thread drives has been cancelled. From a thread that
    drives none (the browser worker), True when any running task was cancelled."""
    import threading

    with _LOCK:
        mine = _ACTIVE.get(threading.get_ident())
        entries = [dict(mine)] if mine else [dict(e) for e in _ACTIVE.values() if not e.get("background")]
    return any(is_cancelled(e.get("watch") or e["task_id"], generation=int(e.get("generation") or 0))
               for e in entries)


def _now() -> float:
    return time.monotonic()


# Called with the task id whenever a cancel is requested for it (request_cancel /
# revoke_publish), whether or not that id is a registered task. Work that runs
# under ANOTHER id on the owner's behalf (a flow's steps run in their own
# conversation) listens here so the owner's 停 reaches it.
_CANCEL_LISTENERS: list[Callable[[str], None]] = []


def on_cancel(callback: Callable[[str], None]) -> Callable[[], None]:
    """Register a cancel listener (idempotent). Returns a function that removes it."""
    with _LOCK:
        if callback not in _CANCEL_LISTENERS:
            _CANCEL_LISTENERS.append(callback)

    def _remove() -> None:
        with _LOCK:
            if callback in _CANCEL_LISTENERS:
                _CANCEL_LISTENERS.remove(callback)
    return _remove


def _notify_cancel(task_id: str) -> None:
    # Outside _LOCK: a listener may call back into this module.
    with _LOCK:
        listeners = list(_CANCEL_LISTENERS)
    for callback in listeners:
        try:
            callback(task_id)
        except Exception:  # noqa: BLE001 - a listener must never break a stop
            pass


def start(task_id: str, *, accepted_at: Optional[float] = None) -> Optional[str]:
    """Register a task as running. Returns the task_id (None if empty).

    A new run clears any prior publish-revocation flag — but NOT if this is a
    resume of a task whose publish was explicitly cancelled (the router gates
    that separately via Task State, §9: a cancelled publish authorization is
    never silently restored).

    `accepted_at` (time.perf_counter() - fine enough to order a stop and a request on
    Windows, where monotonic() moves in 15 ms steps - the router: when the request came in): a stop asked
    for this task between then and now, while no turn of it was registered, makes the
    new turn start stopped."""
    _begin(task_id, accepted_at=accepted_at)
    return task_id or None


def _begin(task_id: str, *, accepted_at: Optional[float] = None) -> bool:
    """`start`; True when this thread's call joined the turn it already drives (nothing
    new was registered), False when a record was opened."""
    if not task_id:
        return False
    global _GENERATION_COUNTER
    import threading

    with _LOCK:
        # The same turn registering again - the router, then the loop it calls, on one
        # thread - is still that turn. Each `start` used to open a new record, which is
        # how one turn is told that a LATER turn took over; so anything the turn had
        # started beside itself read the loop's own registration as being superseded.
        # The page a post opens while the model thinks (preflight_gate, 2026-11-07) was
        # 「cancelled」 that way: 「Facebook，你就幫我發一篇…」 ended 「已停止，沒有繼續操作。」
        # with nobody having stopped anything (installed log, 2026-11-14 18:12).
        #
        # A stop of THAT turn stays a stop (P0, 2026-12-04): a turn already asked to stop
        # (CANCELLING) was opened again as RUNNING by the loop's own `start`, and the
        # stopped turn went on calling the model and the browser. A turn its own nested
        # owner already finished as CANCELLED (the loop, before the router re-runs it)
        # stays cancelled too - but a NEW request (`accepted_at`) on this thread opens
        # its own record, so a stop never carries over to the next request.
        mine = _ACTIVE.get(threading.get_ident())
        current = _TASKS.get(task_id)
        if (mine and current and not mine.get("background") and mine.get("task_id") == task_id
                and int(mine.get("generation") or 0) == int(current.get("generation") or -1)
                and (current.get("state") in (RUNNING, CANCELLING)
                     or (current.get("state") == CANCELLED and accepted_at is None))):
            return True
        # Bound memory: drop the oldest finished tasks if we grow too large.
        if len(_TASKS) >= _MAX_TASKS:
            finished = [k for k, v in _TASKS.items()
                        if v["state"] in (CANCELLED, COMPLETED, FAILED)]
            for k in finished[: max(1, len(_TASKS) - _MAX_TASKS + 1)]:
                _TASKS.pop(k, None)
        _GENERATION_COUNTER += 1
        stopped_at = _PENDING_STOPS.pop(task_id, None)
        stopped = (stopped_at is not None and accepted_at is not None
                   and accepted_at <= stopped_at and time.perf_counter() - stopped_at <= PENDING_STOP_S)
        _TASKS[task_id] = {"state": CANCELLING if stopped else RUNNING, "started_at": _now(),
                           "updated_at": _now(), "publish_revoked": False,
                           "interrupt": None, "generation": _GENERATION_COUNTER}
    return False


def revoke_publish(task_id: str) -> dict[str, Any]:
    """High-priority abort of a publish (開發指令 §4/§7): flips the cancellation
    token AND records that the pending publish authorization is revoked, so the
    loop will not press the commit button even if it was mid-flight."""
    if not task_id:
        return {"found": False}
    with _LOCK:
        t = _TASKS.get(task_id)
        if t is None:
            # Record the revocation even if no task is mid-flight, so a later
            # resume cannot re-use a stale authorization.
            _TASKS[task_id] = {"state": CANCELLING, "started_at": _now(),
                               "updated_at": _now(), "publish_revoked": True,
                               "interrupt": "abort_publish"}
            result = {"found": False, "publish_revoked": True}
        else:
            if t["state"] == RUNNING:
                t["state"] = CANCELLING
            t["publish_revoked"] = True
            t["interrupt"] = "abort_publish"
            t["updated_at"] = _now()
            result = {"found": True, "publish_revoked": True, "state": t["state"]}
    _notify_cancel(task_id)
    return result


def withdraw_publish_authorization(task_id: str) -> None:
    """The authorization no longer covers the publish, WITHOUT stopping the task.

    A platform's second confirmation (who can see this) is a choice the owner has not
    made; revoke_publish also flips the task to CANCELLING, so the turn ended 「好的，
    我已經停下來了」 as if the owner had said stop, and the real reason never showed."""
    if not task_id:
        return
    with _LOCK:
        t = _TASKS.get(task_id)
        if t is None:
            # Recorded even with no task mid-flight (as revoke_publish does), so a later
            # resume cannot re-use the authorization - but as RUNNING, not stopped.
            _TASKS[task_id] = {"state": RUNNING, "started_at": _now(), "updated_at": _now(),
                               "publish_revoked": True}
        else:
            t["publish_revoked"] = True
            t["updated_at"] = _now()


def mark_about_to_post(task_id: str) -> None:
    """The authorized post's button was found: it is pressed next. A new request said
    in these seconds waits for it (interrupt_controller._posting_now) - 「手機待機」 had
    stopped a post at exactly this point (2026-11-05)."""
    if not task_id:
        return
    with _LOCK:
        t = _TASKS.get(task_id)
        if t is not None and t.get("state") == RUNNING and not t.get("publish_revoked"):
            t["about_to_post"] = True
            t["updated_at"] = _now()


def about_to_post(task_id: str) -> bool:
    if not task_id:
        return False
    with _LOCK:
        t = _TASKS.get(task_id)
        return bool(t and t.get("state") == RUNNING and t.get("about_to_post")
                    and not t.get("publish_revoked"))


def publish_revoked(task_id: str) -> bool:
    if not task_id:
        return False
    with _LOCK:
        t = _TASKS.get(task_id)
        return bool(t and t.get("publish_revoked"))


def note_interrupt(task_id: str, kind: str) -> None:
    """Record the last interrupt kind seen for this task (for status/UI)."""
    if not task_id:
        return
    with _LOCK:
        t = _TASKS.get(task_id)
        if t is not None:
            t["interrupt"] = kind
            t["updated_at"] = _now()


def request_cancel(task_id: str) -> dict[str, Any]:
    """Flip a running task to `cancelling`. Idempotent. Returns the status."""
    if not task_id:
        return {"found": False, "state": None}
    with _LOCK:
        t = _TASKS.get(task_id)
        if t is None:
            result = {"found": False, "state": None}
        else:
            if t["state"] == RUNNING:
                t["state"] = CANCELLING
                t["updated_at"] = _now()
            result = {"found": True, "state": t["state"]}
        driven = any(str(e.get("watch") or e.get("task_id")) == str(task_id) for e in _ACTIVE.values())
        if t is None or t["state"] in (COMPLETED, FAILED) or not driven:
            # No turn of it running now (or a record nobody drives - one left by
            # withdraw_publish_authorization): a request already in flight may be about to
            # register one (see _PENDING_STOPS). Idempotent: a later stop only moves it on.
            _PENDING_STOPS[task_id] = time.perf_counter()
            while len(_PENDING_STOPS) > _MAX_TASKS:
                _PENDING_STOPS.pop(next(iter(_PENDING_STOPS)))
            result["pending"] = True
    _notify_cancel(task_id)
    return result


def generation(task_id: str) -> int:
    with _LOCK:
        return int((_TASKS.get(task_id) or {}).get("generation") or 0)


def is_cancelled(task_id: str, *, generation: int | None = None) -> bool:
    """True if the task has been asked to cancel (cancelling) or is cancelled.

    The loop polls this; it should stop as soon as it is True."""
    if not task_id:
        return False
    with _LOCK:
        t = _TASKS.get(task_id)
        if generation is not None and int(t.get("generation") if t else 0) != generation:
            return True
        return bool(t and t["state"] in (CANCELLING, CANCELLED))


def mark(task_id: str, state: str) -> None:
    if not task_id:
        return
    with _LOCK:
        t = _TASKS.get(task_id)
        if t is None:
            _TASKS[task_id] = {"state": state, "started_at": _now(), "updated_at": _now()}
        else:
            t["state"] = state
            t["updated_at"] = _now()


def finish(task_id: str, *, failed: bool = False, generation: int | None = None) -> None:
    """Mark a task done. A task already asked to cancel becomes `cancelled`."""
    if not task_id:
        return
    with _LOCK:
        t = _TASKS.get(task_id)
        if t is None:
            return
        if generation is not None and int(t.get("generation") or 0) != generation:
            return
        if t["state"] == CANCELLING:
            t["state"] = CANCELLED
        elif t["state"] not in (CANCELLED,):
            t["state"] = FAILED if failed else COMPLETED
        t["updated_at"] = _now()


@contextmanager
def joined(task_id: str):
    """For a thread that works FOR a turn already registered (the page a post opens
    while the model thinks): it sees that turn's stop and its being taken over, and
    registers nothing of its own - `task_scope` would open a new record there, and the
    turn and its helper would each read the other as a later turn."""
    set_active(task_id)
    try:
        yield
    finally:
        set_active(None)


def mine_cancelled() -> bool:
    """True when the task THIS thread drives was asked to stop (or was taken over by a
    later turn). Never another thread's task: a thread that drives none answers False."""
    import threading

    with _LOCK:
        entry = _ACTIVE.get(threading.get_ident())
        entry = dict(entry) if entry else None
    if not entry:
        return False
    return is_cancelled(entry.get("watch") or entry["task_id"], generation=int(entry.get("generation") or 0))


@contextmanager
def task_scope(task_id: str):
    """Register and reliably finish a deterministic task.

    Provider-driven work is scoped by ``run_tool_loop``. Deterministic router
    routes need the same lifecycle so early returns and exceptions cannot leave a
    stale active task behind.

    Inside a turn this thread already drives (the router's web preflight), the scope
    JOINS that turn and leaves its end to the turn's owner: finishing it here marked the
    whole turn done and cleared which task the thread drives, so the loop that came next
    registered a fresh RUNNING turn and a stop asked meanwhile was lost (P0, 2026-12-04).
    """
    if _begin(task_id):
        yield
        return
    task_generation = generation(task_id)
    set_active(task_id)
    failed = False
    try:
        yield
    except Exception:
        failed = True
        raise
    finally:
        finish(task_id, failed=failed, generation=task_generation)
        if active() == (task_id or None):
            set_active(None)


def running_tasks(*, within_s: float = 900.0) -> list[str]:
    """The tasks RUNNING right now that started within `within_s` (a record left
    RUNNING by a crash must not hold everything else back forever)."""
    now = _now()
    with _LOCK:
        # A job behind the conversation (「bg:…」) is not the owner's task in front: a
        # routine does not wait for a film that is being cut.
        return [tid for tid, rec in _TASKS.items() if rec.get("state") == RUNNING
                and not str(tid).startswith("bg:")
                and now - float(rec.get("started_at") or now) <= within_s]


def status(task_id: str) -> dict[str, Any]:
    with _LOCK:
        t = _TASKS.get(task_id)
        if t is None:
            return {"found": False, "task_id": task_id, "state": None,
                    "publish_revoked": False, "interrupt": None}
        return {"found": True, "task_id": task_id, "state": t["state"],
                "publish_revoked": bool(t.get("publish_revoked")),
                "interrupt": t.get("interrupt"),
                "generation": int(t.get("generation") or 0)}
