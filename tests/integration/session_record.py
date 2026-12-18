"""The durable record of one live evaluation attempt (harness repair, 2026-11-30).

The v4 attempt of 2026-11-30 15:51 was cut by a Ctrl-C while its first window opened: the
approval was written as "completed", report.json was never written and the gate's input log,
kept only in memory, was lost. This record is created BEFORE anything is launched and written
again (atomically: the old version or the new one, never half) after every transition, so an
attempt that ends in any way leaves what it knew.

What it never holds: the approval's secret token (only a one-way fingerprint), a case's
content or its expected answers.

Endings (TERMINATIONS) - exactly one per attempt:
  completed               the runner itself declared that every scenario was gone through
  interrupted_by_owner    the owner's own keyboard / mouse stopped it (the guard's watch)
  interrupted_by_launcher Ctrl-C / Ctrl-Break / a stop sent by the launcher - not the owner
  failed_preflight        refused before any task input could go out (checks, approval, cap)
  failed_runtime          an error after the session started
  uncertain_termination   it ended without saying how (found later by `recover_incomplete`,
                          or closed with nothing declared)
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

TERMINATIONS = ("completed", "interrupted_by_owner", "interrupted_by_launcher", "failed_preflight",
                "failed_runtime", "uncertain_termination")
# The child's exit code says how it ended (the launcher reads it back with the record).
EXIT_CODES = {"completed": 0, "interrupted_by_owner": 20, "interrupted_by_launcher": 21,
              "failed_preflight": 22, "failed_runtime": 23, "uncertain_termination": 24}
RECORD = "session_record.json"
FALLBACK = "session_record.termination_fallback.json"
RECOVERY = "recovery.json"
INPUT_COUNT_UNVERIFIED = "input_count_unverified"


def fingerprint(token: str) -> str:
    """A one-way mark of an approval token (never the token)."""
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()[:12] if token else ""


def _write(path: Path, data: dict, writer=None) -> None:
    from app.files import atomic

    text = json.dumps(data, ensure_ascii=False, indent=1, default=str)
    (writer or atomic.write_text)(path, text)


class SessionRecord:
    """One attempt's record, in its own run folder. `writer` is injectable for fault tests."""

    def __init__(self, folder, *, scope: str, session_id: str, input_cap, writer=None, clock=time.time):
        self.folder = Path(folder)
        self.path = self.folder / RECORD
        self.writer = writer
        self.clock = clock
        self.write_errors: list[str] = []
        self.data = {
            "session_id": session_id, "scope": scope, "pid": os.getpid(),
            "state": "running", "phase": "created", "phases": [],
            "started_at": clock(), "stopped_at": None, "termination": None, "termination_why": "",
            "approval": {"scope": scope, "consumed": False, "fingerprint": ""},
            "input_cap": {"effective": input_cap, "verified_on_gate": False},
            "cases": {"attempted": 0, "completed": 0, "partial": 0, "unattempted": None, "states": {}},
            "inputs": {"records": [], "accounting_complete": False, "count": INPUT_COUNT_UNVERIFIED,
                       "zero_inputs_evidence": []},
            "outstanding": [], "cleanup": [], "unresolved": [],
        }
        self.phase("created")

    # -- transitions ---------------------------------------------------------------------------
    def save(self) -> bool:
        """Write the whole record atomically. A refused write keeps the last good version on disk
        and is remembered (never raised: the attempt must still end and clean up)."""
        try:
            _write(self.path, self.data, self.writer)
            return True
        except Exception as exc:  # noqa: BLE001
            self.write_errors.append(f"{type(exc).__name__}: {str(exc)[:120]}")
            return False

    def phase(self, name: str, **info) -> bool:
        self.data["phase"] = name
        self.data["phases"].append({"phase": name, "at": self.clock(), **info})
        return self.save()

    def approval_consumed(self, token: str) -> bool:
        """The session took its approval (a rehearsal has none: said so, never called consumed)."""
        if token:
            self.data["approval"].update(consumed=True, fingerprint=fingerprint(token))
        else:
            self.data["approval"].update(consumed=False, note="no_approval_token (rehearsal or refused)")
        return self.phase("session_started")

    def cap_verified(self, info: dict) -> bool:
        self.data["input_cap"].update(info)
        return self.save()

    def cases(self, states: dict) -> bool:
        """`states`: scenario id -> its state (completed / interrupted / not_attempted / ...)."""
        c = self.data["cases"]
        c["states"] = dict(states)
        c["completed"] = sum(1 for s in states.values() if s == "completed")
        c["partial"] = sum(1 for s in states.values() if s in ("interrupted", "owner_did_not_interrupt"))
        c["unattempted"] = sum(1 for s in states.values() if s in ("not_attempted", "pending", None, ""))
        c["attempted"] = len(states) - c["unattempted"]
        return self.save()

    def inputs(self, ledger, *, complete: bool, outstanding=None, evidence=None) -> bool:
        """The gate's own records. `complete` only when the whole in-process log was read."""
        recs = [{k: r.get(k) for k in ("kind", "state", "why", "t", "op")} for r in (ledger or [])]
        went = sum(1 for r in recs if r.get("state") in ("dispatched", "uncertain"))
        self.data["inputs"].update(records=recs, accounting_complete=bool(complete),
                                   count=went if complete else INPUT_COUNT_UNVERIFIED)
        if evidence:
            self.data["inputs"]["zero_inputs_evidence"] = list(evidence)
        if outstanding is not None:
            self.data["outstanding"] = list(outstanding)
        return self.save()

    def cleanup(self, report, unresolved) -> bool:
        self.data["cleanup"] = list(report or [])
        self.data["unresolved"] = list(unresolved or [])
        return self.save()

    def finish(self, termination: str, why: str = "") -> bool:
        """The ending. Once set it is never replaced (a later failure is added beside it). A
        final write the disk refuses goes to a fallback file next to it; both failing is kept in
        memory and returned False - the previous good record stays on disk."""
        if termination not in TERMINATIONS:
            termination, why = "uncertain_termination", f"unknown_termination:{termination}"
        if self.data["termination"] is None:
            self.data["termination"], self.data["termination_why"] = termination, str(why)[:200]
        elif why:
            self.data.setdefault("later_notes", []).append(str(why)[:200])
        self.data["state"] = "ended"
        self.data["stopped_at"] = self.clock()
        self.data["write_errors"] = list(self.write_errors)
        self.data["phases"].append({"phase": "ended", "at": self.data["stopped_at"]})
        if self.save():
            return True
        try:
            _write(self.folder / FALLBACK, {**self.data, "write_errors": list(self.write_errors)}, self.writer)
            return True
        except Exception as exc:  # noqa: BLE001
            self.write_errors.append(f"fallback: {type(exc).__name__}")
            return False


