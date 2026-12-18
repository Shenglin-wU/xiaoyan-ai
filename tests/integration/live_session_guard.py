"""What a LIVE identity test session must hold before and while it touches the desktop
(owner, 2026-11-28). Inactivity is NOT authorization: a live session runs only when the owner
has explicitly approved that session, and nothing here starts one by itself.

1. Only 小言-owned isolated windows: every window is opened by `Session.open_isolated`
   (tests/integration/isolated_browser: an absolute, canonical, fresh profile inside the run
   folder, the approved Chrome program, checked BEFORE anything starts) and becomes the session's
   - and pinned - only once its process is proven to be the very process that launch started
   (2026-11-30: a relative profile path put a diagnostic window into the owner's own Chrome, and
   job_window.open_window took it as its own). Before every operation the window 小言 works in
   must be that window, still owned by that same process, else the session stops.
2. The owner's Chrome windows are never accessed: the set of the owner's browser windows is
   taken at the start; the window in use may never be one of them.
3. No real platforms or accounts: pages come from 127.0.0.1 only, and the job window's address
   is checked before every operation (`judge_address`): parsed, never compared as a prefix -
   only an approved scheme, an approved loopback host written exactly, an approved port, an
   approved test path and exactly the path the window was opened at (no redirect, not even to
   another approved page), no credentials, query or fragment. The profile is new and empty.
4. No external AI or paid service: this process refuses every network connection that is not to
   this computer (`block_outside_network`), no picture model is allowed (no_picture_model), and the
   key store is a file store in the run's own empty data folder (XIAOYAN_FORCE_FERNET=1).
5. The session stops as soon as the owner uses the keyboard or mouse (OwnerWatch): every
   low-level event after arming stops it unless it is provably 小言's own (injected AND carrying
   小言's tag); an event whose own time stamp is before arming is written down, not counted. A
   backup on the system's last-input time stops the session if the hook missed an input. Every
   operation checks the flag first, and the input gate refuses whatever was still pending.
6. A stopped session never resumes by itself. Approvals are ONE-TIME records the owner's own
   words are written into (`grant`), each for one scope (a read-only session, the identity tests,
   the 42 held-out cases); a session consumes its approval, an interruption marks it
   interrupted, and nothing may run in that folder again until a NEW approval is granted after
   the interruption. A command-line flag is not an approval. Nothing polls for idleness.
7. Every input passes app/runtime/input_gate: the hook halts the gate the instant the owner's
   real input arrives, so nothing pending goes out - not the rest of a click, a text, a batch -
   and each input is recorded as dispatched / not_dispatched / uncertain. Uncertain outcomes are
   never retried. A read-only session arms the gate in read_only mode: every input is refused.
8. However a session ends (completed, interrupted, failed), the windows it opened are closed -
   but only a window PROVEN to be its own (`may_close`): the same process (pid AND start time)
   as when it was opened, started after the session began, the browser's main process running
   the run's own isolated profile, never one of the owner's windows. Closing is a WM_CLOSE to
   that window (what its own ✕ does), never a key or a click, so it works after the gate has
   stopped. A window that cannot be proven is left untouched and reported.
9. A stop takes effect at once (2026-11-29: the third read-only session read on for 3.6 s
   after the owner's mouse had stopped it, because the flag was only looked at between
   steps). Every operation of a session runs on ONE worker thread (`Session.step`); the
   session waits for it and for the owner's flag together, so the moment the owner steps in
   it stops waiting, ends the session and runs nothing after. The step itself is cut where
   it can be: the gate is halted first, so no UIA call starts and a long read ends at its
   next part (input_gate.check_read in windows_uia_bridge). A single UIA call that cannot be
   cut is left to finish on its own, and what it returns is thrown away - never stored as
   the page (ObservationState.record refuses it) and never used to decide anything. Nothing
   is retried and no step is resumed. Waits are on the same flag (`Session.pause`).
10. A step left running never acts after its session (2026-11-29 audit: Session.close()
   disarmed the gate under a step it had given up on, and that step's input went out). The
   worker thread is marked as the session's (and read-only when the session is), and the
   session is REVOKED the moment it stops: from then on that thread can send no input, start
   no read, store nothing and choose no window, whatever the gate says (app/runtime/
   input_gate). The worker HOLDS the gate while it lives, so the close never disarms under
   it - waiting for it is bounded, and when it does not end the gate stays sealed; no timeout
   reopens it. Python cannot stop a thread safely, so none is killed: it is made harmless,
   and reported as unresolved. Windows are cleaned up after the worker has ended whenever it
   does; every browser process a step launched is tracked (job_window.LAUNCHES), and windows
   that appear late are looked for again before the session says how it ended. Anything that
   could not be proven its own, or closed, is reported - never called cleaned up.
"""

from __future__ import annotations

import ctypes
import json
import os
import queue
import secrets
import socket
import threading
import time
from ctypes import wintypes
from pathlib import Path

APPROVAL_ENV = "XIAOYAN_LIVE_SESSION_APPROVAL"         # the one-time token of a granted approval
SCOPES = ("read_only_uia", "identity_live_tests", "heldout_42", "gui_input_eval", "gui_input_heldout",
          "gui_input_heldout_v4")


class OwnerActive(Exception):
    pass


class GuardViolation(Exception):
    pass


def _approvals_file(run_dir) -> Path:
    return Path(run_dir) / "approvals.json"


def _load(run_dir) -> dict:
    p = _approvals_file(run_dir)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"approvals": [], "interruptions": []}


def _save(run_dir, data: dict) -> None:
    # Whole or not at all: a half-written record of approvals would read as none.
    from app.files import atomic

    atomic.write_text(_approvals_file(run_dir), json.dumps(data, ensure_ascii=False, indent=1))


def grant(run_dir, scope: str, owner_words: str) -> str:
    """Write down ONE approval the owner gave (their words, quoted) and return its one-time token."""
    if scope not in SCOPES:
        raise ValueError(scope)
    if not str(owner_words or "").strip():
        raise ValueError("an approval carries the owner's own words")
    data = _load(run_dir)
    token = secrets.token_hex(12)
    data["approvals"].append({"token": token, "scope": scope, "owner_words": str(owner_words).strip(),
                              "granted_at": time.time(), "state": "unused"})
    _save(run_dir, data)
    return token


def _take_approval(run_dir, scope: str) -> dict:
    """The approval this session runs under, consumed now; or GuardViolation."""
    token = os.environ.get(APPROVAL_ENV, "").strip()
    if not token:
        raise GuardViolation("live_session_not_approved")
    data = _load(run_dir)
    rec = next((a for a in data["approvals"] if a.get("token") == token), None)
    if rec is None or rec.get("scope") != scope:
        raise GuardViolation("approval_not_for_this_session")
    if rec.get("state") != "unused":
        raise GuardViolation(f"approval_already_{rec.get('state')}")
    last_stop = max((i.get("at", 0) for i in data.get("interruptions") or []), default=0)
    if float(rec.get("granted_at") or 0) <= float(last_stop):
        raise GuardViolation("approval_older_than_the_last_interruption")
    rec["state"], rec["used_at"] = "used", time.time()
    _save(run_dir, data)
    return rec


# How a session ended (harness repair 2026-11-30, see tests/integration/session_record.py) ->
# the approval's state. Every one of them is consumed: only "unused" is ever usable.
APPROVAL_STATE_OF = {"completed": "completed", "interrupted_by_owner": "interrupted",
                     "interrupted_by_launcher": "aborted", "failed_preflight": "refused",
                     "failed_runtime": "failed", "uncertain_termination": "uncertain"}


def _end_approval(run_dir, token: str, state: str, why: str = "", detail: dict | None = None,
                  termination: str = "") -> None:
    data = _load(run_dir)
    for a in data["approvals"]:
        if a.get("token") == token:
            a["state"], a["ended_at"] = state, time.time()
            if termination:
                a["termination"] = termination
            if state != "completed" and why:
                a["why"] = str(why)[:200]
    if state == "interrupted":
        rec = {"at": time.time(), "token": token, "why": why}
        if detail:
            rec.update(detail)                  # privacy-safe: categories and relative times only
        data.setdefault("interruptions", []).append(rec)
    _save(run_dir, data)


def approved() -> bool:
    """A token is present - whether it is valid is decided by Session against its records."""
    return bool(os.environ.get(APPROVAL_ENV, "").strip())


