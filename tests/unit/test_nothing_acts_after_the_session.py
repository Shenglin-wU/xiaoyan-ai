"""The two defects the worker-thread audit confirmed (2026-11-29), offline.

A. Session.close() disarmed the gate while a step it had given up on was still running, and that
   step's read was stored and its input went out. Now the worker thread is the session's, it is
   revoked the moment the session stops, it holds the gate while it lives (the close never
   disarms under it; a timeout leaves the gate sealed), and a read-only session refuses input
   from its worker - and latches read-only for the process - whatever the gate's state.
B. A window a step was opening could appear after the close had looked for windows once. Now
   every launch is tracked, cleanup waits for the worker, looks again for late windows, closes
   only windows proven the session's own, and reports what it could not resolve.

No window is opened, no process is read, nothing reaches the desktop: every input below is a
fake function the gate either refuses or runs.
"""

from __future__ import annotations

import json
import threading
import time

import pytest

from app.runtime import input_gate
from tests.integration import live_session_guard as guard
from tests.unit.test_stop_at_once_and_scenario_results import make_session


@pytest.fixture(autouse=True)
def _quick_close(monkeypatch):
    monkeypatch.setattr(guard, "WORKER_REST_S", 0.3)
    monkeypatch.setattr(guard, "LATE_WINDOW_S", 1.2)
    monkeypatch.setattr(guard, "LATE_LOOK_EVERY_S", 0.1)
    monkeypatch.setattr(guard.Session, "_process_identity", staticmethod(lambda pid: {"exists": False}))
    from app.browser import job_window
    from app.desktop.drivers import windows_uia as wd

    monkeypatch.setattr(job_window, "LAUNCHES", [])
    monkeypatch.setattr(wd, "list_windows", lambda max_windows=400: [])


@pytest.fixture
def release_all():
    """Events a test's hung steps wait on: set at the end so no thread outlives the test."""
    events = []
    yield events
    for e in events:
        e.set()


def blocked_step(release_all, then=None):
    gate = threading.Event()
    release_all.append(gate)
    out = {}

    def step():
        gate.wait(10)
        if then:
            out["late"] = then()
        return "late value"

    return step, gate, out


def stop_at(session, seconds=0.05):
    threading.Timer(seconds, lambda: session.watch.real_input("hook:mouse_move:owner")).start()


def run_until_stopped(session, step):
    stop_at(session)
    with pytest.raises(guard.OwnerActive):
        session.step("op", step)


def dispatched_after_stop():
    st = input_gate.state()
    t = float(st.get("halted_at") or 0)
    return [r for r in input_gate.ledger() if r["state"] == input_gate.DISPATCHED and r["t"] >= t]