def unique_run_folder(base, tag: str = "", clock=time.time) -> Path:
    """A NEW folder for one attempt - never one an earlier attempt used."""
    base = Path(base)
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(clock()))
    name = stamp + (f"_{tag}" if tag else "")
    for i in range(100):
        folder = base / (name if i == 0 else f"{name}_{i}")
        try:
            folder.mkdir(parents=True, exist_ok=False)
            return folder
        except FileExistsError:
            continue
    raise RuntimeError("no_fresh_run_folder")


def _alive(pid) -> bool:
    """Whether a process with this id is running now (a live attempt is never 'recovered')."""
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0 or pid == os.getpid():
        return pid == os.getpid()
    if os.name == "nt":
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong(0)
            ok = k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
            return bool(ok) and code.value == 259          # STILL_ACTIVE
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def recover_incomplete(out, *, skip=(), clock=time.time, writer=None, alive=_alive) -> list[dict]:
    """Every attempt under `out/runs` whose record never ended (the process was killed, or the
    machine stopped): written down as uncertain_termination in a recovery file beside it - the
    record itself is left exactly as it was - and its approval, if still marked in use, is ended
    as uncertain (consumed stays consumed). Its input count is unverified unless the record had
    a complete log. Returns what was found (already-recovered attempts are reported again,
    unchanged)."""
    out = Path(out)
    found = []
    for rec_path in sorted((out / "runs").glob(f"*/{RECORD}")):
        try:
            data = json.loads(rec_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {"state": "unreadable"}
        if rec_path.parent.name in set(skip or ()):
            continue
        if data.get("state") == "ended" or (rec_path.parent / FALLBACK).exists():
            continue
        if data.get("pid") and alive(data.get("pid")):
            continue                                   # still running elsewhere: not this check's to end
        recovery_path = rec_path.parent / RECOVERY
        if recovery_path.exists():
            try:
                found.append({**json.loads(recovery_path.read_text(encoding="utf-8")), "already_recovered": True})
            except (OSError, ValueError):
                found.append({"folder": rec_path.parent.name, "already_recovered": True, "unreadable": True})
            continue
        inputs = data.get("inputs") or {}
        rec = {"folder": rec_path.parent.name, "detected_at": clock(), "termination": "uncertain_termination",
               "why": "record_never_ended", "last_phase": data.get("phase"),
               "approval_fingerprint": (data.get("approval") or {}).get("fingerprint", ""),
               "approval_consumed": bool((data.get("approval") or {}).get("consumed")),
               "inputs_recorded_before_the_end": len(inputs.get("records") or []),
               "input_count": (inputs.get("count") if inputs.get("accounting_complete") else INPUT_COUNT_UNVERIFIED),
               "note": "The process ended without writing its ending; anything after the last phase is unknown."}
        _write(recovery_path, rec, writer)
        rec["approval_ended"] = _end_stuck_approval(out, rec["approval_fingerprint"])
        found.append(rec)
    return found


def _end_stuck_approval(out: Path, fp: str) -> bool:
    """An approval still marked 'used' (taken, never ended) for that attempt: ended as uncertain.
    It stays consumed; nothing makes it usable again."""
    if not fp:
        return False
    from tests.integration import live_session_guard as guard

    data = guard._load(out)
    hit = False
    for a in data.get("approvals") or []:
        if fingerprint(a.get("token", "")) == fp and a.get("state") == "used":
            a.update(state="uncertain", termination="uncertain_termination", ended_at=time.time(),
                     why="recovered: the attempt never recorded its end")
            hit = True
    if hit:
        guard._save(out, data)
    return hit
