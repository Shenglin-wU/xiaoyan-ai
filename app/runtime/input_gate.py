"""One gate in front of every input 小言 sends to the desktop, so an owner who starts using the
computer stops ALL of it at once (owner, 2026-11-28).

Every keyboard event, mouse event and UIA action (Invoke, SetValue, Select, Expand, Collapse,
SetFocus, a window message that edits or presses) passes `dispatch()` right before it goes out.
While the gate is armed:

  - `halt()` (called from the owner-input hook the instant a REAL key or mouse event happens)
    makes every later dispatch refuse: nothing pending goes out, whatever step it belongs to.
    A click is not finished because its step had started.
  - the refusal is raised as `OwnerInterrupt`, a BaseException: the `except Exception` blocks
    that catch a failed press and try another way (another point, Enter, a second press) never
    see it, so nothing is retried after the owner stepped in.
  - every input is written to a ledger as one of
        dispatched       - it went out (a SendInput the system accepted in full, a UIA call that
                           returned);
        not_dispatched   - it was stopped before it went out;
        uncertain        - it may or may not have taken effect: part of a batch went out, the
                           UIA call raised, or a sequence (typing a text, a double click, a drag)
                           was cut in the middle. Uncertain is never retried automatically.
  - `read_only` mode refuses every input, for a session that may only read.
Not armed (the normal app), dispatch just runs the input: nothing changes for the owner's own
use of 小言.

A halted gate stays halted: only a new, explicitly approved session (re-arming) opens it again.

Independent of the gate's armed state (2026-11-29 audit: closing a session disarmed the gate
while a step it had given up on was still running, and that step's input then went out):

  - a session's worker thread is MARKED (`mark_thread`): a read-only worker can never send an
    input, armed or not; and once its session is REVOKED (`revoke`, at the stop and at the
    close) the thread can neither send an input, start a read, nor store what it read - for
    as long as it lives. Python cannot stop a thread safely, so it is made harmless instead.
  - a live worker HOLDS the gate (`hold` / `release`): `disarm()` refuses while any worker of
    any session may still run - the gate stays armed and halted ("sealed") however long it
    takes, a timeout never reopens it; and `arm()` refuses to start a new session then.
  - a read-only session LATCHES read-only for the process: no input from any thread until a
    new approved session arms the gate again - so a lifecycle defect cannot reopen input.
  - closing a window the session proved its own is CLEANUP (`cleanup`), not input: it runs
    after a stop (it is how the session tidies up), is written to its own ledger, and is
    refused to a session's worker thread.

An approved session may also carry an INPUT POLICY (`InputPolicy`, given to `arm`; 2026-11-30,
for the input-capable GUI evaluation): only the kinds of input it lists go out (a kind may be
narrowed to certain details - Ctrl+A only, a left click only); a target check may refuse an input
that would land outside the session's own window (the foreground for keys, the window under the
point for the mouse); a budget caps the inputs of the whole session; and inside one operation
(`begin_op` / `end_op`) an uncertain input stops every later input of that operation - nothing
is tried again another way. Every refusal is recorded as not_dispatched with its reason. Without
a policy nothing of this applies: the normal app is unchanged.

A STEP declares what it may send (`scope`, 2026-11-30, after the live GUI evaluation: a text
entry step also clicked the field with the mouse, through a helper nobody had declared). Inside
`with scope("text_entry", TEXT_ENTRY):` an input whose kind (or detail) the scope does not list
is refused before it goes out - armed or not, whichever helper sends it - as UndeclaredInput
(an OwnerInterrupt, so no `except Exception` catches it and tries another way). Scopes nest:
an inner scope can only narrow, never widen, what the outer one allows.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

DISPATCHED, NOT_DISPATCHED, UNCERTAIN = "dispatched", "not_dispatched", "uncertain"

# Every keyboard and mouse event 小言 sends carries this in its extra-info word, so a watcher
# that must tell 小言's own input from anyone else's can (the injected flag alone cannot: an
# on-screen keyboard, a remote-control tool or a script is injected too). Not a secret and not a
# permission - only a label; a watcher accepts it as 小言's own only while 小言 may send input.
OWN_INPUT_TAG = 0x58594E21       # "XYN!"

_LOCK = threading.Lock()
_STATE: dict[str, Any] = {"armed": False, "halted": False, "reason": "", "mode": "normal",
                          "halted_at": 0.0, "session": "", "sealed": False, "read_only_latched": False}
_LEDGER: list[dict] = []
_THREADS: dict[int, dict] = {}         # thread ident -> {"session", "read_only"} (session workers)
_REVOKED: set[str] = set()             # sessions that ended: their threads never act again
_HOLDS: dict[str, int] = {}            # session -> worker threads that may still run
_CLEANUP: list[dict] = []
_POLICY: dict[str, Any] = {"policy": None, "op": "", "op_mark": 0}

# The policy refusals: an input outside what the session was approved for. Not the owner's
# stop - the gate is not halted by them - but raised the same way, so nothing catches one and
# tries the input another way.
POLICY_REFUSALS = ("input_not_approved", "input_target_not_the_session_window",
                   "input_budget_spent", "uncertain_not_retried")


def is_undeclared(reason: str) -> bool:
    return str(reason or "").startswith("undeclared_input")


class InputPolicy:
    """What one approved session may send. `allowed` maps an input kind to None (any detail) or
    to a function of the detail that says whether it may go out. `target(kind, detail)` returns
    "" or why the input would land outside the session's own window. `max_inputs` counts every
    input that went out or may have (dispatched or uncertain)."""

    def __init__(self, allowed: dict[str, Callable[[str], bool] | None], *,
                 target: Callable[[str, str], str] | None = None, max_inputs: int | None = None,
                 stop_after_uncertain: bool = True):
        self.allowed = dict(allowed)
        self.target = target
        self.max_inputs = None if max_inputs is None else int(max_inputs)
        self.stop_after_uncertain = bool(stop_after_uncertain)

    def refusal(self, kind: str, detail: str, ledger_now: list[dict], op_mark: int) -> str:
        if kind not in self.allowed:
            return "input_not_approved"
        rule = self.allowed[kind]
        try:
            if rule is not None and not rule(str(detail)):
                return "input_not_approved"
        except Exception:  # noqa: BLE001 - a rule that cannot decide does not let it out
            return "input_not_approved"
        if self.stop_after_uncertain and any(r["state"] == UNCERTAIN for r in ledger_now[op_mark:]):
            return "uncertain_not_retried"
        if self.max_inputs is not None:
            went = sum(1 for r in ledger_now if r["state"] in (DISPATCHED, UNCERTAIN))
            if went >= self.max_inputs:
                return "input_budget_spent"
        if self.target is not None:
            try:
                why = self.target(str(kind), str(detail))
            except Exception as exc:  # noqa: BLE001 - not knowing where it lands is a refusal
                why = f"target_unknown:{type(exc).__name__}"
            if why:
                return "input_target_not_the_session_window"
        return ""


class OwnerInterrupt(BaseException):
    """The gate refused an input. A BaseException on purpose: see the module docstring."""

    def __init__(self, reason: str, record: dict | None = None):
        super().__init__(reason)
        self.reason = reason
        self.record = record or {}


class UndeclaredInput(OwnerInterrupt):
    """An input the current step did not declare (see `scope`). Refused before it went out."""


class GateSealed(Exception):
    """A new session may not arm the gate while a worker of an earlier one may still run."""


def arm(*, session: str, mode: str = "normal", policy: "InputPolicy | None" = None) -> None:
    """Open the gate for one approved session (clears any earlier halt and the ledger).
    Refused while a worker of any session may still run: that worker must never find the gate
    open again. `policy` limits what this session may send (see InputPolicy)."""
    if mode not in ("normal", "read_only"):
        raise ValueError(mode)
    with _LOCK:
        live = sorted(k for k, n in _HOLDS.items() if n > 0)
        if live:
            raise GateSealed(f"worker_still_running:{','.join(live)[:80]}")
        if str(session) in _REVOKED:
            raise GateSealed("session_already_ended")
        _STATE.update(armed=True, halted=False, reason="", mode=mode, halted_at=0.0, session=str(session),
                      sealed=False, read_only_latched=(mode == "read_only"))
        _LEDGER.clear()
        _CLEANUP.clear()
        _READS["refused"] = 0
        _POLICY.update(policy=policy, op="", op_mark=0)


def begin_op(label: str) -> None:
    """One operation of a session starts: an uncertain input inside it stops the rest of it."""
    with _LOCK:
        _POLICY.update(op=str(label)[:80], op_mark=len(_LEDGER))


def end_op() -> None:
    with _LOCK:
        _POLICY.update(op="", op_mark=len(_LEDGER))


def policy_active() -> bool:
    return _POLICY["policy"] is not None


def disarm() -> bool:
    """Close the session's use of the gate. Refused - the gate stays armed and halted, sealed -
    while any session worker may still run; nothing but a later disarm after every worker has
    ended, or a new approved session, opens it. Returns whether it was disarmed. A read-only
    latch is kept either way."""
    with _LOCK:
        if any(n > 0 for n in _HOLDS.values()):
            _STATE["halted"] = True
            _STATE["sealed"] = True
            if not _STATE["reason"]:
                _STATE["reason"] = "worker_still_running"
            if not _STATE["halted_at"]:
                _STATE["halted_at"] = time.time()
            return False
        _STATE.update(armed=False, mode="normal", session="", sealed=False)
        _POLICY.update(policy=None, op="", op_mark=0)
        return True


def mark_thread(session: str, *, read_only: bool) -> None:
    """The calling thread is a worker of `session` for as long as it lives."""
    with _LOCK:
        _THREADS[threading.get_ident()] = {"session": str(session), "read_only": bool(read_only)}


def unmark_thread() -> None:
    """Called by a worker thread as it exits (a new thread may get the same id later)."""
    with _LOCK:
        _THREADS.pop(threading.get_ident(), None)


def revoke(session: str) -> None:
    """The session ended (stopped, interrupted, closed): none of its worker threads may send an
    input, start a read or store one again, whatever the gate's state. Permanent."""
    with _LOCK:
        _REVOKED.add(str(session))