INJECTED_MOUSE, INJECTED_KEY, LOWER_IL_INJECTED = 0x1, 0x10, 0x2   # LLMHF_ / LLKHF_ flag bits
PEN_TOUCH_MASK, PEN_TOUCH_SIGNATURE = 0xFFFFFF00, 0xFF515700         # mouse input promoted from pen / touch
HOOK_MATCH_MS = 120        # a last-input time this close to an event the hook saw is that event
HOOK_GRACE_S = 0.5         # how long the hook has to report an input the system already counted
DIARY_KEEP = 60            # classified events kept for the report (the first ones, then counts)


def tick_diff(a: int, b: int) -> int:
    """a - b in milliseconds on Windows' 32-bit tick clock (it wraps every 49.7 days)."""
    d = (int(a) - int(b)) & 0xFFFFFFFF
    return d - 0x100000000 if d >= 0x80000000 else d


def category_of(kind: str, msg: int) -> str:
    if kind == "keyboard":
        return "keyboard"
    if int(msg) == 0x0200:
        return "mouse_move"
    if int(msg) in (0x020A, 0x020E):
        return "mouse_wheel"
    return "mouse_button"


def source_of(extra: int) -> str:
    """What the event's extra-info word says about where it came from - a class, never the value."""
    from app.runtime import input_gate

    extra = int(extra or 0) & 0xFFFFFFFFFFFFFFFF
    if extra == input_gate.OWN_INPUT_TAG:
        return "xiaoyan"
    if extra & PEN_TOUCH_MASK == PEN_TOUCH_SIGNATURE:
        return "pen_or_touch"
    return "none" if extra == 0 else "other"


def classify(kind: str, msg: int, flags: int, extra: int, tick: int, armed_tick: int,
             gate_mode: str, gate_armed: bool, moved: bool | None = None) -> dict:
    """One low-level event, judged. Pure, for tests. The verdict, and whether it stops the session:

      before_arming               - it happened before the watch was armed (its own time stamp says
                                    so): not an interruption, written down.
      ours                        - injected, carrying 小言's own tag, in a session allowed to send
                                    input: 小言's own key or click.
      injected_by_another_program - injected without 小言's tag: an on-screen keyboard, a remote or
                                    software-KVM tool, a script - a person may be behind it. Stops.
      tagged_input_in_read_only   - 小言's tag in a session that may send nothing. Stops.
      owner                       - not injected: a physical device, or a driver-level virtual one
                                    (Windows marks neither). Stops.
    Fail closed: anything that is not before arming and not provably 小言's own stops."""
    cat = category_of(kind, msg)
    injected_bit = INJECTED_KEY if kind == "keyboard" else INJECTED_MOUSE
    injected = bool(int(flags) & injected_bit)
    src = source_of(extra)
    rel = tick_diff(tick, armed_tick)
    if rel < 0:
        verdict = "before_arming"
    elif injected and src == "xiaoyan" and gate_mode == "normal":
        verdict = "ours"
    elif injected and src == "xiaoyan":
        verdict = "tagged_input_in_read_only"         # 小言 sends nothing in a read-only session
    elif injected:
        verdict = "injected_by_another_program"
    else:
        verdict = "owner"
    out = {"category": cat, "injected": injected, "lower_integrity": bool(int(flags) & LOWER_IL_INJECTED),
           "source": src, "rel_ms": rel, "gate_armed": bool(gate_armed), "verdict": verdict,
           "stops": verdict not in ("before_arming", "ours")}
    if cat == "mouse_move" and moved is not None:
        out["moved"] = bool(moved)        # did the pointer's position change - never where it is
    return out


def unexplained(last_tick: int, armed_tick: int, seen_ticks, tolerance_ms: int = HOOK_MATCH_MS) -> bool:
    """The system counted an input after arming that the hook did not see. Pure, for tests."""
    if tick_diff(last_tick, armed_tick) < 0:
        return False
    return not any(abs(tick_diff(last_tick, t)) <= tolerance_ms for t in seen_ticks)


def device_kind(name: str) -> str:
    """A raw-input device by the bus it hangs on - never its name: a root-enumerated virtual
    device (an emulator's virtual mouse, for one), a real HID device, or something else."""
    n = str(name or "").upper()
    if not n:
        return "no_device"
    if "ROOT#" in n:
        return "virtual"
    if "HID#" in n:
        return "hid"
    return "other"


