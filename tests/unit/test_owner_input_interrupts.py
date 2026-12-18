"""The owner-input gate (owner, 2026-11-28): the moment the owner uses the computer during a live
session, NOTHING pending goes out - not the rest of a click, a text, a drag - every input is
recorded as dispatched / not_dispatched / uncertain, nothing is retried, and only a NEW approval
granted after the interruption opens a session again. All offline: fake SendInput, fake UIA."""

from __future__ import annotations

import ctypes
import json

import pytest

from app.browser import windows_uia_bridge as _bridge
from app.runtime import input_gate as gate

# conftest puts a refusal in place of this for unit tests; the real one is driven here over a
# fake UIA tree (taken at import, before the fixtures run).
_REAL_SET_VALUE = _bridge.set_page_element_value


@pytest.fixture(autouse=True)
def _fresh_gate():
    gate.disarm()
    yield
    gate.disarm()


# ---- the gate itself ------------------------------------------------------------------
def test_an_unarmed_gate_changes_nothing():
    calls = []
    assert gate.dispatch("key_press", "a", lambda: calls.append(1) or 7) == 7
    assert calls == [1] and gate.ledger() == []


def test_after_a_halt_nothing_pending_goes_out():
    gate.arm(session="t")
    calls = []
    gate.dispatch("mouse_button", "first", lambda: calls.append("first"))
    gate.halt("owner_input")
    with pytest.raises(gate.OwnerInterrupt):
        gate.dispatch("mouse_button", "second", lambda: calls.append("second"))
    assert calls == ["first"]
    assert [(r["detail"], r["state"]) for r in gate.ledger()] == [
        ("first", gate.DISPATCHED), ("second", gate.NOT_DISPATCHED)]


def test_the_interrupt_is_not_caught_by_ordinary_error_handling():
    """A failed press is caught by `except Exception` and tried another way; the owner's
    interrupt must pass straight through those blocks."""
    gate.arm(session="t")
    gate.halt()
    tried_another_way = []
    with pytest.raises(gate.OwnerInterrupt):
        try:
            gate.dispatch("uia_invoke", "x", lambda: None)
        except Exception:  # noqa: BLE001 - what callers do
            tried_another_way.append(1)
    assert tried_another_way == []


def test_a_read_only_session_refuses_every_input():
    gate.arm(session="t", mode="read_only")
    for kind in ("key_text", "pointer_move", "uia_invoke", "window_focus"):
        with pytest.raises(gate.OwnerInterrupt) as e:
            gate.dispatch(kind, "", lambda: pytest.fail("an input went out"))
        assert e.value.reason == "read_only_session"
    assert {r["state"] for r in gate.ledger()} == {gate.NOT_DISPATCHED}


def test_a_halt_stays_until_a_new_session_is_armed():
    gate.arm(session="a")
    gate.halt()
    assert gate.halted()
    gate.arm(session="b")
    assert not gate.halted() and gate.ledger() == []


def test_an_input_that_raised_or_partly_went_out_is_uncertain():
    gate.arm(session="t")
    with pytest.raises(OSError):
        gate.dispatch("uia_invoke", "boom", lambda: (_ for _ in ()).throw(OSError("COM")))
    gate.dispatch("key_press", "ctrl+v", lambda: 1, sent_ok=lambda n: True if n == 4 else (None if n else False))
    assert [r["state"] for r in gate.ledger()] == [gate.UNCERTAIN, gate.UNCERTAIN]


# ---- keyboard: a text stops at the owner's first key -----------------------------------
class _FakeUser32:
    def __init__(self, halt_after=None):
        self.sent, self.halt_after = [], halt_after

    def SendInput(self, n, arr, size):
        self.sent.append(n)
        if self.halt_after is not None and len(self.sent) == self.halt_after:
            gate.halt("owner_input")            # the owner's key lands while this one goes out
        return n

    def GetForegroundWindow(self):
        return 0


def test_typing_stops_at_the_owners_key_and_the_text_is_uncertain(monkeypatch):
    from app.desktop.drivers import keyboard

    fake = _FakeUser32(halt_after=3)
    real = keyboard._structs()
    monkeypatch.setattr(keyboard, "_structs", lambda: (real[0], real[1], real[2], fake))
    monkeypatch.setattr(keyboard, "_AVAILABLE", True)
    gate.arm(session="t")
    with pytest.raises(gate.OwnerInterrupt):
        keyboard.send_text("王小明你好")
    assert len(fake.sent) == 3                                   # the rest never went out
    states = [r["state"] for r in gate.ledger()]
    assert states[:3] == [gate.DISPATCHED] * 3 and states[3] == gate.NOT_DISPATCHED
    cut = [r for r in gate.ledger() if r["kind"] == "type_text"]
    assert cut and cut[0]["state"] == gate.UNCERTAIN and "3/5" in cut[0]["why"]