def hold(session: str) -> None:
    with _LOCK:
        _HOLDS[str(session)] = _HOLDS.get(str(session), 0) + 1


def release(session: str) -> None:
    with _LOCK:
        n = _HOLDS.get(str(session), 0) - 1
        if n > 0:
            _HOLDS[str(session)] = n
        else:
            _HOLDS.pop(str(session), None)


def workers_running() -> dict:
    with _LOCK:
        return {k: n for k, n in _HOLDS.items() if n > 0}


def _this_thread() -> dict | None:
    return _THREADS.get(threading.get_ident())


def _input_refusal() -> str:
    """Why an input from this thread may not go out, '' when it may - before the gate's own
    armed / halted state is even looked at."""
    me = _this_thread()
    if me is not None:
        if me["session"] in _REVOKED:
            return "session_ended"
        if me["read_only"]:
            return "read_only_session"
    if _STATE["read_only_latched"]:
        return "read_only_session"
    return ""


def cleanup(kind: str, detail: str, fn: Callable[[], Any]):
    """Close a window the session proved its own (live_session_guard.may_close). Not an input:
    allowed after a stop, recorded in the cleanup ledger, refused to a session worker."""
    if _this_thread() is not None:
        raise OwnerInterrupt("worker_may_not_clean_up", {"kind": kind, "detail": str(detail)[:60]})
    result = fn()
    if _STATE["armed"] or _STATE["read_only_latched"]:
        with _LOCK:
            _CLEANUP.append({"kind": kind, "detail": str(detail)[:120], "t": time.time()})
    return result


