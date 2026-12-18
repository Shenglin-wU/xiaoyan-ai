"""The owner-input watch of a live session, after the read-only run of 2026-11-28 stopped 0.06 s
in (owner: find the cause before another run; never weaken the gate). All offline: the hook's
events and the system's last-input times are handed in by the test; nothing is hooked, nothing
is sent to the desktop.

What must hold:
  - an input whose own time stamp is before arming is written down, not taken for a new one;
  - any input after arming stops the session unless it is provably 小言's own (injected AND
    tagged, in a session allowed to send input) - another program's injected input stops it too;
  - the backup (last-input time) stops it when the hook missed an input, and never because of an
    input the hook saw or one from before arming;
  - a second signal changes nothing; the first one is what is reported;
  - an interruption in the middle of an operation lets nothing pending out;
  - what is recorded is a category, a verdict and relative times - never a key or a position."""

from __future__ import annotations

import ctypes
import json
import time

import pytest

from app.runtime import input_gate as gate
from tests.integration import live_session_guard as guard


@pytest.fixture(autouse=True)
def _fresh_gate():
    gate.disarm()
    yield
    gate.disarm()


ARMED = 1_000_000                       # an arbitrary tick for "the moment the watch was armed"
MOVE, LDOWN, KEYDOWN = 0x0200, 0x0201, 0x0100


def _watch(mode="read_only"):
    gate.arm(session="t", mode=mode)
    w = guard.OwnerWatch()
    w.armed_tick = ARMED
    return w


# ---- the pure judgment -------------------------------------------------------------------------
def test_the_tick_clock_wraps():
    assert guard.tick_diff(5, 0xFFFFFFF0) == 21 and guard.tick_diff(0xFFFFFFF0, 5) == -21


@pytest.mark.parametrize("kind,msg,flags,extra,mode,verdict,stops", [
    ("mouse", MOVE, 0, 0, "read_only", "owner", True),                                   # a hand on the mouse
    ("keyboard", KEYDOWN, 0, 0, "normal", "owner", True),
    ("mouse", MOVE, 0, 0xFF515780, "read_only", "owner", True),                          # pen / touch
    ("mouse", LDOWN, 0x1, 0, "read_only", "injected_by_another_program", True),          # a remote tool
    ("keyboard", KEYDOWN, 0x10 | 0x2, 0, "normal", "injected_by_another_program", True),  # on-screen keyboard
    ("mouse", LDOWN, 0x1, gate.OWN_INPUT_TAG, "normal", "ours", False),                  # 小言's own click
    ("keyboard", KEYDOWN, 0x10, gate.OWN_INPUT_TAG, "normal", "ours", False),
    ("mouse", LDOWN, 0x1, gate.OWN_INPUT_TAG, "read_only", "tagged_input_in_read_only", True),
    ("mouse", LDOWN, 0, gate.OWN_INPUT_TAG, "normal", "owner", True),                    # the tag without the flag
])
def test_every_input_after_arming_stops_unless_it_is_provably_ours(kind, msg, flags, extra, mode, verdict, stops):
    ev = guard.classify(kind, msg, flags, extra, ARMED + 30, ARMED, mode, True)
    assert (ev["verdict"], ev["stops"]) == (verdict, stops)


def test_an_input_from_before_arming_is_not_an_interruption():
    """The owner's Enter that sent the approval, stamped before arming, reaching the hook late."""
    ev = guard.classify("keyboard", KEYDOWN, 0, 0, ARMED - 40, ARMED, "read_only", True)
    assert ev["verdict"] == "before_arming" and not ev["stops"] and ev["rel_ms"] == -40


def test_an_input_in_the_same_tick_as_arming_counts():
    assert guard.classify("mouse", MOVE, 0, 0, ARMED, ARMED, "read_only", True)["stops"]


# ---- the watch, fed events as the hook would --------------------------------------------------
def test_approval_just_before_arming_then_nothing():
    w = _watch()
    w.on_event("keyboard", KEYDOWN, 0, 0, ARMED - 300)          # Enter down
    w.on_event("keyboard", 0x0101, 0, 0, ARMED - 200)           # Enter up
    assert not w.active.is_set() and not gate.halted()
    assert w.counts == {"keyboard/before_arming": 2}


