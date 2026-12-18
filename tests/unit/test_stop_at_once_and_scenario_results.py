"""The two faults the third read-only live session found (2026-11-29 10:03), offline.

1. The owner's mouse stopped the session 3.36 s in, but it ended at 6.94 s: the flag was only
   looked at between steps, and a page read was under way. Now every operation is a step on
   the session's worker (`Session.step`), the session stops waiting the moment the flag is
   set, no UIA call starts after it (input_gate.check_read in windows_uia_bridge._uia), a long
   read ends at its next part, and what a read that could not be cut returns is thrown away.
2. The finished read of the first page was lost with the stop. Every scenario is now saved
   the moment it is known (tests/integration/scenario_results): completed / partial /
   interrupted / not_attempted, and only a completed one counts.

No window is opened and nothing is sent: every system call is a fake.
"""

from __future__ import annotations

import importlib.util
import json
import os
import threading
import time
from pathlib import Path

import pytest

from app.runtime import input_gate
from tests.integration import live_session_guard as guard
from tests.integration import scenario_results as results

ROOT = Path(__file__).resolve().parents[2]


def _runner_module():
    spec = importlib.util.spec_from_file_location("uia_readonly_live_check",
                                                  ROOT / "scripts" / "uia_readonly_live_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make_session(monkeypatch, tmp_path, *, read_only=True):
    scope = "read_only_uia" if read_only else "identity_live_tests"
    monkeypatch.setattr(guard.OwnerWatch, "start", lambda self, timeout=5.0: (self._arm(), True)[1])
    monkeypatch.setattr(guard.OwnerWatch, "stop", lambda self: None)
    monkeypatch.setattr(guard, "block_outside_network", lambda: None)
    monkeypatch.setattr(guard, "owners_browser_windows", lambda: {"111"})
    monkeypatch.setenv("XIAOYAN_FORCE_FERNET", "1")
    monkeypatch.setenv(guard.APPROVAL_ENV, guard.grant(tmp_path, scope, "可以"))
    monkeypatch.setattr(guard.Session, "_identity", staticmethod(lambda h: {"exists": False}))
    monkeypatch.setattr(guard.Session, "_send_close", staticmethod(lambda h: True))
    from app.browser import runtime_router
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(runtime_router, "_window_we_work_in", lambda: {"window_handle": "900"})
    monkeypatch.setattr(runtime_router, "unpin_window", lambda h: None)
    monkeypatch.setattr(bridge, "address_bar_url",
                        lambda h: {"ok": True, "shown": "127.0.0.1:4004/page/n399", "scheme_shown": False})
    return guard.Session("http://127.0.0.1:4004", run_dir=tmp_path, scope=scope, read_only=read_only,
                         paths={"/page/n399", "/page/n400"})


@pytest.fixture
def session(monkeypatch, tmp_path):
    s = make_session(monkeypatch, tmp_path)
    yield s
    s.worker.stop()
    input_gate.disarm()


def owner_moves_after(s, seconds):
    """The owner's real mouse, `seconds` from now, the way the hook reports it."""
    def go():
        time.sleep(seconds)
        s.watch.real_input("hook:mouse_move:owner", {"category": "mouse_move", "verdict": "owner"})

    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t


def approval_state(tmp_path):
    return json.loads((tmp_path / "approvals.json").read_text(encoding="utf-8"))["approvals"][-1]["state"]


# ---- 1. the stop takes effect at once ------------------------------------------------------------
def test_the_gate_closes_before_the_flag_is_raised(session):
    seen = {}
    real_halt = input_gate.halt

    def halt(reason="owner_input"):
        seen.setdefault("flag_at_halt", session.watch.active.is_set())
        real_halt(reason)

    import unittest.mock as mock

    with mock.patch.object(input_gate, "halt", halt):
        session.watch.real_input("hook:mouse_move:owner")
    assert seen["flag_at_halt"] is False          # the gate first: nothing goes out after this instant
    assert input_gate.halted() and session.watch.active.is_set()


def test_a_long_read_is_cut_at_its_next_part_and_the_session_stops_at_once(session, tmp_path):
    parts = {"n": 0}

    def long_read():
        # A page read in parts, as windows_uia_bridge reads documents and element batches.
        for _ in range(500):
            input_gate.check_read("page_elements")
            parts["n"] += 1
            time.sleep(0.01)
        return {"controls": ["read"]}

    owner_moves_after(session, 0.15)
    t0 = time.time()
    with pytest.raises(guard.OwnerActive):
        session.step("/n399 讀取", long_read)
    assert time.time() - t0 < 0.5                 # was 3.6 s after the signal
    deadline = time.time() + 2
    while session.worker.late == 0 and time.time() < deadline:
        time.sleep(0.01)
    assert parts["n"] < 60                        # the read itself ended at its next part
    assert session.worker.late == 1               # it came back, and was thrown away
    assert input_gate.reads_refused() >= 1
    assert session.ended == "interrupted_by_owner" and approval_state(tmp_path) == "interrupted"
    assert input_gate.ledger() == []              # a read-only session sent nothing


def test_a_call_that_cannot_be_cut_is_abandoned_and_its_result_never_used(session):
    release = threading.Event()
    returned = []

    def uncuttable():
        release.wait(5)                           # one FindAll: nothing to check in the middle
        returned.append("came back")
        return {"controls": ["stale"]}

    owner_moves_after(session, 0.1)
    t0 = time.time()
    with pytest.raises(guard.OwnerActive):
        session.step("/n399 讀取", uncuttable)
    assert time.time() - t0 < 0.5
    release.set()
    deadline = time.time() + 2
    while not returned and time.time() < deadline:
        time.sleep(0.01)
    time.sleep(0.05)
    assert returned and session.worker.late == 1 and session.worker.abandoned == 1


def test_a_result_that_comes_back_after_the_stop_is_not_handed_back(session):
    def read_then_owner_moves():
        session.watch.real_input("hook:mouse_move:owner")     # the owner moves as the read ends
        return {"controls": ["from before the stop"]}

    with pytest.raises(guard.OwnerActive):
        session.step("/n399 讀取", read_then_owner_moves)
    assert session.worker.late == 1


def test_no_step_and_no_uia_call_starts_after_the_stop(session, monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    created = []
    monkeypatch.setattr(bridge, "_create_uia", lambda: created.append(1) or object())
    session.watch.real_input("hook:mouse_move:owner")
    ran = []
    with pytest.raises(guard.OwnerActive):
        session.step("/n400 開始前", lambda: ran.append(1))
    with pytest.raises(input_gate.OwnerInterrupt):
        bridge._uia()                             # a call anyone else would make is refused too
    assert ran == [] and created == []


def test_interrupted_right_before_a_consequential_action_nothing_goes_out(monkeypatch, tmp_path):
    # An input-capable session (normal mode); the owner steps in just before the press.
    session = make_session(monkeypatch, tmp_path, read_only=False)
    pressed = []
    session.watch.real_input("hook:mouse_move:owner")
    with pytest.raises(guard.OwnerActive):
        session.step("L09 第 4 步", lambda: input_gate.dispatch("uia_invoke", "送出", lambda: pressed.append(1)))
    with pytest.raises(input_gate.OwnerInterrupt):           # and directly, it is refused as well
        input_gate.dispatch("uia_invoke", "送出", lambda: pressed.append(1))
    assert pressed == []
    assert [r["state"] for r in input_gate.ledger()] == [input_gate.NOT_DISPATCHED]


def test_a_step_queued_behind_one_the_session_gave_up_on_never_starts():
    w = guard.StepWorker()
    try:
        hold = threading.Event()
        first = w.submit(lambda: hold.wait(5))
        deadline = time.time() + 2
        while w.started == 0 and time.time() < deadline:
            time.sleep(0.005)
        ran = []
        second = w.submit(lambda: ran.append(1))
        w.abandon(first)
        w.abandon(second)
        hold.set()
        assert second["done"].wait(2)
        assert ran == [] and w.started == 1 and "value" not in first and "error" not in first
    finally:
        w.stop()


def test_a_wait_ends_the_moment_the_owner_moves(session):
    owner_moves_after(session, 0.1)
    t0 = time.time()
    with pytest.raises(guard.OwnerActive):
        session.pause(16, "waiting for the page's own change")
    assert time.time() - t0 < 0.5


def test_a_stopped_step_is_not_retried(session):
    calls = []

    def read():
        calls.append(1)
        time.sleep(0.3)

    owner_moves_after(session, 0.05)
    with pytest.raises(guard.OwnerActive):
        session.step("/n399 讀取", read)
    with pytest.raises(guard.OwnerActive):
        session.step("/n399 讀取", read)          # the session is over: not run again
    time.sleep(0.4)
    assert calls == [1]


def test_a_refused_read_is_not_retried_by_the_bridge(monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    calls = []

    def refused(handle, max_elements=400):
        calls.append(1)
        raise input_gate.OwnerInterrupt("owner_input")

    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_read_uia_document_tree", refused)
    with pytest.raises(input_gate.OwnerInterrupt):
        bridge.page_elements_for_window("900", attempts=3, settle_s=0)
    assert calls == [1]                           # an error is asked again; a stop never is


def test_the_census_loop_stops_part_way(monkeypatch):
    from app.browser import windows_uia_bridge as bridge

    input_gate.arm(session="read_only_uia:t", mode="read_only")
    try:
        read = []

        class E:
            CachedControlType, CachedName, CachedAutomationId, CachedIsOffscreen = 50000, "x", "", False

            @property
            def CachedBoundingRectangle(self):
                raise RuntimeError

        class Found:
            Length = 200

            def GetElement(self, i):
                read.append(i)
                if i == 30:
                    input_gate.halt("owner_input")
                return E()

        class Scope:
            def FindAllBuildCache(self, *a):
                return Found()

        class Req:
            TreeScope = 0

            def AddProperty(self, p):
                pass

        class IUIA:
            def CreateCacheRequest(self):
                return Req()

            def CreateTrueCondition(self):
                return object()

        monkeypatch.setattr(bridge, "_runtime_id", lambda e, cached=False: "")
        with pytest.raises(input_gate.OwnerInterrupt):
            bridge._census_rows(IUIA(), Scope())
        assert len(read) <= bridge._READ_CHECK_EVERY + 31
    finally:
        input_gate.disarm()


def test_a_read_after_the_stop_is_never_stored_as_the_page():
    from app.browser.vision.observation_state import ObservationState

    obs = ObservationState()
    obs.record(revision=1, fused_elements=["before"])          # the normal app: stored
    input_gate.arm(session="read_only_uia:t", mode="read_only")
    try:
        obs.record(revision=2, fused_elements=["armed, not stopped"])
        input_gate.halt("owner_input")
        with pytest.raises(input_gate.OwnerInterrupt):
            obs.record(revision=3, fused_elements=["came back after the stop"])
        assert obs["revision"] == 2
    finally:
        input_gate.disarm()


def test_the_check_before_the_next_page_does_not_look_for_the_window_just_closed(session, monkeypatch):
    from tests.unit._proven_window import open_proven

    open_proven(monkeypatch, session)
    session.close_window("900")
    assert session.job_handle == ""
    session.check("/n400 開始前")                # was: window_in_use_is_not_the_job_window


# ---- 2. every scenario saved the moment it is known ------------------------------------------------
SC = [("S1", "完整性", ["n399", "n400"]), ("S2", "重複名稱", ["twin"]), ("S3", "畫面外", [])]


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def test_a_completed_scenario_is_on_disk_before_the_next_one_starts(tmp_path):
    path = tmp_path / "scenarios.json"
    rec = results.Recorder(path, SC)
    rec.start("S1")
    rec.part("S1", "n399", {"read": 399})
    rec.part("S1", "n400", {"read": 400})
    rec.complete("S1")
    on_disk = load(path)["scenarios"]["S1"]
    assert on_disk["state"] == "completed" and on_disk["counts_toward_results"]
    assert on_disk["parts"]["n399"] == {"read": 399}


def test_an_interruption_keeps_what_finished_and_counts_nothing_unfinished(tmp_path, session):
    mod = _runner_module()
    path = tmp_path / "scenarios.json"
    rec = results.Recorder(path, SC)
    seen_before_s2 = {}

    def runner(server, s, profile, r):
        r.start("S1")
        r.part("S1", "n399", {"read": 399})
        r.part("S1", "n400", {"read": 400})
        r.complete("S1")
        seen_before_s2.update(load(path)["scenarios"]["S1"])
        r.start("S2")
        s.watch.real_input("hook:mouse_move:owner")
        s.step("/twin 開始前", lambda: None)

    stopped = mod.run_session(None, session, "", rec, runner=runner)
    assert "鍵盤或滑鼠" in stopped
    assert seen_before_s2["state"] == "completed"
    got = load(path)
    assert [got["scenarios"][k]["state"] for k in ("S1", "S2", "S3")] == ["completed", "interrupted", "not_attempted"]
    assert got["summary"]["counting_toward_results"] == ["S1"]
    assert got["stopped"]


def test_a_partial_scenario_keeps_its_parts_and_never_counts(tmp_path, session):
    mod = _runner_module()
    path = tmp_path / "scenarios.json"
    rec = results.Recorder(path, SC)

    def runner(server, s, profile, r):
        r.start("S1")
        r.part("S1", "n399", {"read": 399})
        s.watch.real_input("hook:mouse_move:owner")
        s.step("/n400 開始前", lambda: None)

    mod.run_session(None, session, "", rec, runner=runner)
    s1 = load(path)["scenarios"]["S1"]
    assert s1["state"] == "partial" and s1["parts"] == {"n399": {"read": 399}}
    assert not s1["counts_toward_results"] and load(path)["summary"]["counting_toward_results"] == []


def test_a_scenario_cannot_be_called_completed_with_parts_missing(tmp_path):
    rec = results.Recorder(tmp_path / "s.json", SC)
    rec.start("S1")
    rec.part("S1", "n399", {})
    with pytest.raises(ValueError):
        rec.complete("S1")
    assert rec.state_of("S1") == "partial"


def test_a_run_cut_off_without_a_word_never_reads_as_completed(tmp_path):
    path = tmp_path / "s.json"
    rec = results.Recorder(path, SC)
    rec.start("S1")
    rec.part("S1", "n399", {})
    # the process dies here: no stop() is called
    s1 = load(path)["scenarios"]["S1"]
    assert s1["state"] == "partial" and s1["running"] and not s1["counts_toward_results"]


def test_a_failed_write_stops_the_run_and_keeps_the_last_whole_file(tmp_path, session, monkeypatch):
    mod = _runner_module()
    path = tmp_path / "scenarios.json"
    rec = results.Recorder(path, SC)
    rec.start("S1")
    rec.part("S1", "n399", {"read": 399})
    before = path.read_text(encoding="utf-8")
    after_failure = []
    real_replace = os.replace

    def no_swap(src, dst):
        if Path(dst).name == "scenarios.json":
            raise OSError("disk full")
        return real_replace(src, dst)

    def runner(server, s, profile, r):
        monkeypatch.setattr(os, "replace", no_swap)
        r.part("S1", "n400", {"read": 400})
        after_failure.append("ran on")             # never reached

    stopped = mod.run_session(None, session, "", rec, runner=runner)
    monkeypatch.setattr(os, "replace", real_replace)
    assert stopped.startswith("results_not_saved") and after_failure == []
    assert path.read_text(encoding="utf-8") == before                     # the last whole version
    assert not [p for p in tmp_path.iterdir() if ".tmp-" in p.name]       # no half-written file left
    assert session.ended == "failed_runtime" and approval_state(session.run_dir) == "failed"
    assert rec.data.get("stop_not_saved")         # the stop itself is said not to be on disk


def test_a_disk_that_refuses_every_write_still_ends_the_session(tmp_path, session, monkeypatch):
    mod = _runner_module()
    rec = results.Recorder(tmp_path / "scenarios.json", SC)
    real_replace = os.replace

    def runner(server, s, profile, r):
        monkeypatch.setattr(os, "replace", lambda a, b: (_ for _ in ()).throw(OSError("disk full")))
        r.start("S1")

    stopped = mod.run_session(None, session, "", rec, runner=runner)
    session.close()
    monkeypatch.setattr(os, "replace", real_replace)
    assert stopped.startswith("results_not_saved") and session.ended == "failed_runtime"
    assert session.record_error.startswith("failed:")
    # The approval was marked used when the session took it: it cannot be used again.
    assert approval_state(tmp_path) == "used"
    with pytest.raises(guard.GuardViolation, match="approval_already_used"):
        guard.Session("http://127.0.0.1:4004", run_dir=tmp_path, scope="read_only_uia", read_only=True,
                      paths={"/page/n399"})


def test_an_earlier_results_file_is_never_overwritten(tmp_path):
    path = tmp_path / "scenarios.json"
    path.write_text('{"earlier": true}', encoding="utf-8")
    with pytest.raises(results.ResultsNotSaved):
        results.Recorder(path, SC)
    assert load(path) == {"earlier": True}


def test_each_run_gets_a_folder_of_its_own(tmp_path, monkeypatch):
    mod = _runner_module()
    monkeypatch.setattr(mod, "OUT", tmp_path)
    a, b = mod._run_folder(), mod._run_folder()
    assert a != b and a.exists() and b.exists()


def test_no_scenario_is_run_again(tmp_path):
    rec = results.Recorder(tmp_path / "s.json", SC)
    rec.start("S1")
    with pytest.raises(ValueError):
        rec.start("S1")


# ---- 3. restarting does not reuse the approval -------------------------------------------------
def test_restarting_after_an_interruption_needs_a_new_approval(session, tmp_path):
    session.watch.real_input("hook:mouse_move:owner")
    with pytest.raises(guard.OwnerActive):
        session.step("/n399 開始前", lambda: None)
    session.close()
    with pytest.raises(guard.GuardViolation, match="approval_already_interrupted"):
        guard.Session("http://127.0.0.1:4004", run_dir=tmp_path, scope="read_only_uia", read_only=True,
                      paths={"/page/n399"})


def test_restarting_after_a_failure_needs_a_new_approval(session, tmp_path):
    session.failed("results_not_saved: disk full")
    session.close()
    rec = json.loads((tmp_path / "approvals.json").read_text(encoding="utf-8"))["approvals"][-1]
    assert rec["state"] == "failed" and "disk full" in rec["why"]
    with pytest.raises(guard.GuardViolation, match="approval_already_failed"):
        guard.Session("http://127.0.0.1:4004", run_dir=tmp_path, scope="read_only_uia", read_only=True,
                      paths={"/page/n399"})


def test_an_approval_granted_before_the_interruption_cannot_be_used_after_it(session, tmp_path, monkeypatch):
    spare = guard.grant(tmp_path, "read_only_uia", "另一次")
    session.watch.real_input("hook:mouse_move:owner")
    with pytest.raises(guard.OwnerActive):
        session.step("/n399 開始前", lambda: None)
    session.close()
    monkeypatch.setenv(guard.APPROVAL_ENV, spare)
    with pytest.raises(guard.GuardViolation, match="approval_older_than_the_last_interruption"):
        guard.Session("http://127.0.0.1:4004", run_dir=tmp_path, scope="read_only_uia", read_only=True,
                      paths={"/page/n399"})