def cleanup_ledger() -> list[dict]:
    with _LOCK:
        return [dict(r) for r in _CLEANUP]


def reset_for_tests() -> None:
    """Forget every session (tests only: a process that ran a session keeps its marks)."""
    with _LOCK:
        _STATE.update(armed=False, halted=False, reason="", mode="normal", halted_at=0.0, session="",
                      sealed=False, read_only_latched=False)
        _LEDGER.clear()
        _CLEANUP.clear()
        _THREADS.clear()
        _REVOKED.clear()
        _HOLDS.clear()
        _READS["refused"] = 0
        _POLICY.update(policy=None, op="", op_mark=0)


def halt(reason: str = "owner_input") -> None:
    """Stop every input from now on. Cheap and lock-free enough to call from a hook callback."""
    if not _STATE["halted"]:
        _STATE["halted_at"] = time.time()
        _STATE["reason"] = reason
    _STATE["halted"] = True


def armed() -> bool:
    return bool(_STATE["armed"])


def halted() -> bool:
    return bool(_STATE["armed"] and _STATE["halted"])


def state() -> dict:
    # Lock-free on purpose: the owner-input hook calls this for every event.
    return {**_STATE, "workers_running": {k: n for k, n in dict(_HOLDS).items() if n > 0},
            "revoked_sessions": len(_REVOKED)}