def test_the_owners_input_after_arming_stops_at_once_and_says_what_it_was():
    w = _watch()
    w.on_event("mouse", MOVE, 0, 0, ARMED + 12, (500, 400))
    assert w.active.is_set() and gate.halted()
    assert w.signal == "hook:mouse_move:owner"
    assert w.stop_event["rel_ms"] == 12 and w.stop_event["gate_armed"] is True


def test_xiaoyans_own_input_does_not_stop_a_session_that_may_send_input():
    w = _watch(mode="normal")
    w.on_event("mouse", LDOWN, 0x1, gate.OWN_INPUT_TAG, ARMED + 5)
    w.on_event("keyboard", KEYDOWN, 0x10, gate.OWN_INPUT_TAG, ARMED + 6)
    assert not w.active.is_set() and w.counts == {"mouse_button/ours": 1, "keyboard/ours": 1}


def test_another_programs_injected_input_stops_the_session():
    w = _watch(mode="normal")
    w.on_event("keyboard", KEYDOWN, 0x10, 0, ARMED + 5)
    assert w.active.is_set() and w.signal == "hook:keyboard:injected_by_another_program"


def test_an_unreadable_event_is_taken_for_the_owners(monkeypatch):
    w = _watch()

    def boom(*a, **k):
        raise ValueError("unreadable")
    monkeypatch.setattr(w, "on_event", boom)
    try:
        w.on_event("mouse", MOVE, 0, 0, ARMED)
    except ValueError:
        w.real_input("hook:unreadable")                       # what the callback does
    assert w.active.is_set()


def test_a_second_signal_does_not_replace_the_first():
    w = _watch()
    w.on_event("keyboard", KEYDOWN, 0, 0, ARMED + 1)
    first = (w.signal, dict(w.stop_event), gate.state()["halted_at"])
    w.on_event("mouse", MOVE, 0, 0, ARMED + 2, (1, 1))
    w.real_input("last_input_time:hook_missed", {"verdict": "hook_missed"})
    assert (w.signal, w.stop_event, gate.state()["halted_at"]) == first
    assert w.counts["later_signal/last_input_time"] == 1


def test_whether_the_pointer_moved_is_kept_never_where():
    w = _watch(mode="normal")
    w._last_pt = (100, 100)
    ev1 = w.on_event("mouse", MOVE, 0x1, gate.OWN_INPUT_TAG, ARMED + 1, (100, 100))
    ev2 = w.on_event("mouse", MOVE, 0x1, gate.OWN_INPUT_TAG, ARMED + 2, (101, 100))
    assert ev1["moved"] is False and ev2["moved"] is True
    text = json.dumps(w.report())
    assert "100" not in text and "101" not in text


# ---- the backup: the system's last-input time -------------------------------------------------
def _poll(w, ticks, wait_s=0.0):
    pending: dict = {}
    for t in ticks:
        w.poll_once(t, pending)
    if wait_s:
        time.sleep(wait_s)
        w.poll_once(ticks[-1], pending)
    return pending


def test_the_backup_ignores_input_from_before_arming():
    w = _watch()
    _poll(w, [ARMED - 5000, ARMED - 1], wait_s=guard.HOOK_GRACE_S + 0.05)
    assert not w.active.is_set()


def test_the_backup_ignores_input_the_hook_saw():
    w = _watch(mode="normal")
    w.on_event("mouse", LDOWN, 0x1, gate.OWN_INPUT_TAG, ARMED + 40)
    _poll(w, [ARMED + 40], wait_s=guard.HOOK_GRACE_S + 0.05)
    assert not w.active.is_set()


def test_the_backup_gives_the_hook_its_moment_then_stops():
    w = _watch()
    pending = _poll(w, [ARMED + 40])
    assert pending and not w.active.is_set()                    # not yet: the hook may be a moment late
    time.sleep(guard.HOOK_GRACE_S + 0.05)
    w.poll_once(ARMED + 40, pending)
    assert w.active.is_set() and w.signal == "last_input_time:hook_missed" and gate.halted()


def test_a_hook_report_inside_the_grace_explains_it():
    w = _watch()
    pending = _poll(w, [ARMED + 40])
    w.on_event("mouse", MOVE, 0x1, gate.OWN_INPUT_TAG, ARMED + 40)   # (not ours in read-only: stops)
    assert w.signal == "hook:mouse_move:tagged_input_in_read_only"
    w2 = _watch(mode="normal")
    pending = _poll(w2, [ARMED + 40])
    w2.on_event("mouse", LDOWN, 0x1, gate.OWN_INPUT_TAG, ARMED + 41)
    time.sleep(guard.HOOK_GRACE_S + 0.05)
    w2.poll_once(ARMED + 41, pending)
    assert not w2.active.is_set() and not pending