def test_a_key_combo_goes_out_whole_or_is_uncertain(monkeypatch):
    from app.desktop.drivers import keyboard

    class Half(_FakeUser32):
        def SendInput(self, n, arr, size):
            self.sent.append(n)
            return 1                                              # the system took only one event
    real = keyboard._structs()
    monkeypatch.setattr(keyboard, "_structs", lambda: (real[0], real[1], real[2], Half()))
    monkeypatch.setattr(keyboard, "_AVAILABLE", True)
    gate.arm(session="t")
    assert keyboard.press_key("ctrl+v") is False
    assert gate.ledger()[-1]["state"] == gate.UNCERTAIN


# ---- mouse: a click is never half sent, a pending click never goes out -------------------
@pytest.fixture
def mouse_calls(monkeypatch):
    from app.desktop.drivers import mouse

    calls = []
    u = ctypes.windll.user32
    monkeypatch.setattr(mouse, "_AVAILABLE", True)
    monkeypatch.setattr(u, "SetCursorPos", lambda x, y: calls.append(("move", x, y)) or 1, raising=False)
    monkeypatch.setattr(u, "mouse_event", lambda flags, *a: calls.append(("button", flags)) or None, raising=False)
    monkeypatch.setattr(u, "GetDoubleClickTime", lambda: 500, raising=False)
    return calls


def test_a_click_whose_pointer_moved_before_the_owner_stepped_in_is_not_pressed(monkeypatch, mouse_calls):
    from app.desktop.drivers import mouse

    u = ctypes.windll.user32
    monkeypatch.setattr(u, "SetCursorPos", lambda x, y: (mouse_calls.append(("move", x, y)), gate.halt())[0] or 1,
                        raising=False)
    gate.arm(session="t")
    with pytest.raises(gate.OwnerInterrupt):
        mouse.click(10, 20)
    assert ("button", mouse.MOUSEEVENTF_LEFTDOWN) not in mouse_calls        # the step had started: still not pressed
    assert [r["state"] for r in gate.ledger()] == [gate.DISPATCHED, gate.NOT_DISPATCHED]


def test_down_and_up_go_out_together(mouse_calls):
    from app.desktop.drivers import mouse

    gate.arm(session="t")
    assert mouse.click(10, 20)
    buttons = [c for c in mouse_calls if c[0] == "button"]
    assert buttons == [("button", mouse.MOUSEEVENTF_LEFTDOWN), ("button", mouse.MOUSEEVENTF_LEFTUP)]
    assert [r["kind"] for r in gate.ledger()] == ["pointer_move", "mouse_button"]


def test_a_double_click_cut_after_the_first_is_uncertain(monkeypatch, mouse_calls):
    from app.desktop.drivers import mouse

    monkeypatch.setattr(mouse.time, "sleep", lambda s: gate.halt())        # the owner, between the two
    gate.arm(session="t")
    with pytest.raises(gate.OwnerInterrupt):
        mouse.double_click(10, 20)
    assert sum(1 for c in mouse_calls if c == ("button", mouse.MOUSEEVENTF_LEFTDOWN)) == 1
    assert any(r["kind"] == "double_click" and r["state"] == gate.UNCERTAIN for r in gate.ledger())


def test_a_drag_cut_in_the_middle_lets_go_of_the_button_and_is_uncertain(monkeypatch, mouse_calls):
    from app.desktop.drivers import mouse

    moves = {"n": 0}

    def move(x, y):
        moves["n"] += 1
        mouse_calls.append(("move", x, y))
        if moves["n"] == 3:
            gate.halt()
        return 1

    monkeypatch.setattr(ctypes.windll.user32, "SetCursorPos", move, raising=False)
    monkeypatch.setattr(mouse.time, "sleep", lambda s: None)
    gate.arm(session="t")
    with pytest.raises(gate.OwnerInterrupt):
        mouse.drag(0, 0, 100, 100)
    assert mouse_calls[-1] == ("button", mouse.MOUSEEVENTF_LEFTUP)         # never left held down
    ledger = gate.ledger()
    assert any(r["kind"] == "drag" and r["state"] == gate.UNCERTAIN for r in ledger)
    assert ledger[-1]["why"] == "safety_release"