def ledger(since: int = 0) -> list[dict]:
    with _LOCK:
        return [dict(r) for r in _LEDGER[since:]]


def mark() -> int:
    with _LOCK:
        return len(_LEDGER)


def _record(kind: str, detail: str, result: str, why: str = "") -> dict:
    rec = {"kind": kind, "detail": str(detail)[:120], "state": result, "why": why, "t": time.time(),
           **({"op": _POLICY["op"]} if _POLICY["op"] else {})}
    with _LOCK:
        _LEDGER.append(rec)
    return rec


def check(kind: str, detail: str = "") -> None:
    """Refuse (recorded as not_dispatched) when the next input may not go out."""
    _refuse_undeclared(kind, detail)
    why = _input_refusal()
    if why:
        raise OwnerInterrupt(why, _record(kind, detail, NOT_DISPATCHED, why))
    if not _STATE["armed"]:
        return
    if _STATE["mode"] == "read_only":
        raise OwnerInterrupt("read_only_session", _record(kind, detail, NOT_DISPATCHED, "read_only_session"))
    if _STATE["halted"]:
        raise OwnerInterrupt(_STATE["reason"] or "halted",
                             _record(kind, detail, NOT_DISPATCHED, _STATE["reason"] or "halted"))
    pol = _POLICY["policy"]
    if pol is not None:
        with _LOCK:
            now, mark_at = list(_LEDGER), int(_POLICY["op_mark"])
        why = pol.refusal(kind, detail, now, mark_at)
        if why:
            raise OwnerInterrupt(why, _record(kind, detail, NOT_DISPATCHED, why))


# ---- step scopes -------------------------------------------------------------------------------
_SCOPES = threading.local()


def _key_is(*keys: str) -> Callable[[str], bool]:
    want = {"".join(k.lower().split()) for k in keys}
    return lambda d: "".join(str(d).lower().split()) in want


def _left_click(d: str) -> bool:
    return str(d).startswith("left_click ")


# What each kind of step may send (the main path and the fallbacks its own code has).
TEXT_ENTRY = {"window_focus": None, "uia_set_focus": None, "uia_set_value": None,
              "key_press": _key_is("ctrl+a", "ctrl+v"), "key_text": None}
PRESS = {"window_focus": None, "uia_invoke": None, "pointer_move": None, "mouse_button": _left_click,
         # the click recovery's keyboard activation, only for what merely opens or goes somewhere
         "uia_set_focus": None, "key_press": _key_is("enter")}
CHOOSE = {"window_focus": None, "uia_expand": None, "uia_collapse": None, "uia_invoke": None,
          "uia_select": None, "uia_set_focus": None, "uia_set_value": None,
          "pointer_move": None, "mouse_button": _left_click,
          "key_press": _key_is("ctrl+a"), "key_text": None}


def _scope_stack() -> list:
    st = getattr(_SCOPES, "stack", None)
    if st is None:
        st = _SCOPES.stack = []
    return st


class scope:
    """`with scope(name, allowed):` - only these inputs may go out from this thread until the
    block ends. `allowed` maps a kind to None (any detail) or a rule on the detail."""

    def __init__(self, name: str, allowed: dict):
        self.name, self.allowed = str(name), dict(allowed)

    def __enter__(self):
        _scope_stack().append(self)
        return self

    def __exit__(self, *exc):
        st = _scope_stack()
        if st and st[-1] is self:
            st.pop()
        elif self in st:
            st.remove(self)
        return False


def current_scopes() -> list[str]:
    return [s.name for s in _scope_stack()]


def _scope_refusal(kind: str, detail: str) -> str:
    """'' when every open scope of this thread lets this input out, else why not."""
    for sc in _scope_stack():
        if kind not in sc.allowed:
            return f"undeclared_input:{sc.name}"
        rule = sc.allowed[kind]
        try:
            if rule is not None and not rule(str(detail)):
                return f"undeclared_input:{sc.name}"
        except Exception:  # noqa: BLE001 - a rule that cannot decide does not let it out
            return f"undeclared_input:{sc.name}"
    return ""