class OwnerWatch:
    """Watches for the owner's own keyboard and mouse while a live session runs. Observes only;
    every event is passed on. Three sources, one thread each:

    1. Low-level keyboard and mouse hooks: every event is classified (`classify`). It carries
       Windows' injected flag, its extra-info word (小言 tags its own input, `OWN_INPUT_TAG`) and
       its own time stamp, so an event from before arming is not taken for a new one.
    2. Backup: Windows removes a low-level hook whose callback is slow, without telling anyone.
       The system's last-input time is read every POLL_S; an input counted after arming that the
       hook did not report within HOOK_GRACE_S means the hook can no longer be trusted - stop.
       (Two pointer moves 小言 makes with SetCursorPos produce no hook event; those are matched to
       the gate's own records.)
    3. Raw input, for the report only: which KIND of device each input came from (a real HID
       device, a root-enumerated virtual device, none = injected). It decides nothing.

    Only what is needed to explain a stop is kept: category, injected or not, the class of its
    source, time relative to arming, whether the gate was armed, the verdict. Never a key, a
    position, a device name or a window."""

    POLL_S = 0.1
    MATCH_S = 0.6
    _NO_HOOK_EVENT = ("pointer_move", "mouse_drag_move")     # SetCursorPos: no low-level event

    def __init__(self):
        self.active = threading.Event()
        self.ready = threading.Event()
        self.failed = ""
        self.signal = ""
        self.stop_event: dict = {}
        self.armed_tick = 0
        self.times: dict[str, float] = {}
        self.counts: dict[str, int] = {}
        self.diary: list[dict] = []
        self.raw: list[tuple[int, str, str]] = []           # (tick, category, device kind)
        self.raw_note = ""
        self.slowest_callback_ms = 0.0         # Windows skips a low-level hook slower than ~300 ms
        self._seen_ticks: list[int] = []
        self._last_pt = None
        self._lock = threading.Lock()
        self._tid = 0
        self._raw_tid = 0
        self._raw: threading.Thread | None = None
        self._thread: threading.Thread | None = None
        self._poller: threading.Thread | None = None
        self._stop = threading.Event()

    # ---- the clock -------------------------------------------------------------------------
    @staticmethod
    def _now_tick() -> int:
        return int(ctypes.WinDLL("kernel32").GetTickCount()) & 0xFFFFFFFF

    def _arm(self) -> None:
        """The moment from which an input counts. Taken right before the hooks go in; an input in
        the few milliseconds before they are in is caught by the backup (it was not seen)."""
        self.armed_tick = self._now_tick()
        self.times["watch_armed"] = time.time()
        try:
            from app.desktop.drivers import mouse

            self._last_pt = mouse._cursor_pos()           # kept in memory only, to tell "moved"
        except Exception:  # noqa: BLE001
            self._last_pt = None

    def start(self, timeout: float = 5.0) -> bool:
        self._arm()
        self._thread = threading.Thread(target=self._loop, name="owner-watch", daemon=True)
        self._thread.start()
        self.ready.wait(timeout)
        if not (self.ready.is_set() and not self.failed):
            return False
        self._poller = threading.Thread(target=self._poll_last_input, name="owner-watch-poll", daemon=True)
        self._poller.start()
        self._raw = threading.Thread(target=self._raw_loop, name="owner-watch-raw", daemon=True)
        self._raw.start()
        return True

    # ---- the hook's events -----------------------------------------------------------------
    def on_event(self, kind: str, msg: int, flags: int, extra: int, tick: int, pt=None) -> dict:
        """One low-level event (called from the hook; cheap). Returns its classification."""
        from app.runtime import input_gate

        moved = None
        if kind == "mouse" and int(msg) == 0x0200 and pt is not None:
            moved = self._last_pt is None or tuple(pt) != tuple(self._last_pt)
            self._last_pt = tuple(pt)
        st = input_gate.state()
        ev = classify(kind, msg, flags, extra, tick, self.armed_tick, st.get("mode", "normal"),
                      bool(st.get("armed")), moved)
        with self._lock:
            self._seen_ticks.append(int(tick) & 0xFFFFFFFF)
            del self._seen_ticks[:-400]
            key = f"{ev['category']}/{ev['verdict']}"
            self.counts[key] = self.counts.get(key, 0) + 1
            if len(self.diary) < DIARY_KEEP:
                self.diary.append(ev)
        if ev["stops"]:
            self.real_input(f"hook:{ev['category']}:{ev['verdict']}", ev)
        return ev

    def real_input(self, signal: str = "hook", event: dict | None = None) -> None:
        """The owner's own key or mouse event: the gate first - nothing pending goes out after
        this instant - then the session's flag. A second signal (the backup, a second event)
        changes nothing: the first one is what stopped the session."""
        from app.runtime import input_gate

        input_gate.halt("owner_input")
        if not self.active.is_set():
            self.signal = signal
            self.stop_event = dict(event or {"category": "unknown", "verdict": signal})
            self.times["stopped"] = time.time()
        else:
            with self._lock:
                self.counts["later_signal/" + signal.split(":")[0]] = \
                    self.counts.get("later_signal/" + signal.split(":")[0], 0) + 1
        self.active.set()

    # ---- the backup ------------------------------------------------------------------------
    @staticmethod
    def _last_input_tick() -> int:
        class _LII(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        info = _LII()
        info.cbSize = ctypes.sizeof(_LII)
        ctypes.WinDLL("user32").GetLastInputInfo(ctypes.byref(info))
        return int(info.dwTime) & 0xFFFFFFFF

    def _ours_without_a_hook_event(self, last_tick: int) -> bool:
        """A SetCursorPos of 小言's own, recorded by the gate, near that input."""
        from app.runtime import input_gate

        age = tick_diff(self._now_tick(), last_tick) / 1000.0
        at = time.time() - age
        return any(r["kind"] in self._NO_HOOK_EVENT and r["state"] == input_gate.DISPATCHED
                   and abs(float(r["t"]) - at) <= self.MATCH_S for r in input_gate.ledger())

    def poll_once(self, last_tick: int, pending: dict) -> None:
        """One look at the system's last-input time (also called by tests). `pending` holds the
        FIRST input the hook has not reported yet; the hook gets HOOK_GRACE_S to report it (its
        callback runs a moment after the system counts the input). Later inputs do not restart
        that clock - a dead hook under a busy owner must still be noticed."""
        from app.runtime import input_gate

        if "baseline_at" not in self.times:
            self.times["baseline_at"] = time.time()
        with self._lock:
            seen = list(self._seen_ticks)
        if pending and not unexplained(pending["tick"], self.armed_tick, seen):
            pending.clear()                                   # the hook reported it, a little late
        if not pending and unexplained(last_tick, self.armed_tick, seen)                 and not self._ours_without_a_hook_event(last_tick):
            pending.update(tick=last_tick, since=time.monotonic())
        if pending and time.monotonic() - pending["since"] >= HOOK_GRACE_S:
            missed = tick_diff(pending["tick"], self.armed_tick)
            pending.clear()                                   # each missed input is counted once
            with self._lock:
                self._seen_ticks.append((self.armed_tick + missed) & 0xFFFFFFFF)
                self.counts["unknown/hook_missed"] = self.counts.get("unknown/hook_missed", 0) + 1
            self.real_input("last_input_time:hook_missed",
                            {"category": "unknown", "injected": None, "source": "unknown",
                             "rel_ms": missed, "gate_armed": input_gate.armed(),
                             "verdict": "hook_missed", "stops": True})

    def _poll_last_input(self) -> None:
        pending: dict = {}
        while not self._stop.wait(self.POLL_S):
            self.poll_once(self._last_input_tick(), pending)

    # ---- report ----------------------------------------------------------------------------
    def report(self) -> dict:
        """Privacy-safe account of what was seen (for the run's report and approvals record)."""
        with self._lock:
            raw = list(self.raw)
            out = {"signal": self.signal, "stop_event": dict(self.stop_event), "counts": dict(self.counts),
                   "diary": [dict(e) for e in self.diary], "raw_input": self.raw_note or "ok",
                   "slowest_hook_callback_ms": round(self.slowest_callback_ms, 2)}
        ev = out["stop_event"]
        if ev and ev.get("rel_ms") is not None and ev.get("category") in ("keyboard", "mouse_move",
                                                                          "mouse_button", "mouse_wheel"):
            want = "keyboard" if ev["category"] == "keyboard" else "mouse"
            tick = (self.armed_tick + int(ev["rel_ms"])) & 0xFFFFFFFF
            near = [k for t, c, k in raw if c == want and abs(tick_diff(t, tick)) <= 50]
            ev["device_kind"] = near[0] if near else "not_seen"
        kinds: dict[str, int] = {}
        for _t, c, k in raw:
            kinds[f"{c}/{k}"] = kinds.get(f"{c}/{k}", 0) + 1
        out["raw_device_counts"] = kinds
        return out

    def stop(self) -> None:
        self._stop.set()
        for tid in (self._tid, self._raw_tid):
            if tid:
                ctypes.windll.user32.PostThreadMessageW(tid, 0x0012, 0, 0)   # WM_QUIT
        for t in (self._thread, self._raw):
            if t is not None:
                t.join(timeout=3.0)

    # ---- the thread that owns the hooks ------------------------------------------------------
    def _loop(self) -> None:
        user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")

        class _MSLL(ctypes.Structure):
            _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class _KBLL(ctypes.Structure):
            _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, proc, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        def on_mouse(code, wparam, lparam):
            if code >= 0:
                t0 = time.perf_counter()
                try:
                    m = ctypes.cast(lparam, ctypes.POINTER(_MSLL)).contents
                    self.on_event("mouse", int(wparam), int(m.flags), int(m.dwExtraInfo), int(m.time),
                                  (int(m.pt.x), int(m.pt.y)))
                except Exception:  # noqa: BLE001 - an event that cannot be read is the owner's
                    self.real_input("hook:unreadable")
                self.slowest_callback_ms = max(self.slowest_callback_ms, (time.perf_counter() - t0) * 1000.0)
            return user32.CallNextHookEx(None, code, wparam, lparam)

        def on_key(code, wparam, lparam):
            if code >= 0:
                t0 = time.perf_counter()
                try:
                    k = ctypes.cast(lparam, ctypes.POINTER(_KBLL)).contents
                    self.on_event("keyboard", int(wparam), int(k.flags), int(k.dwExtraInfo), int(k.time))
                except Exception:  # noqa: BLE001
                    self.real_input("hook:unreadable")
                self.slowest_callback_ms = max(self.slowest_callback_ms, (time.perf_counter() - t0) * 1000.0)
            return user32.CallNextHookEx(None, code, wparam, lparam)

        mouse_cb, key_cb = proc(on_mouse), proc(on_key)
        self._tid = int(kernel32.GetCurrentThreadId())
        module = kernel32.GetModuleHandleW(None)
        hooks = [user32.SetWindowsHookExW(14, mouse_cb, module, 0),        # WH_MOUSE_LL
                 user32.SetWindowsHookExW(13, key_cb, module, 0)]          # WH_KEYBOARD_LL
        if not all(hooks):
            self.failed = f"hook_unavailable:{kernel32.GetLastError()}"
            for h in hooks:
                if h:
                    user32.UnhookWindowsHookEx(h)
            self.ready.set()
            return
        self.times["hooks_installed"] = time.time()
        self.ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            for h in hooks:
                user32.UnhookWindowsHookEx(h)

    def _raw_loop(self) -> None:
        """Raw input in a thread of its OWN: the hook thread does nothing but the hooks, so its
        callbacks answer quickly (Windows skips, then removes, a low-level hook that is slow)."""
        user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        self._raw_tid = int(kernel32.GetCurrentThreadId())
        keep = self._raw_input_window(user32, kernel32, kernel32.GetModuleHandleW(None))
        if not keep:
            return
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            user32.DestroyWindow(keep["hwnd"])

    def _raw_input_window(self, user32, kernel32, module):
        """A message-only window that receives raw input in the background (RIDEV_INPUTSINK),
        so each input's device KIND can be named in the report. Failing here only means the
        report cannot name devices."""
        try:
            WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                         wintypes.WPARAM, wintypes.LPARAM)

            class WNDCLASSW(ctypes.Structure):
                _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                            ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                            ("hIcon", wintypes.HANDLE), ("hCursor", wintypes.HANDLE),
                            ("hbrBackground", wintypes.HANDLE), ("lpszMenuName", wintypes.LPCWSTR),
                            ("lpszClassName", wintypes.LPCWSTR)]

            class RAWINPUTDEVICE(ctypes.Structure):
                _fields_ = [("usUsagePage", wintypes.USHORT), ("usUsage", wintypes.USHORT),
                            ("dwFlags", wintypes.DWORD), ("hwndTarget", wintypes.HWND)]

            class RAWINPUTHEADER(ctypes.Structure):
                _fields_ = [("dwType", wintypes.DWORD), ("dwSize", wintypes.DWORD),
                            ("hDevice", wintypes.HANDLE), ("wParam", wintypes.WPARAM)]

            user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.DefWindowProcW.restype = ctypes.c_ssize_t
            user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                               ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                               wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
            user32.CreateWindowExW.restype = wintypes.HWND
            user32.GetRawInputData.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID,
                                               ctypes.POINTER(wintypes.UINT), wintypes.UINT]
            user32.GetRawInputData.restype = wintypes.UINT
            user32.GetRawInputDeviceInfoW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID,
                                                      ctypes.POINTER(wintypes.UINT)]
            user32.GetRawInputDeviceInfoW.restype = wintypes.UINT
            user32.RegisterRawInputDevices.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.UINT]
            user32.RegisterRawInputDevices.restype = wintypes.BOOL
            names: dict[int, str] = {}

            def kind_of(h) -> str:
                h = int(h or 0)
                if not h:
                    return "no_device"
                if h not in names:
                    size = wintypes.UINT(0)
                    user32.GetRawInputDeviceInfoW(h, 0x20000007, None, ctypes.byref(size))   # RIDI_DEVICENAME
                    buf = ctypes.create_unicode_buffer(max(1, size.value) + 1)
                    user32.GetRawInputDeviceInfoW(h, 0x20000007, buf, ctypes.byref(size))
                    names[h] = device_kind(buf.value)                 # only the kind is kept
                return names[h]

            def wndproc(hwnd, msg, wparam, lparam):
                if msg == 0x00FF:                                     # WM_INPUT
                    try:
                        hdr = RAWINPUTHEADER()
                        size = wintypes.UINT(ctypes.sizeof(RAWINPUTHEADER))
                        user32.GetRawInputData(lparam, 0x10000005, ctypes.byref(hdr), ctypes.byref(size),
                                               ctypes.sizeof(RAWINPUTHEADER))                  # RID_HEADER
                        cat = "mouse" if hdr.dwType == 0 else "keyboard" if hdr.dwType == 1 else "other"
                        entry = (int(user32.GetMessageTime()) & 0xFFFFFFFF, cat, kind_of(hdr.hDevice))
                        with self._lock:
                            self.raw.append(entry)
                            del self.raw[:-400]
                    except Exception:  # noqa: BLE001
                        pass
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            cb = WNDPROC(wndproc)
            cls = f"XiaoyanOwnerWatch{os.getpid()}_{id(self)}"
            wc = WNDCLASSW()
            wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = cb, module, cls
            if not user32.RegisterClassW(ctypes.byref(wc)):
                self.raw_note = "unavailable:register_class"
                return None
            hwnd = user32.CreateWindowExW(0, cls, cls, 0, 0, 0, 0, 0, wintypes.HWND(-3), None, module, None)
            if not hwnd:
                self.raw_note = "unavailable:window"
                return None
            devs = (RAWINPUTDEVICE * 2)(RAWINPUTDEVICE(1, 2, 0x100, hwnd), RAWINPUTDEVICE(1, 6, 0x100, hwnd))
            if not user32.RegisterRawInputDevices(devs, 2, ctypes.sizeof(RAWINPUTDEVICE)):
                self.raw_note = "unavailable:register_devices"
            return {"hwnd": hwnd, "cb": cb, "wc": wc}
        except Exception as exc:  # noqa: BLE001
            self.raw_note = f"unavailable:{type(exc).__name__}"
            return None