def test_scroll_stops_at_the_owners_input(monkeypatch, mouse_calls):
    from app.desktop.drivers import mouse

    monkeypatch.setattr(mouse.time, "sleep", lambda s: gate.halt())
    gate.arm(session="t")
    with pytest.raises(gate.OwnerInterrupt):
        mouse.scroll(10, 20, -5)
    assert sum(1 for c in mouse_calls if c[0] == "button") == 1
    assert any(r["kind"] == "scroll" and r["state"] == gate.UNCERTAIN for r in gate.ledger())


# ---- UIA: a press refused by the gate is never tried another way ------------------------
def test_a_halted_press_in_the_owners_browser_falls_back_to_nothing(monkeypatch):
    from app.browser import existing_browser_executor as uia_exec
    from app.browser import runtime_router as rr
    from app.browser import windows_uia_bridge as bridge
    from app.desktop import input_controller

    clicks = []
    monkeypatch.setattr(input_controller, "click_screen", lambda *a, **k: clicks.append(a) or {"success": True})
    monkeypatch.setattr(uia_exec, "focus", lambda *a, **k: {"foreground": True})
    monkeypatch.setattr(uia_exec, "verify_foreground", lambda h: {"window_title": "t"})
    monkeypatch.setattr(rr, "_action_gate_error", lambda *a, **k: None)
    monkeypatch.setattr(rr, "_page_names", lambda h: frozenset())

    def invoke(*a, **k):
        return gate.dispatch("uia_invoke", "save", lambda: pytest.fail("pressed after the halt"))

    monkeypatch.setattr(bridge, "invoke_page_element", invoke)
    gate.arm(session="t")
    gate.halt()
    with pytest.raises(gate.OwnerInterrupt):
        rr._click_accessibility_candidate(
            "1", {"source": "uia", "ref": "page:0:1#2", "role": "button", "name": "儲存",
                  "bounds": [10, 10, 60, 30], "clickable_point": [35, 20]}, {})
    assert clicks == []


def test_a_halted_fill_never_reaches_the_value(monkeypatch):
    """SetFocus refused: the value is never written by another route."""
    from app.browser import windows_uia_bridge as bridge
    from tests.unit.test_uia_identity_fix import EDIT, E, FakeUIA, _page

    field = E(EDIT, name="姓名", aid="name", rid="42,3,1", bounds=(10, 10, 110, 30))
    monkeypatch.setattr(bridge, "_uia", lambda: FakeUIA(_page(field)))
    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    written = []
    field.SetFocus = lambda: written.append("focus")
    field.GetCurrentPattern = lambda pid: written.append(("pattern", pid))
    gate.arm(session="t")
    gate.halt()
    with pytest.raises(gate.OwnerInterrupt):
        _REAL_SET_VALUE("1", {"role": "edit", "name": "姓名", "automation_id": "name", "runtime_id": "42,3,1",
                                 "bounds": [10, 10, 110, 30]}, "王小明")
    # Reading the field (is it a type-ahead?) is not an input; focus and the value are.
    assert "focus" not in written and ("pattern", 10002) not in written


# ---- approvals: one-time, spent by an interruption ----------------------------------------
@pytest.fixture
def session_parts(monkeypatch, tmp_path):
    from tests.integration import live_session_guard as guard

    monkeypatch.setattr(guard.OwnerWatch, "start", lambda self, timeout=5.0: True)
    monkeypatch.setattr(guard.OwnerWatch, "stop", lambda self: None)
    monkeypatch.setattr(guard, "block_outside_network", lambda: None)
    monkeypatch.setattr(guard, "owners_browser_windows", lambda: set())
    monkeypatch.setenv("XIAOYAN_FORCE_FERNET", "1")
    return guard, tmp_path


def test_no_approval_no_session(session_parts, monkeypatch):
    guard, run = session_parts
    monkeypatch.delenv(guard.APPROVAL_ENV, raising=False)
    with pytest.raises(guard.GuardViolation, match="not_approved"):
        guard.Session("http://127.0.0.1:1", run_dir=run, scope="read_only_uia", read_only=True)