def _refuse_undeclared(kind: str, detail: str) -> None:
    why = _scope_refusal(kind, detail)
    if why:
        rec = _record(kind, detail, NOT_DISPATCHED, why) if _STATE["armed"] or _STATE["read_only_latched"] else {
            "kind": kind, "detail": str(detail)[:120], "state": NOT_DISPATCHED, "why": why}
        raise UndeclaredInput(why, rec)


# How many inputs of each kind were actually handed to Windows / UIA in this process, armed
# or not (2026-12-08, second acceptance round). A web page cannot tell a press made through
# accessibility from a real mouse click - this Chrome sends an isTrusted mouse pointerdown for
# both - so what was SENT is counted here, where every input passes, and a tool takes the
# difference around one call (`counts`). Counts only: no point, no text, no name.
_COUNTS: dict[str, int] = {}


def _counted(kind: str, fn: Callable[[], Any]):
    with _LOCK:
        _COUNTS[kind] = _COUNTS.get(kind, 0) + 1
    return fn()


def counts() -> dict[str, int]:
    with _LOCK:
        return dict(_COUNTS)


def sent_between(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    """Pure: the inputs sent between two `counts()`, by kind (kinds with none left out)."""
    return {k: after.get(k, 0) - before.get(k, 0) for k in sorted(after)
            if after.get(k, 0) - before.get(k, 0) > 0}


def dispatch(kind: str, detail: str, fn: Callable[[], Any], *, sent_ok: Callable[[Any], bool | None] | None = None):
    """Run ONE input through the gate. `sent_ok(result)` says whether it went out in full
    (True), partly (None), or not at all (False) - for SendInput's accepted-event count."""
    _refuse_undeclared(kind, detail)
    if not _STATE["armed"] and not _input_refusal():
        return _counted(kind, fn)
    check(kind, detail)
    try:
        result = _counted(kind, fn)
    except BaseException:
        _record(kind, detail, UNCERTAIN, "raised_while_dispatching")
        raise
    verdict = True if sent_ok is None else sent_ok(result)
    _record(kind, detail, DISPATCHED if verdict is True else UNCERTAIN if verdict is None else NOT_DISPATCHED,
            "" if verdict is True else "partly_sent" if verdict is None else "system_refused")
    return result


def sequence_cut(kind: str, detail: str, done: int, total: int) -> None:
    """A multi-input action (a text typed key by key, a double click, a drag) stopped part
    way: what it was meant to do is uncertain, whatever each input was."""
    if _STATE["armed"] and 0 < done < total:
        _record(kind, detail, UNCERTAIN, f"sequence_cut:{done}/{total}")


def released(kind: str, detail: str) -> None:
    """A button released after a cut: always sent (a held button would drag whatever the owner
    touches next); written down as a safety release."""
    if _STATE["armed"]:
        _record(kind, detail, DISPATCHED, "safety_release")


_READS = {"refused": 0}


def check_read(where: str = "") -> None:
    """A read (a UIA call) may neither start nor be kept once an armed session's gate is
    halted (2026-11-29: the third read-only session went on reading a page for 3.6 s after
    the owner's mouse stopped it). Called at the start of every UIA operation, between the
    parts of a long read, and before a read is stored as what the page shows - so a read
    already running when the stop came ends at its next part, and one that cannot be cut
    (a single FindAll) is thrown away instead of being used to decide anything.

    Raised as OwnerInterrupt (a BaseException), so the `except Exception` blocks that read a
    failed read as 「try again」 never see it: nothing is retried after the owner stepped in.
    Not armed - the normal app - and a read-only session that has not stopped: reads run."""
    me = _this_thread()
    if me is not None and me["session"] in _REVOKED:
        _READS["refused"] += 1
        raise OwnerInterrupt("session_ended", {"kind": "read", "detail": str(where)[:60]})
    if _STATE["armed"] and _STATE["halted"]:
        _READS["refused"] += 1
        raise OwnerInterrupt(_STATE["reason"] or "halted", {"kind": "read", "detail": str(where)[:60]})


def reads_refused() -> int:
    return int(_READS["refused"])


def uncertain_records(since: int = 0) -> list[dict]:
    return [r for r in ledger(since) if r["state"] == UNCERTAIN]