def test_a_dead_hook_under_a_busy_owner_is_still_noticed():
    """New input every poll must not keep restarting the hook's grace."""
    w = _watch()
    pending: dict = {}
    end = time.monotonic() + guard.HOOK_GRACE_S + 0.3
    tick = ARMED + 10
    while time.monotonic() < end and not w.active.is_set():
        w.poll_once(tick, pending)
        tick += 50
        time.sleep(0.05)
    assert w.active.is_set() and w.signal == "last_input_time:hook_missed"


def test_a_pointer_move_of_ours_needs_no_hook_event():
    """SetCursorPos produces no low-level event; the gate's own record explains it."""
    w = _watch(mode="normal")
    gate.dispatch("pointer_move", "10,20", lambda: 1)
    now = guard.OwnerWatch._now_tick()
    _poll(w, [now], wait_s=0.0)
    w.armed_tick = now - 100
    pending: dict = {}
    w.poll_once(now, pending)
    time.sleep(guard.HOOK_GRACE_S + 0.05)
    w.poll_once(now, pending)
    assert not w.active.is_set()


def test_a_click_of_ours_the_hook_did_not_see_is_not_excused():
    """Only the SetCursorPos moves are excused by the ledger: a click must reach the hook."""
    w = _watch(mode="normal")
    now = guard.OwnerWatch._now_tick()
    w.armed_tick = now - 100
    gate.dispatch("mouse_button", "ours", lambda: None)
    pending: dict = {}
    w.poll_once(now, pending)
    time.sleep(guard.HOOK_GRACE_S + 0.05)
    w.poll_once(now, pending)
    assert w.active.is_set()


def test_no_input_after_arming_nothing_stops():
    w = _watch()
    pending: dict = {}
    for _ in range(8):
        w.poll_once(ARMED - 2000, pending)
        time.sleep(0.02)
    assert not w.active.is_set() and not gate.halted() and w.counts == {}


# ---- hook start-up order -----------------------------------------------------------------------
def test_arming_is_taken_before_the_hooks_and_the_backup_starts_after_them(monkeypatch):
    order = []
    w = guard.OwnerWatch()
    monkeypatch.setattr(w, "_arm", lambda: (order.append("arm"), setattr(w, "armed_tick", 7))[0])

    def fake_loop():
        order.append(("hooks", w.armed_tick))
        w.ready.set()
    monkeypatch.setattr(w, "_loop", fake_loop)
    monkeypatch.setattr(w, "_poll_last_input", lambda: order.append("poll"))
    monkeypatch.setattr(w, "_raw_loop", lambda: order.append("raw"))
    assert w.start()
    time.sleep(0.1)
    assert order[:2] == ["arm", ("hooks", 7)] and sorted(order[2:]) == ["poll", "raw"]


def test_a_watch_whose_hooks_failed_starts_no_backup_and_refuses(monkeypatch):
    w = guard.OwnerWatch()
    monkeypatch.setattr(w, "_loop", lambda: (setattr(w, "failed", "hook_unavailable:5"), w.ready.set()))
    assert w.start() is False and w._poller is None


# ---- an interruption in the middle of an operation ---------------------------------------------
def test_typing_cut_by_the_owner_through_the_watch(monkeypatch):
    from app.desktop.drivers import keyboard

    w = _watch(mode="normal")

    class U:
        sent: list = []

        def SendInput(self, n, arr, size):
            self.sent.append(int(arr[0].u.ki.dwExtraInfo))
            if len(self.sent) == 2:
                w.on_event("keyboard", KEYDOWN, 0, 0, ARMED + 90)      # the owner presses a key
            return n

        def GetForegroundWindow(self):
            return 0
    u = U()
    real = keyboard._structs()
    monkeypatch.setattr(keyboard, "_structs", lambda: (real[0], real[1], real[2], u))
    monkeypatch.setattr(keyboard, "_AVAILABLE", True)
    with pytest.raises(gate.OwnerInterrupt):
        keyboard.send_text("王小明你好")
    assert u.sent == [gate.OWN_INPUT_TAG] * 2                    # tagged as 小言's own; nothing after
    states = [r["state"] for r in gate.ledger()]
    assert states[:3] == [gate.DISPATCHED, gate.DISPATCHED, gate.NOT_DISPATCHED]
    assert any(r["state"] == gate.UNCERTAIN and "2/5" in r["why"] for r in gate.ledger())