def test_an_approval_is_for_one_scope_and_one_session(session_parts, monkeypatch):
    guard, run = session_parts
    token = guard.grant(run, "read_only_uia", "可以，只讀的真機驗證")
    monkeypatch.setenv(guard.APPROVAL_ENV, token)
    with pytest.raises(guard.GuardViolation, match="not_for_this_session"):
        guard.Session("http://127.0.0.1:1", run_dir=run, scope="heldout_42")
    s = guard.Session("http://127.0.0.1:1", run_dir=run, scope="read_only_uia", read_only=True)
    assert gate.state()["mode"] == "read_only"
    s.mark_completed()                           # the runner's own word (2026-11-30 repair)
    s.close()
    with pytest.raises(guard.GuardViolation, match="already_completed"):
        guard.Session("http://127.0.0.1:1", run_dir=run, scope="read_only_uia", read_only=True)


def test_an_interruption_spends_the_approval_and_needs_a_new_one(session_parts, monkeypatch):
    guard, run = session_parts
    old = guard.grant(run, "heldout_42", "核准保留測試")
    spare = guard.grant(run, "heldout_42", "預先多給一次")          # granted BEFORE the stop
    monkeypatch.setenv(guard.APPROVAL_ENV, old)
    s = guard.Session("http://127.0.0.1:1", run_dir=run, scope="heldout_42")
    s.watch.real_input()                                           # the owner touches the mouse
    assert gate.halted()
    with pytest.raises(guard.OwnerActive):
        s.check("next op")
    s.close()
    data = json.loads((run / "approvals.json").read_text(encoding="utf-8"))
    assert [a["state"] for a in data["approvals"]] == ["interrupted", "unused"] and data["interruptions"]
    monkeypatch.setenv(guard.APPROVAL_ENV, old)
    with pytest.raises(guard.GuardViolation, match="already_interrupted"):
        guard.Session("http://127.0.0.1:1", run_dir=run, scope="heldout_42")
    monkeypatch.setenv(guard.APPROVAL_ENV, spare)
    with pytest.raises(guard.GuardViolation, match="older_than_the_last_interruption"):
        guard.Session("http://127.0.0.1:1", run_dir=run, scope="heldout_42")
    fresh = guard.grant(run, "heldout_42", "可以，繼續跑")
    monkeypatch.setenv(guard.APPROVAL_ENV, fresh)
    guard.Session("http://127.0.0.1:1", run_dir=run, scope="heldout_42").close()


def test_an_approval_carries_the_owners_words(session_parts):
    guard, run = session_parts
    with pytest.raises(ValueError):
        guard.grant(run, "read_only_uia", "  ")


def test_the_runner_has_no_continue_flag_and_refuses_without_approval(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items() if not k.startswith("XIAOYAN_LIVE_SESSION")}
    env["XIAOYAN_HELDOUT_OUT"] = str(tmp_path)
    r = subprocess.run([sys.executable, str(root / "scripts" / "uia_identity_heldout_run.py"), "--run",
                        "--continue-after-stop"], cwd=root, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode != 0 and "unrecognized arguments" in r.stderr
    r = subprocess.run([sys.executable, str(root / "scripts" / "uia_identity_heldout_run.py"), "--run"],
                       cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert "REFUSED: live_session_not_approved" in r.stdout


# ---- the backup signal: the system's last-input time ------------------------------------
# (the full set of watch cases is in test_owner_watch_diagnosis.py)
def _poll_once(monkeypatch, record_pointer_move_of_ours: bool):
    import threading

    from tests.integration import live_session_guard as guard

    k32 = ctypes.WinDLL("kernel32")
    now_tick = int(k32.GetTickCount())
    monkeypatch.setattr(guard.OwnerWatch, "_last_input_tick", staticmethod(lambda: now_tick))
    gate.arm(session="t")
    if record_pointer_move_of_ours:
        gate.dispatch("pointer_move", "ours", lambda: None)            # SetCursorPos: no hook event
    w = guard.OwnerWatch()
    w.armed_tick = now_tick - 5000                                     # armed before the input
    t = threading.Thread(target=w._poll_last_input, daemon=True)
    t.start()
    w.active.wait(guard.HOOK_GRACE_S + 1.0)
    w._stop.set()
    t.join(2.0)
    return w


def test_an_input_the_hook_never_reported_stops_the_session(monkeypatch):
    w = _poll_once(monkeypatch, record_pointer_move_of_ours=False)
    assert w.active.is_set() and w.signal == "last_input_time:hook_missed" and gate.halted()


def test_a_pointer_move_the_gate_just_made_is_not_the_owners(monkeypatch):
    w = _poll_once(monkeypatch, record_pointer_move_of_ours=True)
    assert not w.active.is_set() and not gate.halted()