def wait_until(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


# ---- A. nothing acts after the session --------------------------------------------------------
def test_stop_during_a_long_step_revokes_its_thread_at_once(monkeypatch, tmp_path, release_all):
    s = make_session(monkeypatch, tmp_path, read_only=False)
    tried = []

    def late_click():
        try:
            input_gate.dispatch("uia_invoke", "送出", lambda: tried.append("pressed"))
        except input_gate.OwnerInterrupt as exc:
            tried.append(exc.reason)

    step, gate, _ = blocked_step(release_all, late_click)
    run_until_stopped(s, step)
    gate.set()                                    # the step comes back while the session is open
    assert wait_until(lambda: tried)
    assert tried == ["session_ended"] and not dispatched_after_stop()


def test_closing_before_the_worker_returns_leaves_the_gate_sealed(monkeypatch, tmp_path, release_all):
    s = make_session(monkeypatch, tmp_path, read_only=False)
    step, gate, _ = blocked_step(release_all)
    run_until_stopped(s, step)
    s.close()                                     # the worker is still inside the step
    st = input_gate.state()
    assert s.gate_after_close == "sealed_worker_still_running"
    assert st["armed"] and st["halted"] and st["sealed"]
    assert input_gate.disarm() is False           # nobody can open it while the worker may run
    assert {"kind": "worker", "why": "still_running_after_wait",
            "note": "a window it is opening may still appear; the gate stays sealed"} in s.unresolved
    gate.set()
    assert s.worker.rest(2)                       # the step ended; the thread let the gate go
    assert input_gate.disarm() is True


def test_a_late_click_after_the_close_is_refused(monkeypatch, tmp_path, release_all):
    s = make_session(monkeypatch, tmp_path, read_only=False)
    tried = []

    def late_click():
        for kind in ("mouse_button", "key_press", "window_focus", "window_maximize", "window_close"):
            try:
                input_gate.dispatch(kind, "late", lambda: tried.append(f"{kind}:sent"))
            except input_gate.OwnerInterrupt as exc:
                tried.append(exc.reason)

    step, gate, _ = blocked_step(release_all, late_click)
    run_until_stopped(s, step)
    s.close()
    input_gate._STATE["armed"] = False            # even if a lifecycle defect had disarmed it
    gate.set()
    assert wait_until(lambda: len(tried) == 5)
    assert tried == ["session_ended"] * 5 and not dispatched_after_stop()


def test_a_late_uia_input_and_a_late_uia_call_are_refused(monkeypatch, tmp_path, release_all):
    from app.browser import windows_uia_bridge as bridge

    s = make_session(monkeypatch, tmp_path, read_only=False)
    created, tried = [], []
    monkeypatch.setattr(bridge, "_create_uia", lambda: created.append(1) or object())

    def late_uia():
        for call in (lambda: bridge._uia(),
                     lambda: input_gate.dispatch("uia_set_value", "x", lambda: tried.append("set")),
                     lambda: input_gate.dispatch("uia_invoke", "x", lambda: tried.append("invoke"))):
            try:
                call()
            except input_gate.OwnerInterrupt as exc:
                tried.append(exc.reason)

    step, gate, _ = blocked_step(release_all, late_uia)
    run_until_stopped(s, step)
    s.close()
    gate.set()
    assert wait_until(lambda: len(tried) == 3)
    assert tried == ["session_ended"] * 3 and created == []


def test_a_late_step_publishes_no_page_state_and_moves_no_target(monkeypatch, tmp_path, release_all):
    from app.browser import job_window, runtime_router
    from app.browser.vision.observation_state import ObservationState

    s = make_session(monkeypatch, tmp_path, read_only=False)
    obs = ObservationState()
    obs.record(revision=7, fused_elements=["what the session saw"])
    monkeypatch.setitem(runtime_router._NORMAL_HANDLE, "handle", "900")
    monkeypatch.setitem(runtime_router._NORMAL_HANDLE, "pinned", True)
    seen_before = dict(runtime_router._SEEN)
    tried = []

    def late_updates():
        for call in (lambda: obs.record(revision=8, fused_elements=["stale"]),
                     lambda: runtime_router.work_in_window("555", pinned=True),
                     lambda: runtime_router._remember_read(8),
                     lambda: runtime_router.execute("snapshot", {}),
                     lambda: job_window.open_window(profile_dir=str(tmp_path / "p"), url="http://127.0.0.1:4004/page/n400")):
            try:
                call()
                tried.append("done")
            except input_gate.OwnerInterrupt as exc:
                tried.append(exc.reason)

    step, gate, _ = blocked_step(release_all, late_updates)
    run_until_stopped(s, step)
    s.close()
    gate.set()
    assert wait_until(lambda: len(tried) == 5)
    assert tried == ["session_ended"] * 5
    assert obs["revision"] == 7 and obs["fused_elements"] == ["what the session saw"]
    assert runtime_router._NORMAL_HANDLE["handle"] == "900"
    assert runtime_router._SEEN == seen_before and job_window.LAUNCHES == []


def test_a_worker_past_the_wait_never_reopens_the_gate(monkeypatch, tmp_path, release_all):
    s = make_session(monkeypatch, tmp_path, read_only=False)
    step, gate, _ = blocked_step(release_all)
    run_until_stopped(s, step)
    t0 = time.time()
    s.close()
    assert time.time() - t0 < 3                   # the wait is bounded...
    time.sleep(0.5)
    st = input_gate.state()
    assert st["armed"] and st["halted"]           # ...and its end opened nothing
    with pytest.raises(input_gate.OwnerInterrupt):
        input_gate.dispatch("key_press", "from the main thread", lambda: None)
    # A new session cannot arm the gate while that worker may still run.
    monkeypatch.setenv(guard.APPROVAL_ENV, guard.grant(tmp_path, "identity_live_tests", "新的一次"))
    with pytest.raises(guard.GuardViolation, match="gate_sealed"):
        guard.Session("http://127.0.0.1:4004", run_dir=tmp_path, scope="identity_live_tests",
                      paths={"/page/n399"})


def test_a_worker_that_never_returns_is_reported_not_called_cleaned_up(monkeypatch, tmp_path, release_all):
    s = make_session(monkeypatch, tmp_path)
    step, gate, _ = blocked_step(release_all)       # released only when the test ends
    run_until_stopped(s, step)
    s.close()
    assert s.worker.alive()
    assert any(u["kind"] == "worker" for u in s.unresolved)
    assert s.gate_after_close == "sealed_worker_still_running"
    assert s.ended == "interrupted_by_owner"  # endings renamed by the 2026-11-30 harness repair (session_record.TERMINATIONS)


def test_a_queued_step_never_starts_once_the_session_ended(monkeypatch, tmp_path, release_all):
    s = make_session(monkeypatch, tmp_path)
    step, gate, _ = blocked_step(release_all)
    run_until_stopped(s, step)
    ran = []
    box = s.worker.submit(lambda: ran.append(1))    # whoever queues it, it does not start
    gate.set()
    assert box["done"].wait(2)
    assert ran == [] and s.worker.skipped_after_end == 1


def test_exceptions_during_cleanup_still_end_the_session(monkeypatch, tmp_path):
    from app.desktop.drivers import windows_uia as wd

    from tests.unit._proven_window import open_proven

    s = make_session(monkeypatch, tmp_path)
    open_proven(monkeypatch, s, profile=str(tmp_path / "chrome_profile"))

    def broken(*a, **k):
        raise OSError("windows listing failed")

    monkeypatch.setattr(wd, "list_windows", broken)
    monkeypatch.setattr(guard.Session, "_identity", staticmethod(lambda h: (_ for _ in ()).throw(RuntimeError("no"))))
    s.mark_completed()                           # the runner's own word (2026-11-30 repair)
    s.close()
    assert s.ended == "completed" and s.gate_after_close == "disarmed"
    assert any(u["kind"] == "window" for u in s.unresolved)       # said, not called closed
    assert any(r.get("why", "").startswith("search_failed") for r in s.cleanup_report)


def test_a_worker_may_not_use_the_cleanup_channel(monkeypatch, tmp_path):
    s = make_session(monkeypatch, tmp_path)
    closed = []
    box = s.worker.submit(lambda: input_gate.cleanup("window_close", "x", lambda: closed.append(1)))
    assert box["done"].wait(2)
    assert isinstance(box.get("error"), input_gate.OwnerInterrupt) and closed == []
    s.close()


# ---- B. late windows ----------------------------------------------------------------------------
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def _proc(s, profile, *, started_after=1.0, image="chrome.exe"):
    return {"exists": True, "pid": 4242, "started": s.started + started_after,
            "image": rf"C:\Program Files\Google\Chrome\Application\{image}",
            "command_line": f'"chrome.exe" --user-data-dir={profile} --no-first-run --new-window x'}


def _late_window_world(monkeypatch, s, profile, ident, *, appears_after=0.4):
    from app.browser import job_window
    from app.desktop.drivers import windows_uia as wd

    born = time.time() + appears_after
    # The launch, with the identity of the process it started (isolated_browser records it).
    job_window.LAUNCHES.append({"pid": 4242, "at": time.time(), "started": s.started + 1.0,
                                "profile_dir": profile, "exe": CHROME})
    procs = {"777": ident}
    closed = []
    monkeypatch.setattr(wd, "list_windows", lambda max_windows=400: (
        [{"window_handle": h} for h in procs] if time.time() >= born else []))

    def identity(h):
        if time.time() < born or h not in procs:
            return {"exists": False}
        return dict(procs[h])

    def send_close(h):
        closed.append(h)
        procs.pop(h, None)
        return True

    monkeypatch.setattr(guard.Session, "_identity", staticmethod(identity))
    monkeypatch.setattr(guard.Session, "_send_close", staticmethod(send_close))
    return closed


def test_a_window_that_appears_after_the_first_look_is_found_and_closed(monkeypatch, tmp_path):
    s = make_session(monkeypatch, tmp_path)
    profile = str(tmp_path / "chrome_profile")
    s.profiles.add(profile)
    closed = _late_window_world(monkeypatch, s, profile, _proc(s, profile))
    s.close()
    assert closed == ["777"]
    assert not [u for u in s.unresolved if u["kind"] == "window"]
    assert s.cleanup_report[-1] == {"window": "job", "closed": True, "why": "ok"}
    assert len(s.launches) == 1


@pytest.mark.parametrize("change", [
    dict(started_after=-30.0),                                   # older than the session
    dict(image="msedge.exe"),                                    # another program than at the find
])
def test_a_late_window_that_is_not_provably_ours_is_left_and_reported(monkeypatch, tmp_path, change):
    s = make_session(monkeypatch, tmp_path)
    profile = str(tmp_path / "chrome_profile")
    s.profiles.add(profile)
    ident = _proc(s, profile, **change)
    closed = _late_window_world(monkeypatch, s, profile, ident)
    s.close()
    assert closed == []
    assert any(u["kind"] == "window" for u in s.unresolved)


def test_a_window_of_another_profile_or_the_owners_is_never_closed(monkeypatch, tmp_path):
    from app.desktop.drivers import windows_uia as wd

    s = make_session(monkeypatch, tmp_path)
    profile = str(tmp_path / "chrome_profile")
    s.profiles.add(profile)
    other = _proc(s, str(tmp_path.parent / "someone_elses_profile"))
    closed = _late_window_world(monkeypatch, s, profile, other)
    monkeypatch.setattr(wd, "list_windows", lambda max_windows=400: [{"window_handle": "777"}, {"window_handle": "111"}])
    s.close()
    assert closed == [] and "111" not in s.windows


def test_a_launch_by_the_session_is_tracked_and_reported_if_still_running(monkeypatch, tmp_path):
    s = make_session(monkeypatch, tmp_path)
    profile = str(tmp_path / "chrome_profile")
    s.profiles.add(profile)
    from app.browser import job_window

    job_window.LAUNCHES.append({"pid": 4242, "at": time.time(), "profile_dir": profile, "exe": CHROME})
    monkeypatch.setattr(guard.Session, "_process_identity", staticmethod(lambda pid: _proc(s, profile)))
    s.close()
    assert {"kind": "process", "process": "launched", "running": True, "provably_ours": True} in s.unresolved


# ---- approvals and read-only, independent of the lifecycle ---------------------------------------
def test_an_invalidated_approval_is_never_reused_even_after_a_sealed_close(monkeypatch, tmp_path, release_all):
    s = make_session(monkeypatch, tmp_path)
    token = s.approval["token"]
    step, gate, _ = blocked_step(release_all)
    run_until_stopped(s, step)
    s.close()
    gate.set()
    assert s.worker.rest(2) and input_gate.disarm()
    monkeypatch.setenv(guard.APPROVAL_ENV, token)
    with pytest.raises(guard.GuardViolation, match="approval_already_interrupted"):
        guard.Session("http://127.0.0.1:4004", run_dir=tmp_path, scope="read_only_uia", read_only=True,
                      paths={"/page/n399"})
    rec = json.loads((tmp_path / "approvals.json").read_text(encoding="utf-8"))["approvals"]
    assert [a["state"] for a in rec if a["token"] == token] == ["interrupted"]


def test_read_only_refuses_input_whatever_the_session_state(monkeypatch, tmp_path):
    s = make_session(monkeypatch, tmp_path)
    tried = []

    def try_input():
        try:
            input_gate.dispatch("key_press", "x", lambda: tried.append("sent"))
        except input_gate.OwnerInterrupt as exc:
            tried.append(exc.reason)

    s.step("live session, nothing stopped", try_input)               # 1. the session running
    input_gate._STATE.update(armed=False, halted=False)               # 2. a lifecycle defect
    box = s.worker.submit(try_input)
    assert box["done"].wait(2)
    input_gate._THREADS.clear()                                       # 3. even without its mark
    box = s.worker.submit(try_input)
    assert box["done"].wait(2)
    assert tried == ["read_only_session"] * 3
    with pytest.raises(input_gate.OwnerInterrupt):                    # 4. the main thread too
        input_gate.dispatch("key_press", "main", lambda: tried.append("sent"))
    assert "sent" not in tried
    s.close()


def test_the_read_only_latch_is_lifted_only_by_a_new_approved_session(monkeypatch, tmp_path):
    s = make_session(monkeypatch, tmp_path)
    s.close()
    assert s.gate_after_close == "disarmed"
    with pytest.raises(input_gate.OwnerInterrupt, match="read_only_session"):
        input_gate.dispatch("key_press", "after a read-only session", lambda: None)
    input_gate.arm(session="identity_live_tests:new", mode="normal")      # a new approved session
    assert input_gate.dispatch("key_press", "allowed again", lambda: "sent") == "sent"
    input_gate.disarm()


def test_zero_inputs_after_an_interruption_across_every_path(monkeypatch, tmp_path, release_all):
    s = make_session(monkeypatch, tmp_path, read_only=False)

    def many_inputs():
        for kind in ("key_text", "key_press", "mouse_button", "mouse_move", "uia_invoke", "uia_select",
                     "uia_set_value", "uia_set_focus", "window_focus", "window_set_text", "window_maximize"):
            try:
                input_gate.dispatch(kind, "late", lambda: None)
            except input_gate.OwnerInterrupt:
                pass

    step, gate, _ = blocked_step(release_all, many_inputs)
    run_until_stopped(s, step)
    s.close()
    gate.set()
    assert s.worker.rest(2)
    assert not dispatched_after_stop()
    assert all(r["state"] == input_gate.NOT_DISPATCHED for r in input_gate.ledger())
