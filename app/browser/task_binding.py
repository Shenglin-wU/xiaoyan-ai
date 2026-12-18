"""Which browser window a task works in, and who may use the browser while it does.

The browser runtime kept ONE 「window in use」 for the whole program. A window that went away
was replaced by whatever browser window came first, without a word; two tasks at once moved
each other's window (production window-selection audit, 2026-11-30, P0-3).

Here a TASK (one request: a conversation's turn, a booked job's run; a thread that drives no
conversation is its own task) is bound to the window it first used, by that window's whole
identity (app/browser/window_identity). Then:

  - the bound window gone or no longer the same: the task's next browser call FAILS and says
    so. A task that does something consequential (publishes, replies, uploads) never gets
    another window in that request. Any other task may bind again on its next call - after
    the failure was reported, never silently.
  - a consequential task HOLDS the browser: other tasks' browser calls are refused until it
    ends, pauses for the owner's answer, or has been idle for LEASE_IDLE_S.
  - a job's own pinned window (browser.job_window) belongs to the thread that pinned it;
    other tasks are refused while it is pinned.

Nothing here reads a page or sends input; it only keeps the record the runtime asks.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from app.browser.window_identity import WindowIdentity

LEASE_IDLE_S = 600.0
# A thread that drives no conversation is its own task, and threads are reused for unrelated
# work: its binding lapses when it has not used the browser for this long (P0d W7.2).
THREAD_TASK_IDLE_S = 300.0
_KEPT = 200

_LOCK = threading.RLock()


@dataclass
class Binding:
    identity: WindowIdentity
    at: float = field(default_factory=time.time)
    consequential: str = ""       # why this task is consequential ("" = it is not)
    lost: str = ""                # why the bound window no longer counts ("" = still bound)
    inputs: int = 0               # inputs this task sent to the window in this request
    typed: str = ""               # the last text this task typed there
    unsent: bool = False          # it typed something that no outward press has sent yet
    edited: bool = False          # it typed, clicked, chose or pressed something in the page (P0c T3)
    used: float = field(default_factory=lambda: CLOCK())   # when the task last used the browser


_BINDINGS: dict[str, Binding] = {}
_REQUESTS: dict[str, int] = {}              # how many requests each task has begun
_CONSEQUENTIAL: dict[str, str] = {}         # tasks marked before they touched the browser
_LEASE: dict = {}                           # {"task", "since", "touched"}
_LOST: set[str] = set()                     # tasks that lost a bound window in this request
_PIN: dict = {}                             # {"owner", "handle"}
CLOCK = time.monotonic


def task_key() -> str:
    """The task this thread works for: its conversation, else the thread itself."""
    try:
        from app.agent import cancellation

        mine = cancellation.mine()
    except Exception:  # noqa: BLE001
        mine = None
    return str(mine) if mine else f"thread:{threading.get_ident()}"


def get(task: str) -> Optional[Binding]:
    with _LOCK:
        b = _BINDINGS.get(task)
        if b is not None and str(task).startswith("thread:") and CLOCK() - b.used > THREAD_TASK_IDLE_S:
            # Whatever this thread does next is other work: it chooses its window anew.
            _BINDINGS.pop(task, None)
            _CONSEQUENTIAL.pop(task, None)
            _LOST.discard(task)
            return None
        return b


def bind(task: str, identity: WindowIdentity) -> Binding:
    with _LOCK:
        b = Binding(identity=identity, consequential=_CONSEQUENTIAL.get(task, ""))
        _BINDINGS[task] = b
        while len(_BINDINGS) > _KEPT:                   # threads that drove nothing since
            _BINDINGS.pop(min(_BINDINGS, key=lambda k: _BINDINGS[k].at))
        return b


def mark_lost(task: str, why: str) -> None:
    with _LOCK:
        b = _BINDINGS.get(task)
        if b is not None and not b.lost:
            b.lost = why or "window_gone"


def unbind(task: str) -> None:
    """Forget the task's window (a task that is not consequential, after its loss was said)."""
    with _LOCK:
        _BINDINGS.pop(task, None)


def new_request(task: str) -> None:
    """A new request begins: nothing of the last one's window, inputs or standing carries
    over. (The answer to a confirmation is the same request and does not call this.)"""
    with _LOCK:
        _BINDINGS.pop(task, None)
        _CONSEQUENTIAL.pop(task, None)
        _LOST.discard(task)
        _REQUESTS[task] = _REQUESTS.get(task, 0) + 1
        while len(_REQUESTS) > _KEPT * 4:
            _REQUESTS.pop(next(iter(_REQUESTS)))
        if _LEASE.get("task") == task:
            _LEASE.clear()


def request_no(task: str) -> int:
    """Which request of this task is running (1 for its first)."""
    with _LOCK:
        return _REQUESTS.get(task, 0)