def test_every_mouse_event_of_ours_carries_the_tag(monkeypatch):
    from app.desktop.drivers import mouse

    u = ctypes.windll.user32
    seen = []
    monkeypatch.setattr(mouse, "_AVAILABLE", True)
    monkeypatch.setattr(u, "SetCursorPos", lambda x, y: 1, raising=False)
    monkeypatch.setattr(u, "mouse_event", lambda f, dx, dy, data, extra: seen.append(extra), raising=False)
    monkeypatch.setattr(u, "GetDoubleClickTime", lambda: 500, raising=False)
    monkeypatch.setattr(mouse.time, "sleep", lambda s: None)
    mouse.click(1, 1)
    mouse.right_click(1, 1)
    mouse.double_click(1, 1)
    mouse.hover(1, 1)
    mouse.scroll(1, 1, -2)
    mouse.drag(1, 1, 5, 5)
    assert seen and set(seen) == {gate.OWN_INPUT_TAG}


# ---- the session's record of a stop ------------------------------------------------------------
@pytest.fixture
def session_parts(monkeypatch, tmp_path):
    monkeypatch.setattr(guard.OwnerWatch, "start", lambda self, timeout=5.0: (self._arm(), True)[1])
    monkeypatch.setattr(guard.OwnerWatch, "stop", lambda self: None)
    monkeypatch.setattr(guard, "block_outside_network", lambda: None)
    monkeypatch.setattr(guard, "owners_browser_windows", lambda: set())
    monkeypatch.setenv("XIAOYAN_FORCE_FERNET", "1")
    return tmp_path


def test_the_stop_record_holds_the_timeline_and_no_private_detail(session_parts, monkeypatch):
    run = session_parts
    monkeypatch.setenv(guard.APPROVAL_ENV, guard.grant(run, "read_only_uia", "可以，只讀的真機驗證"))
    s = guard.Session("http://127.0.0.1:1", run_dir=run, scope="read_only_uia", read_only=True)
    s.watch.on_event("keyboard", KEYDOWN, 0, 0, s.watch.armed_tick - 50)    # before arming: no stop
    s.check("first page")
    s.watch.on_event("mouse", MOVE, 0, 0, s.watch.armed_tick + 25, (321, 654))
    with pytest.raises(guard.OwnerActive, match="hook:mouse_move:owner"):
        s.check("second page")
    s.close()
    data = json.loads((run / "approvals.json").read_text(encoding="utf-8"))
    rec = data["interruptions"][-1]
    assert data["approvals"][-1]["state"] == "interrupted" and len(data["interruptions"]) == 1
    assert rec["signal"] == "hook:mouse_move:owner" and rec["stop_event"]["verdict"] == "owner"
    tl = rec["timeline_ms"]
    assert tl["approval_taken"] == 0 and tl["approval_granted"] <= 0
    assert tl["gate_armed"] <= tl["watch_armed"] <= tl["first_check"] <= tl["stopped"]
    assert rec["counts"] == {"keyboard/before_arming": 1, "mouse_move/owner": 1}
    text = json.dumps(rec, ensure_ascii=False)
    assert "321" not in text and "654" not in text and "diary" not in rec


def test_a_session_with_no_input_completes(session_parts, monkeypatch):
    run = session_parts
    monkeypatch.setenv(guard.APPROVAL_ENV, guard.grant(run, "read_only_uia", "可以"))
    s = guard.Session("http://127.0.0.1:1", run_dir=run, scope="read_only_uia", read_only=True)
    s.check("a page")
    s.mark_completed()                           # the runner's own word (2026-11-30 repair)
    s.close()
    data = json.loads((run / "approvals.json").read_text(encoding="utf-8"))
    assert data["approvals"][-1]["state"] == "completed" and not data["interruptions"]


def test_device_kinds_never_keep_the_name():
    assert guard.device_kind(r"\\?\ROOT#MOUSE#0000#{378de44c}") == "virtual"
    assert guard.device_kind(r"\\?\HID#VID_046D&PID_C077#7&1") == "hid"
    assert guard.device_kind("") == "no_device"