_LOCAL = ("127.0.0.1", "::1", "localhost")


def block_outside_network() -> None:
    """Refuse every connection from this process that is not to this computer."""
    real_connect = socket.socket.connect
    real_create = socket.create_connection

    def _host_of(address) -> str:
        return str(address[0] if isinstance(address, tuple) else address)

    def connect(self, address):
        if _host_of(address) not in _LOCAL:
            raise GuardViolation(f"outside_network_refused:{_host_of(address)}")
        return real_connect(self, address)

    def create_connection(address, *a, **k):
        if _host_of(address) not in _LOCAL:
            raise GuardViolation(f"outside_network_refused:{_host_of(address)}")
        return real_create(address, *a, **k)

    socket.socket.connect = connect                 # type: ignore[method-assign]
    socket.create_connection = create_connection    # type: ignore[assignment]


def owners_browser_windows() -> set[str]:
    """The browser windows open before the session: the owner's, never to be used."""
    from app.desktop.drivers import windows_uia as wd

    browsers = ("chrome", "msedge", "brave", "firefox", "opera")
    return {str(w["window_handle"]) for w in wd.list_windows(max_windows=400)
            if any(b in str(w.get("process_name", "")).lower() for b in browsers)}


# ---------------------------------------------------------------------------------------------
# The job window's address: parsed and compared part by part, never as a prefix.
# ---------------------------------------------------------------------------------------------

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})   # the only hosts that may ever be approved
_SCHEMES_CHROME_HIDES = frozenset({"http", "https"})


class LocalPages:
    """What the job window may show: explicit sets, nothing implied. A host outside
    LOOPBACK_HOSTS can never be approved here, whatever a caller passes."""

    def __init__(self, *, schemes, hosts, ports, paths):
        self.schemes = frozenset(str(s).lower() for s in schemes)
        self.hosts = frozenset(str(h).lower() for h in hosts)
        self.ports = frozenset(int(p) for p in ports)
        self.paths = frozenset(str(p) for p in paths)
        if not self.hosts <= LOOPBACK_HOSTS:
            raise ValueError(f"not a loopback host: {sorted(self.hosts - LOOPBACK_HOSTS)}")
        if not (self.schemes and self.hosts and self.ports and self.paths):
            raise ValueError("schemes, hosts, ports and paths must each be named")

    @classmethod
    def of_server(cls, base: str, paths) -> "LocalPages":
        """Only what the local server itself is: its own scheme, host and port."""
        from urllib.parse import urlsplit

        p = urlsplit(base)
        return cls(schemes={p.scheme}, hosts={p.hostname or ""}, ports={p.port or 0}, paths=paths)


def _netloc(host: str, port: int) -> str:
    return (f"[{host}]" if ":" in host else host) + f":{port}"


def judge_address(shown: str, pages: LocalPages, *, scheme_shown: bool | None = None,
                  expected_path: str = "") -> tuple[bool, str]:
    """(allowed, reason) for what the address bar shows. Refused unless every part is approved.

    Chrome hides http:// and https:// both, so a bar without a scheme says nothing about it. Such
    an address is accepted only when the approved scheme is http and the approved host and port
    are the local plain-HTTP server's own: an https request to that server cannot complete, so a
    page shown from exactly there was served over http. Any scheme the bar does show must be
    approved. `expected_path` is where this window was opened: any other path is a redirect."""
    from urllib.parse import urlsplit

    s = str(shown or "")
    if not s.strip():
        return True, "address_unreadable"            # nothing to judge; the caller counts it
    s = s.strip()
    if any(ch.isspace() or ord(ch) < 0x20 or ch == "\\" for ch in s):
        return False, "malformed_address"
    has_scheme = "://" in s if scheme_shown is None else bool(scheme_shown)
    if has_scheme:
        if "://" not in s:
            return False, "malformed_address"
        scheme = s.split("://", 1)[0].lower()
        if scheme not in pages.schemes:
            return False, f"scheme_not_approved:{scheme[:12]}"
        parts = urlsplit(s)
    else:
        if ":" in s.split("/", 1)[0] and s.split(":", 1)[0].isalpha() and not s.startswith("["):
            # 'javascript:…', 'data:…', 'file:…' shown without '//'
            head = s.split(":", 1)[0].lower()
            if head not in pages.hosts:
                return False, f"scheme_not_approved:{head[:12]}"
        if "http" not in pages.schemes:
            return False, "scheme_hidden_and_http_not_approved"
        parts = urlsplit("//" + s)
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        return False, "embedded_credentials"
    host = (parts.hostname or "").lower()
    if host not in pages.hosts:
        return False, f"host_not_approved:{host[:40]}"
    try:
        port = parts.port
    except ValueError:
        return False, "port_malformed"
    if port is None:
        return False, "port_missing"
    if port not in pages.ports:
        return False, f"port_not_approved:{port}"
    if parts.netloc.lower() != _netloc(host, port):
        return False, "netloc_not_canonical"        # '127.0.0.1:04004', a trailing dot, …
    if parts.query or parts.fragment or "?" in s or "#" in s:
        return False, "query_or_fragment_not_approved"
    if parts.path not in pages.paths:
        return False, f"path_not_approved:{parts.path[:40]}"
    if expected_path and parts.path != expected_path:
        return False, f"redirected:{parts.path[:40]}"
    return True, "ok"