# ---- consequential tasks hold the browser -------------------------------------------------
def lease_holder() -> str:
    with _LOCK:
        if not _LEASE:
            return ""
        if CLOCK() - float(_LEASE.get("touched") or 0) > LEASE_IDLE_S:
            _LEASE.clear()
            return ""
        return str(_LEASE.get("task") or "")


def mark_consequential(task: str, why: str) -> bool:
    """This task does something that leaves the computer. It takes the browser for itself;
    False when another consequential task already holds it."""
    with _LOCK:
        holder = lease_holder()
        if holder and holder != task:
            return False
        _CONSEQUENTIAL[task] = why or "consequential"
        b = _BINDINGS.get(task)
        if b is not None and not b.consequential:
            b.consequential = why or "consequential"
        now = CLOCK()
        if holder != task:
            _LEASE.update({"task": task, "since": now})
        _LEASE["touched"] = now
        return True


def is_consequential(task: str) -> bool:
    with _LOCK:
        return bool(_CONSEQUENTIAL.get(task) or (_BINDINGS.get(task) and _BINDINGS[task].consequential))


def touch(task: str) -> None:
    with _LOCK:
        if _LEASE.get("task") == task:
            _LEASE["touched"] = CLOCK()
        b = _BINDINGS.get(task)
        if b is not None and not (str(task).startswith("thread:") and CLOCK() - b.used > THREAD_TASK_IDLE_S):
            b.used = CLOCK()


def release(task: str) -> None:
    """The task ended or waits for the owner: others may use the browser again. Its window
    and what it was authorized stay on record for the answer; they are checked again then."""
    with _LOCK:
        if _LEASE.get("task") == task:
            _LEASE.clear()


def blocked_by(task: str) -> str:
    """The other task that holds the browser now ("" when this task may use it)."""
    with _LOCK:
        owner = str(_PIN.get("owner") or "")
        if owner and owner != task:
            return owner
        holder = lease_holder()
        return holder if holder and holder != task else ""


# ---- a job's own pinned window ------------------------------------------------------------
def pin(owner: str, handle: str) -> None:
    with _LOCK:
        _PIN.update({"owner": owner, "handle": str(handle)})


def unpin(handle: str) -> None:
    with _LOCK:
        if str(_PIN.get("handle") or "") == str(handle):
            _PIN.clear()


def pin_owner() -> str:
    with _LOCK:
        return str(_PIN.get("owner") or "")


# ---- what the task sent -------------------------------------------------------------------
def note_input(task: str, *, typed: Optional[str] = None, editing: bool = False) -> int:
    """One more input from this task went to its window. Returns the count. `editing`: it
    acted on the page's content (typed, clicked, chose, pressed a key, handed a file over) -
    not a navigation, a scroll or a change of tab."""
    with _LOCK:
        b = _BINDINGS.get(task)
        if b is None:
            return 0
        b.inputs += 1
        if editing or typed is not None:
            b.edited = True
        if typed is not None:
            b.typed = str(typed)
            if str(typed).strip():
                b.unsent = True
        return b.inputs


def has_unsent(task: str) -> bool:
    """This task typed into its window and nothing outward was pressed since: the next
    button named 留言 / 回覆 / 傳送, or with no name at all, may be what sends it."""
    with _LOCK:
        b = _BINDINGS.get(task)
        return bool(b is not None and b.unsent)


def at_stake(task: str) -> bool:
    """This task edited the page it works in, typed something not yet sent, or does
    something consequential: when its window goes away it stops, it does not move on to
    another window (P0c T3)."""
    with _LOCK:
        b = _BINDINGS.get(task)
        return bool(_CONSEQUENTIAL.get(task) or (b is not None and (b.consequential or b.edited or b.unsent)))


def note_lost(task: str) -> None:
    """This task had a window in this request and lost it: it starts no browser by itself
    until the next request (P0c T3.6)."""
    with _LOCK:
        _LOST.add(task)
        while len(_LOST) > _KEPT * 4:
            _LOST.pop()


def lost_before(task: str) -> bool:
    with _LOCK:
        return task in _LOST


def clear_unsent(task: str) -> None:
    with _LOCK:
        b = _BINDINGS.get(task)
        if b is not None:
            b.unsent = False


def note_inputs_restored(task: str, count: int) -> None:
    """The answer to a question came in a later turn: the task is back in its window with
    the input count the question was asked at, so an input made after the yes still voids it."""
    with _LOCK:
        b = _BINDINGS.get(task)
        if b is not None:
            b.inputs = max(0, int(count))


def inputs(task: str) -> int:
    with _LOCK:
        b = _BINDINGS.get(task)
        return b.inputs if b is not None else 0


def last_typed(task: str) -> str:
    with _LOCK:
        b = _BINDINGS.get(task)
        return b.typed if b is not None else ""


def reset_for_tests() -> None:
    with _LOCK:
        _BINDINGS.clear()
        _CONSEQUENTIAL.clear()
        _REQUESTS.clear()
        _LEASE.clear()
        _PIN.clear()
        _LOST.clear()