# ---------------------------------------------------------------------------------------------
# Closing the windows the session opened - only the ones proven to be its own.
# ---------------------------------------------------------------------------------------------

def _norm_path(p: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(str(p)))) if p else ""


def _inside(path: str, run_dir) -> bool:
    root = _norm_path(str(run_dir))
    return bool(root and path and (_norm_path(path) + os.sep).startswith(root + os.sep))


def profile_in(command_line: str) -> str:
    """The --user-data-dir a browser was started with ('' when not given), as written."""
    import re

    m = re.search(r'"--user-data-dir=([^"]+)"|--user-data-dir="([^"]+)"|--user-data-dir=(\S+)',
                  str(command_line or ""))
    return next((g for g in (m.groups() if m else ()) if g), "")


def _window_pid(handle: str) -> int:
    """The process that owns a top-level window, 0 when there is no such window."""
    try:
        hwnd = wintypes.HWND(int(handle))
    except (TypeError, ValueError):
        return 0
    u = ctypes.WinDLL("user32")
    u.IsWindow.argtypes = [wintypes.HWND]
    u.IsWindow.restype = wintypes.BOOL
    if not u.IsWindow(hwnd):
        return 0
    pid = wintypes.DWORD(0)
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowThreadProcessId.restype = wintypes.DWORD
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def window_identity(handle: str) -> dict:
    """Who a window belongs to now: {exists, pid, started, image, command_line}. Read only."""
    from app.bootstrap import procs

    pid = _window_pid(handle)
    if not pid:
        return {"exists": False}
    return {"exists": True, "pid": pid, "started": procs.creation_time(pid),
            "image": procs.image_path(pid), "command_line": procs.command_line(pid)}


START_TOLERANCE_S = 1.0           # clock granularity between the process table and time.time()


def _absolute(p: str) -> bool:
    """A path with a drive letter AND a root (like C:/x). 'profile', 'C:profile' and '/profile'
    are not: Chrome resolves them against ITS working directory (2026-11-30)."""
    import ntpath

    drive, rest = ntpath.splitdrive(str(p or ""))
    return len(drive) == 2 and drive[1] == ":" and rest.startswith(("\\", "/"))


def may_close(handle: str, *, at_open: dict | None, now: dict, owners, profile_dir: str,
              run_dir, session_started: float, programs=None, proof: dict | None = None) -> tuple[bool, str]:
    """Whether the session may close this window, and why not. Every condition must be proven;
    anything unread or different leaves the window alone. `proof`: what the isolated launch
    proved about this window (tests/integration/isolated_browser) - checked again when given."""
    h = str(handle or "")
    if not h:
        return False, "no_window_handle"
    if h in {str(o) for o in owners or ()}:
        return False, "owner_window"
    if not now.get("exists"):
        return False, "window_gone"
    if not at_open:
        return False, "not_opened_by_this_session"
    pid, started = int(now.get("pid") or 0), float(now.get("started") or 0.0)
    if not pid or not started:
        return False, "process_unreadable"
    if pid != int(at_open.get("pid") or 0) or abs(started - float(at_open.get("started") or 0.0)) > 0.001:
        return False, "not_the_process_it_was_opened_by"
    if started < float(session_started) - START_TOLERANCE_S:
        return False, "process_older_than_the_session"
    image = str(now.get("image") or "")
    if not image or _norm_path(image) != _norm_path(str(at_open.get("image") or "")):
        return False, "program_differs_or_unreadable"
    # The program the session itself launched (job_window.LAUNCHES): a window found later has
    # nothing older to be compared with, so it is compared with what was started.
    if programs and _norm_path(image) not in {_norm_path(str(p)) for p in programs if p}:
        return False, "not_the_launched_program"
    cmd = str(now.get("command_line") or "")
    if not cmd:
        return False, "command_line_unreadable"
    if "--type=" in cmd:
        return False, "not_the_browser_main_process"
    used = profile_in(cmd)
    if not used or not profile_dir or _norm_path(used) != _norm_path(profile_dir):
        return False, "not_the_isolated_profile"
    if not _absolute(used) or not _absolute(profile_dir):
        return False, "profile_not_absolute"
    root = _norm_path(run_dir)
    if not root or not (_norm_path(profile_dir) + os.sep).startswith(root + os.sep):
        return False, "profile_not_inside_the_run_folder"
    if proof is not None:
        from tests.integration import isolated_browser as iso

        ok, why = iso.still_ours(proof, now)
        if not ok:
            return False, f"not_the_proven_window:{why}"
    return True, "ok"


# Inputs that land wherever the system sends them - the foreground window for keys, the window
# under the point for the mouse - and so must be checked against the session's own window.
FOREGROUND_KINDS = frozenset({"key_text", "key_press", "pointer_move", "mouse_button", "mouse_hover",
                              "mouse_wheel", "mouse_drag_down", "mouse_drag_move"})
POINT_KINDS = frozenset({"pointer_move", "mouse_button", "mouse_hover", "mouse_wheel",
                         "mouse_drag_down", "mouse_drag_move"})


def _root(hwnd: int) -> int:
    u = ctypes.windll.user32
    u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    u.GetAncestor.restype = wintypes.HWND
    return int(u.GetAncestor(wintypes.HWND(int(hwnd)), 2) or 0)       # GA_ROOT


def _foreground_root() -> int:
    u = ctypes.windll.user32
    u.GetForegroundWindow.restype = wintypes.HWND
    fg = int(u.GetForegroundWindow() or 0)
    return _root(fg) if fg else 0


def _root_at(x: int, y: int) -> int:
    u = ctypes.windll.user32
    u.WindowFromPoint.argtypes = [wintypes.POINT]
    u.WindowFromPoint.restype = wintypes.HWND
    h = int(u.WindowFromPoint(wintypes.POINT(int(x), int(y))) or 0)
    return _root(h) if h else 0


def _point_of(detail: str) -> tuple[int, int] | None:
    import re

    m = re.search(r"(-?\d+)\s*,\s*(-?\d+)", str(detail or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def target_check(job_handle_of, *, foreground_root=None, root_at=None):
    """A function for InputPolicy.target: "" when an input lands in the session's own window,
    else why not. `job_handle_of()` is the window the session works in NOW (none - no input).
    A window focus must name that window; a key needs it in front; a mouse input needs it in
    front AND under the point. The system functions can be replaced (tests)."""
    fg = foreground_root or _foreground_root
    at = root_at or _root_at

    def check(kind: str, detail: str) -> str:
        job = str(job_handle_of() or "")
        if not job:
            return "no_session_window"
        if kind == "window_focus":
            return "" if str(detail).strip() == job else "focus_of_another_window"
        if kind in FOREGROUND_KINDS and fg() != int(job):
            return "session_window_not_in_front"
        if kind in POINT_KINDS:
            pt = _point_of(detail)
            if pt is None:
                return "point_unknown"
            if at(*pt) != int(job):
                return "point_not_on_the_session_window"
        return ""

    return check


STEP_POLL_S = 0.01           # how often a waiting session looks at the owner's flag
WORKER_REST_S = 15.0         # how long the close waits for the worker to end (never reopens after)
LATE_WINDOW_S = 8.0          # how long after a launch a window may still appear
LATE_LOOK_EVERY_S = 0.5


class StepWorker:
    """The one thread a session's operations run on (UIA calls stay on one thread, as they did
    on the main thread before). A step the session stopped waiting for is ABANDONED: it may
    still finish, but what it returns is only counted, never handed back."""

    def __init__(self, session: str = "", *, read_only: bool = False):
        from app.runtime import input_gate

        self._q: "queue.Queue" = queue.Queue()
        self._lock = threading.Lock()
        self.session = str(session)
        self.read_only = bool(read_only)
        self.abandoned = 0          # steps the session stopped waiting for
        self.late = 0               # abandoned steps that came back later (result thrown away)
        self.started = 0
        self.skipped_after_end = 0  # queued steps never started because the session had ended
        # The gate is held from now until the thread has ended: no disarm reopens it under it.
        input_gate.hold(self.session)
        self._thread = threading.Thread(target=self._run_thread, name="live-session-step", daemon=True)
        self._thread.start()

    def _run_thread(self) -> None:
        from app.runtime import input_gate

        input_gate.mark_thread(self.session, read_only=self.read_only)
        try:
            self._loop()
        finally:
            input_gate.unmark_thread()
            input_gate.release(self.session)

    def alive(self) -> bool:
        return self._thread.is_alive()

    def rest(self, timeout: float) -> bool:
        """Wait (bounded) for the thread to end after stop(); True when it has."""
        self._thread.join(max(0.0, float(timeout)))
        return not self._thread.is_alive()

    def submit(self, fn) -> dict:
        box = {"fn": fn, "done": threading.Event(), "abandoned": False}
        self._q.put(box)
        return box

    def abandon(self, box: dict) -> None:
        with self._lock:
            if not box["abandoned"]:
                box["abandoned"] = True
                self.abandoned += 1
                if box["done"].is_set():
                    self.late += 1          # it had just come back: still not used
                    box.pop("value", None)
                    box.pop("error", None)

    def _loop(self) -> None:
        while True:
            box = self._q.get()
            if box is None:
                return
            from app.runtime import input_gate

            with self._lock:
                if box["abandoned"]:
                    box["done"].set()
                    continue                # never started once the session gave up on it
                if self.session in input_gate._REVOKED:
                    self.skipped_after_end += 1
                    box["error"] = input_gate.OwnerInterrupt("session_ended")
                    box["done"].set()
                    continue                # the session ended: nothing more starts
                self.started += 1
            value, error = None, None
            try:
                value = box["fn"]()
            except BaseException as exc:  # noqa: BLE001 - handed to the waiting session as it is
                error = exc
            with self._lock:
                if box["abandoned"]:
                    self.late += 1          # came back after the session stopped: thrown away
                else:
                    if error is not None:
                        box["error"] = error
                    else:
                        box["value"] = value
                box["done"].set()

    def stop(self) -> None:
        self._q.put(None)


class Session:
    """Holds the conditions for one approved live session (scope: SCOPES)."""

    def __init__(self, server_base: str, *, run_dir, scope: str, read_only: bool = False, paths=None,
                 input_policy=None):
        from app.runtime import input_gate

        self.started = time.time()                 # a window's process must be younger than this
        self.approved_paths = {str(x) for x in paths} if paths else set()
        self.windows: dict[str, dict] = {}          # handle -> what it was when this session opened it
        self.profiles: set[str] = set()
        self.expected_path = ""
        self.unreadable_addresses = 0
        self.cleanup_report: list[dict] = []
        self.cleaned = False
        if scope not in SCOPES:
            raise GuardViolation(f"unknown_scope:{scope}")
        if os.environ.get("XIAOYAN_FORCE_FERNET") != "1":
            raise GuardViolation("key_store_not_isolated")
        self.run_dir, self.scope = Path(run_dir), scope
        self.times: dict[str, float] = {}
        self.approval = _take_approval(self.run_dir, scope)
        self.times["approval_granted"] = float(self.approval.get("granted_at") or 0)
        self.times["approval_taken"] = float(self.approval.get("used_at") or time.time())
        self.server_base = server_base
        self.session_id = f"{scope}:{self.approval['token'][:6]}"
        self.read_only = bool(read_only)
        try:
            # A policy (input_gate.InputPolicy, or a function of this session that makes one)
            # limits what an input-capable session may send; a read-only session needs none.
            policy = input_policy(self) if callable(input_policy) else input_policy
            input_gate.arm(session=self.session_id, mode="read_only" if read_only else "normal",
                           policy=policy)
        except input_gate.GateSealed as exc:
            # A worker of an earlier session may still run in this process: never opened again.
            _end_approval(self.run_dir, self.approval["token"], "refused", f"gate_sealed:{exc}")
            raise GuardViolation(f"gate_sealed:{exc}") from None
        self.times["gate_armed"] = time.time()
        self.watch = self._new_watch()
        if not self.watch.start():
            input_gate.halt("owner_watch_unavailable")
            _end_approval(self.run_dir, self.approval["token"], "refused", "owner_watch_unavailable")
            raise GuardViolation(f"owner_watch_unavailable:{self.watch.failed}")
        block_outside_network()
        self.times["network_blocked"] = time.time()
        self.owners = owners_browser_windows()
        self.times["owner_windows_listed"] = time.time()
        self.job_handle = ""
        self.ended = ""
        self.termination = ""                     # one of session_record.TERMINATIONS once ended
        self.completed_declared = False           # only the runner's own word makes it "completed"
        self.failure = ""
        self.record_error = ""
        self.unresolved: list[dict] = []
        self.isolation_failures: list[dict] = []   # launches refused or not proven (reasons only)
        self.not_adopted = 0                       # windows naming our profile, not our process
        self._not_adopted: set[str] = set()
        self.gate_after_close = ""
        self.launches: list[dict] = []
        self.worker = self._new_worker(self.session_id, self.read_only)

    @staticmethod
    def _new_worker(session_id: str = "", read_only: bool = False) -> StepWorker:
        return StepWorker(session_id, read_only=read_only)

    @staticmethod
    def _new_watch() -> "OwnerWatch":
        return OwnerWatch()

    def diagnostics(self) -> dict:
        """What happened when, in milliseconds after the approval was taken, plus what the watch
        saw - categories and relative times only."""
        t0 = self.times.get("approval_taken") or 0.0
        times = {**self.times, **{k: v for k, v in getattr(self.watch, "times", {}).items()}}
        order = ("approval_granted", "approval_taken", "gate_armed", "watch_armed", "hooks_installed",
                 "baseline_at", "network_blocked", "owner_windows_listed", "first_check", "stopped")
        timeline = {k: round((times[k] - t0) * 1000.0, 1) for k in order if times.get(k)}
        rep = self.watch.report() if hasattr(self.watch, "report") else {}
        return {"timeline_ms": timeline, **rep,
                "isolation": {"failures": list(getattr(self, "isolation_failures", [])),
                              "windows_not_adopted": int(getattr(self, "not_adopted", 0))}}

    def _pages(self) -> LocalPages:
        paths = self.approved_paths or ({self.expected_path} if self.expected_path else set())
        if not paths:
            raise GuardViolation("job_window_without_a_known_address")
        return LocalPages.of_server(self.server_base, paths)

    def open_isolated(self, where: str, url: str, *, profile_root: str) -> str:
        """Open ONE window of the session's own (tests/integration/isolated_browser) in a fresh
        profile under `profile_root`, at `url`. The window is the session's only once its
        process is proven to be the one this launch started; anything else - Chrome handing
        the launch to a browser already running, a different profile or program, a window of
        unclear ownership - ends the session (GuardViolation). Never retried, never another
        configuration. Windows proven this launch's own are kept for cleanup either way."""
        from tests.integration import isolated_browser as iso

        try:
            profile = iso.next_profile(str(profile_root))
        except iso.IsolationError as err:
            self.isolation_failures.append({"where": where, "reason": err.reason, "stage": "before_launch"})
            raise GuardViolation(f"{where}: isolation_failed:{err.reason}") from None
        res = self.step(where, lambda: self._launch_isolated(profile, url))
        if not res.get("ok"):
            for h in res.get("own_windows") or []:
                ident = self._identity(str(h))
                if ident.get("exists"):
                    self.windows[str(h)] = {
                        "at_open": ident, "profile_dir": str(res.get("profile") or profile), "closed": False,
                        "proof": iso.proof_of(str(h), ident, profile=str(res.get("profile") or profile),
                                              exe=str(ident.get("image") or ""), launched_at=self.started)}
            self.isolation_failures.append({"where": where, "reason": str(res.get("reason") or ""),
                                            "stage": str(res.get("stage") or ""),
                                            "foreign_windows_left_alone": int(res.get("foreign_windows") or 0)})
            raise GuardViolation(f"{where}: isolation_failed:{res.get('reason')}")
        self.opened(res["handle"], url=res.get("url", ""), profile_dir=res["profile"], proof=res["proof"])
        return res["handle"]

    def _launch_isolated(self, profile: str, url: str) -> dict:
        from tests.integration import isolated_browser as iso

        return iso.open_window(profile, url=url, run_dir=str(self.run_dir), owners=self.owners,
                               should_stop=self.watch.active.is_set)

    def opened(self, handle: str, *, url: str = "", profile_dir: str = "", proof: dict | None = None) -> None:
        """A window the session itself opened, at `url`, with `profile_dir`. It becomes the
        session's ONLY with `proof` from the isolated launch (tests/integration/isolated_browser),
        and only while the window is still owned by that very process with that profile: an
        unproven window is not recorded, not used and never closed (it may be the owner's). What
        it is now (process, start time, program, profile) is written down so that only this
        very window can later be closed."""
        from urllib.parse import urlsplit

        from tests.integration import isolated_browser as iso

        if str(handle) in self.owners:
            raise GuardViolation("job_window_is_an_owner_window")
        ident = self._identity(str(handle))
        ok, why = iso.still_ours(proof, ident)
        if ok and str((proof or {}).get("handle")) != str(handle):
            ok, why = False, "proof_is_for_another_window"
        if ok and _norm_path(str(proof.get("profile") or "")) != _norm_path(str(profile_dir or "")):
            ok, why = False, "proof_is_for_another_profile"
        if ok and not _inside(str(profile_dir), self.run_dir):
            ok, why = False, "profile_not_inside_the_run_folder"
        if not ok:
            self.isolation_failures.append({"where": "opened", "reason": why, "stage": "ownership"})
            raise GuardViolation(f"job_window_not_proven_isolated:{why}")
        self.job_handle = str(handle)
        self.windows[str(handle)] = {"at_open": ident, "profile_dir": str(profile_dir or ""),
                                     "closed": False, "proof": dict(proof)}
        if profile_dir:
            self.profiles.add(str(profile_dir))
        path = urlsplit(str(url or "")).path if url else ""
        if path and self.approved_paths and path not in self.approved_paths:
            raise GuardViolation(f"job_window_opened_at_an_unapproved_path:{path[:40]}")
        self.expected_path = path
        if url:
            ok, why = judge_address(str(url), self._pages(), scheme_shown=True, expected_path=path)
            if not ok:
                raise GuardViolation(f"job_window_opened_outside_the_local_pages:{why}")

    @staticmethod
    def _identity(handle: str) -> dict:
        return window_identity(handle)

    def _halt_if_owner(self, where: str) -> None:
        if self.watch.active.is_set() or self.ended == "interrupted_by_owner":
            self.interrupted(f"{where}: owner_input ({self.watch.signal})")
            raise OwnerActive(f"{where}: 偵測到鍵盤或滑鼠輸入（{self.watch.signal}）")
        if self.ended:
            raise GuardViolation(f"{where}: session_already_ended:{self.ended}")

    def _run(self, where: str, fn):
        """Run `fn` on the session's worker and wait for it OR the owner's flag, whichever is
        first. On the flag: stop waiting at once, abandon the step (its result, whenever it
        comes, is thrown away), end the session. Never retried."""
        box = self.worker.submit(fn)
        while not box["done"].wait(STEP_POLL_S):
            if self.watch.active.is_set():
                self.worker.abandon(box)
                self._halt_if_owner(f"{where}（進行中）")
        if self.watch.active.is_set():
            # It came back, but after the owner stepped in: not used.
            self.worker.abandon(box)
            self._halt_if_owner(f"{where}（完成時）")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def step(self, where: str, fn):
        """One operation of the session: checked first, run on the worker, stopped at once."""
        self.check(where)
        return self._run(where, fn)

    def pause(self, seconds: float, where: str) -> None:
        """A wait the owner's flag ends at once."""
        self._halt_if_owner(where)
        if self.watch.active.wait(max(0.0, float(seconds))):
            self._halt_if_owner(where)

    def check(self, where: str) -> None:
        """Before every operation."""
        self.times.setdefault("first_check", time.time())
        self._halt_if_owner(where)
        if not self.job_handle:
            return
        from app.browser import runtime_router
        from app.browser import windows_uia_bridge as bridge

        win = runtime_router._window_we_work_in() or {}
        if str(win.get("window_handle") or "") != self.job_handle or self.job_handle in self.owners:
            raise GuardViolation(f"{where}: window_in_use_is_not_the_job_window")
        handle = self.job_handle
        # Still the very window the isolated launch proved: same process, start time, program
        # and profile. Anything else - gone, a reused handle, unreadable - stops the session.
        from tests.integration import isolated_browser as iso

        ok, why = iso.still_ours((self.windows.get(handle) or {}).get("proof"), self._identity(handle))
        if not ok:
            raise GuardViolation(f"{where}: job_window_ownership_lost:{why}")
        bar = self._run(where, lambda: bridge.address_bar_url(handle)) or {}
        shown = str(bar.get("shown") if "shown" in bar else bar.get("url") or "")
        ok, why = judge_address(shown, self._pages(), scheme_shown=bar.get("scheme_shown"),
                                expected_path=self.expected_path)
        if why == "address_unreadable":
            self.unreadable_addresses += 1
        if not ok:
            # The address itself is not kept: only why it was refused (a host, a path at most).
            raise GuardViolation(f"{where}: job_window_left_the_local_page:{why}")

    def close_window(self, handle: str) -> dict:
        """Close one window the session opened - only once it is proven to be its own. Never a
        key or a click: a WM_CLOSE to that window, so it works after the gate has stopped."""
        from app.browser import runtime_router

        h = str(handle)
        rec = self.windows.get(h)
        if rec and rec.get("closed"):
            return {"window": "job", "closed": True, "why": "already_closed"}
        now = self._identity(h)
        programs = {str(x.get("exe") or "") for x in self._our_launches()} - {""}
        ok, why = may_close(h, at_open=(rec or {}).get("at_open"), now=now, owners=self.owners,
                            profile_dir=(rec or {}).get("profile_dir", ""), run_dir=self.run_dir,
                            session_started=self.started, programs=programs, proof=(rec or {}).get("proof"))
        if why == "window_gone":
            if rec:
                rec["closed"] = True
            out = {"window": "job", "closed": True, "why": "already_gone"}
        elif not ok:
            out = {"window": "job", "closed": False, "left_untouched": True, "why": why}
        else:
            closed = bool(self._send_close(h))
            if rec:
                rec["closed"] = closed
            out = {"window": "job", "closed": closed, "why": "ok" if closed else "still_open_after_close"}
        # The window stays pinned (runtime_router): with it gone, an unpinned runtime would pick
        # one of the owner's browser windows for whatever came next.
        if h == self.job_handle:
            # No job window until the next one is opened: the check before opening it must not
            # look for the window just closed (it would read as 「not the job window」).
            self.job_handle, self.expected_path = "", ""
        self.cleanup_report.append(out)
        return out

    @staticmethod
    def _send_close(handle: str) -> bool:
        from app.browser import job_window

        return job_window.close_window(handle)

    def _windows_of_our_profiles(self) -> list[str]:
        """Windows not recorded at opening (an open that timed out and appeared later) whose
        process runs one of this session's profiles. Read only."""
        from app.desktop.drivers import windows_uia as wd

        from tests.integration import isolated_browser as iso

        # Only the very processes this session launched (pid AND start time): a window of
        # another process that merely names one of our profiles is not taken as ours.
        launched = {int(x.get("pid") or 0): float(x.get("started") or 0.0) for x in self._our_launches()}
        if not self.profiles:
            return []
        found = []
        for w in wd.list_windows(max_windows=400):
            h = str(w.get("window_handle") or "")
            if not h or h in self.windows or h in self.owners:
                continue
            ident = self._identity(h)
            used = profile_in(str(ident.get("command_line") or ""))
            if not used or not any(_norm_path(used) == _norm_path(p) for p in self.profiles):
                continue
            pid, started = int(ident.get("pid") or 0), float(ident.get("started") or 0.0)
            proven = _absolute(used) and pid in launched and bool(launched[pid]) \
                and abs(launched[pid] - started) <= iso.SAME_START_S
            if not proven:
                # Named for our profile, not our launched process: never ours, never closed,
                # reported once (by a count, no handle or path) as unresolved.
                if h not in self._not_adopted:
                    self._not_adopted.add(h)
                    self.not_adopted += 1
                continue
            self.windows[h] = {"at_open": ident, "profile_dir": used, "closed": False, "found_later": True,
                               "proof": iso.proof_of(h, ident, profile=used, exe=str(ident.get("image") or ""),
                                                     launched_at=self.started)}
            found.append(h)
        return found

    def _our_launches(self) -> list[dict]:
        """Browser processes started (job_window.LAUNCHES) since this session began, for one of
        its profiles - including any a step it gave up on started."""
        from app.browser import job_window

        out = []
        for x in job_window.launches_since(self.started - START_TOLERANCE_S):
            prof = str(x.get("profile_dir") or "")
            if prof and _inside(prof, self.run_dir):
                self.profiles.add(prof)
                out.append(x)
        return out

    def _launch_status(self, launch: dict) -> dict:
        """Is a launched process still running, and is it provably this session's (same program,
        started after the session, the run's isolated profile)? Read only; nothing is ended."""
        ident = self._process_identity(int(launch.get("pid") or 0))
        if not ident.get("exists"):
            return {"process": "launched", "running": False}
        cmd = str(ident.get("command_line") or "")
        ours = bool(ident.get("started") and ident["started"] >= self.started - START_TOLERANCE_S
                    and str(ident.get("image") or "").lower().endswith(".exe")
                    and profile_in(cmd) and _norm_path(profile_in(cmd)) == _norm_path(launch.get("profile_dir") or ""))
        return {"process": "launched", "running": True, "provably_ours": ours}

    @staticmethod
    def _process_identity(pid: int) -> dict:
        from app.bootstrap import procs

        if pid <= 0:
            return {"exists": False}
        started = procs.creation_time(pid)
        if not started:
            return {"exists": False}
        return {"exists": True, "started": started, "image": procs.image_path(pid),
                "command_line": procs.command_line(pid)}

    def _sweep_and_close(self) -> None:
        try:
            self._windows_of_our_profiles()
        except Exception as exc:  # noqa: BLE001 - the windows already known are still closed
            self.cleanup_report.append({"window": "search", "closed": False, "why": f"search_failed:{type(exc).__name__}"})
        for h, rec in list(self.windows.items()):
            if rec.get("closed") or rec.get("left_untouched"):
                continue
            try:
                out = self.close_window(h)
                if not out.get("closed"):
                    rec["left_untouched"] = True
            except BaseException as exc:  # noqa: BLE001 - one window's failure must not stop the others
                rec["left_untouched"] = True
                self.cleanup_report.append({"window": "job", "closed": False, "left_untouched": True,
                                            "why": f"error:{type(exc).__name__}"})

    def cleanup_windows(self, *, worker_ended: bool = True) -> list[dict]:
        """Close every window this session opened, however it ended - each proven first - and
        look again for windows that appear late (a launch a step started). What cannot be closed
        or proven is reported in `unresolved`, never called cleaned up."""
        if self.cleaned:
            return self.cleanup_report
        self.cleaned = True
        self._sweep_and_close()
        launches = self._our_launches()
        self.launches = launches
        if launches:
            # A launched browser can show its window a few seconds after the step that started
            # it ended (or was given up on): look again until LATE_WINDOW_S after the last launch.
            last = max(float(x.get("at") or 0) for x in launches)
            while time.time() < last + LATE_WINDOW_S:
                time.sleep(LATE_LOOK_EVERY_S)
                self._sweep_and_close()
            self._sweep_and_close()
        for h, rec in self.windows.items():
            if not rec.get("closed"):
                self.unresolved.append({"kind": "window", "why": "left_untouched_or_not_closed"})
        if self.not_adopted:
            self.unresolved.append({"kind": "window", "why": "names_our_profile_not_our_process",
                                    "count": int(self.not_adopted)})
        for x in launches:
            status = self._launch_status(x)
            if status.get("running"):
                # Its windows were closed (or there were none); the process is left alone.
                self.unresolved.append({"kind": "process", **status})
        if not worker_ended:
            self.unresolved.append({"kind": "worker", "why": "still_running_after_wait",
                                    "note": "a window it is opening may still appear; the gate stays sealed"})
        return self.cleanup_report

    def _record_end(self, state: str, why: str = "", detail: dict | None = None, termination: str = "") -> None:
        """Write how the session ended. A record that cannot be written (the disk refused it)
        does not keep the session from ending: it is said in `record_error`, and the approval
        stays spent - it was marked used on disk when the session took it."""
        try:
            _end_approval(self.run_dir, self.approval["token"], state, why, detail, termination=termination)
        except Exception as exc:  # noqa: BLE001 - the session still ends; nothing is retried
            self.record_error = f"{state}:{type(exc).__name__}: {str(exc)[:120]}"

    def mark_completed(self) -> None:
        """The runner went through every scenario: the session may end as completed. Without
        this, a session that is just closed ended without saying how (uncertain_termination) -
        a Ctrl-C while the first window opened was recorded as completed (2026-11-30)."""
        self.completed_declared = True

    def _end_as(self, termination: str, why: str = "", detail: dict | None = None) -> None:
        """Set the ending once; the gate is halted and the session revoked first."""
        if self.ended:
            return
        self.ended = termination
        self.termination = termination
        self._revoke()
        self._record_end(APPROVAL_STATE_OF[termination], why, detail, termination=termination)

    def launcher_interrupted(self, why: str) -> None:
        """Ctrl-C / Ctrl-Break / a stop from the launcher - not the owner's input. The approval
        is spent (aborted); nothing is retried or resumed."""
        self._end_as("interrupted_by_launcher", why)

    def _revoke(self) -> None:
        """From this instant the session's worker thread can do nothing (input_gate.revoke)."""
        from app.runtime import input_gate

        input_gate.halt(self.ended or "session_ended")
        input_gate.revoke(self.session_id)

    def failed(self, why: str, *, termination: str = "failed_runtime") -> None:
        """The session could not go on (results not saved, an error; or, before any task input,
        a check it failed - failed_preflight): the approval is spent and recorded as failed or
        refused - never as completed. Nothing is retried."""
        if not self.ended:
            self.failure = str(why)[:200]
            self._end_as(termination if termination in ("failed_runtime", "failed_preflight") else "failed_runtime",
                         self.failure)

    def step_counts(self) -> dict:
        w = self.worker
        return {"started": w.started, "abandoned": w.abandoned, "late_results_discarded": w.late,
                "skipped_after_end": getattr(w, "skipped_after_end", 0)}

    def interrupted(self, why: str) -> None:
        """The owner stepped in: the approval is spent; nothing runs here again until a new one."""
        if not self.ended:
            try:
                detail = self.diagnostics()
                detail.pop("diary", None)                         # the report keeps the diary
            except Exception as exc:  # noqa: BLE001 - the record of the stop must still be written
                detail = {"diagnostics_error": type(exc).__name__}
            self._end_as("interrupted_by_owner", why, detail)

    def close(self) -> None:
        """End the session. In this order: nothing more may act (the gate halted, the session
        revoked); the worker is asked to end and waited for, bounded; the windows are cleaned up
        (after the worker when it ended); how it ended is recorded; and only then the gate is
        disarmed - which it refuses, staying sealed, while the worker may still run."""
        from app.runtime import input_gate

        if self.watch.active.is_set():
            self.interrupted("owner_input")
        if not self.ended:
            # Decided BEFORE the cleanup, so nothing the cleanup does (or fails to do) changes it:
            # completed only on the runner's word, otherwise it ended without saying how.
            self._end_as("completed" if self.completed_declared else "uncertain_termination",
                         "" if self.completed_declared else "closed_without_a_declared_end")
        input_gate.halt(self.ended or "session_closed")
        input_gate.revoke(self.session_id)
        try:
            self.worker.stop()
        except Exception:  # noqa: BLE001
            pass
        worker_ended = False
        try:
            worker_ended = self.worker.rest(WORKER_REST_S)
        except Exception:  # noqa: BLE001 - not knowing is not ended
            worker_ended = False
        try:
            self.cleanup_windows(worker_ended=worker_ended)
        except BaseException as exc:  # noqa: BLE001 - the session must still end and be recorded
            self.cleanup_report.append({"window": "all", "closed": False, "why": f"error:{type(exc).__name__}"})
            self.unresolved.append({"kind": "cleanup", "why": f"error:{type(exc).__name__}"})
        try:
            self.watch.stop()
        except Exception:  # noqa: BLE001
            pass
        self.gate_after_close = "disarmed" if input_gate.disarm() else "sealed_worker_still_running"
