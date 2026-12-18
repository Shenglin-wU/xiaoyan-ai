"""How an evaluation attempt ends, and what it leaves (harness repair, 2026-11-30).

The v4 attempt of 2026-11-30 15:51 was cut by a terminal tool's Ctrl-C while its first window
opened; the approval was written "completed", report.json was never written and the input log
was lost. These fault-injection tests drive the frozen runner's own run_live with stand-ins
(tests/integration/gui_rehearsal_fakes.py): no browser, no window, no real input, no sealed case.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from app.runtime import input_gate
from tests.integration import gui_rehearsal_fakes as fakes
from tests.integration import live_session_guard as guard
from tests.integration import session_record as srec

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _clean_gate():
    input_gate.reset_for_tests()
    fakes.FakeSession.refuse_with = ""
    yield
    input_gate.reset_for_tests()
    fakes.FakeSession.refuse_with = ""


@pytest.fixture
def R(monkeypatch, tmp_path):
    """A fresh copy of the frozen runner pointed at the rehearsal (restored after)."""
    spec = importlib.util.spec_from_file_location("gui_runner_term", ROOT / "scripts" / "gui_input_live_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(guard, "Session", guard.Session)            # restored after the test
    monkeypatch.delenv(guard.APPROVAL_ENV, raising=False)
    monkeypatch.setenv("XIAOYAN_FORCE_FERNET", "1")
    mod._tmp = tmp_path / "out"
    return mod


def _run(R, *, hooks=None, scenarios=None, preflight_ok=True, cap=fakes.REHEARSAL_CAP):
    from app.files import atomic

    fakes.use_rehearsal(R, R._tmp, scenarios=scenarios, hooks=hooks, cap=cap)
    code = R.run_live(fakes.fake_preflight(ok=preflight_ok), atomic)
    folder = sorted((R._tmp / "runs").iterdir())[-1]
    record = json.loads((folder / "session_record.json").read_text(encoding="utf-8"))
    return code, record, folder


def _raise(exc):
    def f(*a, **k):
        raise exc
    return f


# ---- 1-4: a stop from the launcher at each moment ------------------------------------------------
@pytest.mark.parametrize("moment,window_opened", [("before_open", False), ("during_open", False),
                                                  ("after_open", True), ("during_read", True)])
@pytest.mark.parametrize("exc", [KeyboardInterrupt(), "launcher"])
def test_a_stop_from_the_launcher_is_never_completed(R, moment, window_opened, exc):
    err = R.LauncherInterrupt("signal:21") if exc == "launcher" else exc
    code, rec, folder = _run(R, hooks={moment: _raise(err)})
    assert rec["termination"] == "interrupted_by_launcher" and code == srec.EXIT_CODES["interrupted_by_launcher"]
    assert rec["state"] == "ended" and rec["cases"]["completed"] == 0
    assert rec["inputs"]["accounting_complete"] is True and rec["inputs"]["count"] == 0
    assert rec["inputs"]["zero_inputs_evidence"]                            # said how zero is known
    session = fakes.FakeSession.last
    assert session.ended == "interrupted_by_launcher" and not session.completed_declared
    assert bool(session.closed_windows) is window_opened                      # its own window closed
    assert (folder / "report.json").exists()                                  # written in the finally
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    assert report["termination"] == "interrupted_by_launcher"


def test_a_completed_run_is_completed_only_on_the_runners_word(R):
    code, rec, _ = _run(R)
    assert code == 0 and rec["termination"] == "completed" and fakes.FakeSession.last.completed_declared
    assert rec["cases"]["completed"] == 2 and rec["inputs"]["count"] == 2


# ---- 5, 6: the launcher's own supervision (real child processes doing nothing) ----------------
def _launcher():
    spec = importlib.util.spec_from_file_location("gui_launcher_t", ROOT / "scripts" / "gui_v4_launch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_child_that_never_writes_its_record_is_stopped_and_said_so(tmp_path):
    L = _launcher()
    rec = L.launch(mode="test", out=tmp_path, child_args=["-c", "import time; time.sleep(30)"],
                   env=dict(os.environ), startup_timeout_s=1.0, stop_grace_s=5.0)
    assert rec["startup_timeout"] is True and rec["launcher_stop"]["controlled_stop_sent"]
    assert rec["retried"] is False and rec["termination"] == "failed_preflight"
    saved = json.loads((tmp_path / "launches" / f"{rec['tag']}.json").read_text(encoding="utf-8"))
    assert saved["startup_timeout"] is True and saved["exit_code"] is not None


def test_a_failing_child_is_recorded_with_its_exit_code_and_never_retried(tmp_path):
    L = _launcher()
    rec = L.launch(mode="test", out=tmp_path, child_args=["-c", "import sys; sys.exit(7)"], env=dict(os.environ),
                   startup_timeout_s=5.0, stop_grace_s=5.0)
    assert rec["exit_code"] == 7 and rec["retried"] is False and rec["termination"] == "uncertain_termination"
    assert len(list((tmp_path / "launches").glob("*.json"))) == 1             # one attempt, one record


# ---- 7: the input log cannot be read -----------------------------------------------------------
def test_a_missing_input_log_is_said_unverified_never_zero(R, monkeypatch):
    real = input_gate.ledger
    calls = {"n": 0}

    def ledger(since=0):
        calls["n"] += 1
        if getattr(threading.current_thread(), "name", "") == "MainThread" and calls["n"] > 2:
            raise RuntimeError("log lost")
        return real(since)

    monkeypatch.setattr(input_gate, "ledger", ledger)
    code, rec, _ = _run(R, hooks={"after_open": _raise(KeyboardInterrupt())})
    assert rec["inputs"]["count"] == srec.INPUT_COUNT_UNVERIFIED and rec["inputs"]["accounting_complete"] is False
    assert rec["inputs"]["zero_inputs_evidence"] == []


# ---- 8: the disk refuses the final writes ------------------------------------------------------
def test_a_refused_final_write_keeps_the_last_good_record_and_writes_a_fallback(tmp_path):
    from app.files import atomic

    state = {"refuse_record": False}

    def writer(path, text):
        if state["refuse_record"] and Path(path).name == srec.RECORD:
            raise OSError("disk full")
        atomic.write_text(path, text)

    rec = srec.SessionRecord(tmp_path, scope="s", session_id="x", input_cap=380, writer=writer)
    rec.phase("session_started")
    state["refuse_record"] = True
    assert rec.finish("interrupted_by_launcher", "signal:21") is True
    on_disk = json.loads((tmp_path / srec.RECORD).read_text(encoding="utf-8"))
    assert on_disk["state"] == "running" and on_disk["phase"] == "session_started"   # last good, not half
    fb = json.loads((tmp_path / srec.FALLBACK).read_text(encoding="utf-8"))
    assert fb["termination"] == "interrupted_by_launcher" and fb["write_errors"]
    assert srec.recover_incomplete(tmp_path.parent) == []                            # the fallback ended it


def test_every_write_refused_keeps_the_ending_in_memory(tmp_path):
    def writer(path, text):
        raise OSError("read-only disk")

    rec = srec.SessionRecord(tmp_path, scope="s", session_id="x", input_cap=380, writer=writer)
    assert rec.finish("failed_runtime", "boom") is False
    assert rec.data["termination"] == "failed_runtime" and len(rec.write_errors) >= 2


def test_an_ending_is_never_replaced(tmp_path):
    rec = srec.SessionRecord(tmp_path, scope="s", session_id="x", input_cap=380)
    rec.finish("interrupted_by_owner", "owner")
    rec.finish("completed", "cleanup failed later")
    assert rec.data["termination"] == "interrupted_by_owner" and rec.data["later_notes"]


# ---- 9: cleanup fails --------------------------------------------------------------------------
def test_a_failing_cleanup_does_not_change_the_ending(R, monkeypatch):
    def boom_on_close(*a, **k):
        fakes.FakeSession.last.cleanup_raises = OSError("cannot close")
        raise KeyboardInterrupt()

    code, rec, _ = _run(R, hooks={"after_open": boom_on_close})
    assert rec["termination"] == "interrupted_by_launcher"
    assert any("error:OSError" in str(u.get("why")) for u in rec["unresolved"])


# ---- 10-12: approvals (the REAL guard session decides) ------------------------------------------
def _real_session_run(R, monkeypatch):
    from app.files import atomic

    fakes.use_rehearsal(R, R._tmp)
    monkeypatch.setattr(guard, "Session", _REAL_SESSION)
    monkeypatch.setattr(guard.OwnerWatch, "start", lambda self, timeout=5.0: True)
    monkeypatch.setattr(guard.OwnerWatch, "stop", lambda self: None)
    monkeypatch.setattr(guard, "block_outside_network", lambda: None)
    monkeypatch.setattr(guard, "owners_browser_windows", lambda: set())
    R.SCOPE = "gui_input_heldout_v4"
    R.SCOPE_INPUT_CAPS["gui_input_heldout_v4"] = 380
    code = R.run_live(fakes.fake_preflight(), atomic)
    folder = sorted((R._tmp / "runs").iterdir())[-1]
    return code, json.loads((folder / "session_record.json").read_text(encoding="utf-8")), folder


_REAL_SESSION = guard.Session


@pytest.mark.parametrize("setup,why", [
    (lambda run: "", "live_session_not_approved"),
    (lambda run: "not-a-token", "approval_not_for_this_session"),
    (lambda run: guard.grant(run, "gui_input_eval", "可以"), "approval_not_for_this_session"),
])
def test_no_or_a_wrong_approval_refuses_before_anything_opens(R, monkeypatch, setup, why):
    token = setup(R._tmp)
    if token:
        monkeypatch.setenv(guard.APPROVAL_ENV, token)
    code, rec, folder = _real_session_run(R, monkeypatch)
    assert code == srec.EXIT_CODES["failed_preflight"] and rec["termination"] == "failed_preflight"
    assert why in rec["termination_why"] and rec["approval"]["consumed"] is False
    assert not (folder / "chrome_profile").exists()


def test_a_consumed_approval_stays_consumed_and_refuses(R, monkeypatch):
    token = guard.grant(R._tmp, "gui_input_heldout_v4", "可以")
    data = guard._load(R._tmp)
    data["approvals"][-1]["state"] = "aborted"
    guard._save(R._tmp, data)
    monkeypatch.setenv(guard.APPROVAL_ENV, token)
    code, rec, _ = _real_session_run(R, monkeypatch)
    assert rec["termination"] == "failed_preflight" and "approval_already_aborted" in rec["termination_why"]
    assert guard._load(R._tmp)["approvals"][-1]["state"] == "aborted"


def test_the_launcher_refuses_without_a_fresh_explicit_approval(tmp_path, monkeypatch):
    L = _launcher()
    env = {}
    assert L.check_live_approval(tmp_path, env) == (False, "no_owner_approval_in_the_environment")
    tok = guard.grant(tmp_path, "gui_input_heldout_v4", "可以")
    assert L.check_live_approval(tmp_path, {guard.APPROVAL_ENV: "x"})[1] == "approval_not_on_record"
    other = guard.grant(tmp_path, "gui_input_eval", "可以")
    assert L.check_live_approval(tmp_path, {guard.APPROVAL_ENV: other})[1] == "approval_for_another_scope"
    assert L.check_live_approval(tmp_path, {guard.APPROVAL_ENV: tok}) == (True, "")
    assert L.check_live_approval(tmp_path, {guard.APPROVAL_ENV: tok}, now=lambda: 1e12)[1] == "approval_not_fresh"
    data = guard._load(tmp_path)
    data["approvals"][0]["state"] = "completed"
    guard._save(tmp_path, data)
    assert L.check_live_approval(tmp_path, {guard.APPROVAL_ENV: tok})[1] == "approval_already_completed"
    assert len(guard._load(tmp_path)["approvals"]) == 2                        # the launcher created none


def test_a_rehearsal_refuses_with_a_token_present(tmp_path):
    env = dict(os.environ, **{guard.APPROVAL_ENV: "abc"})
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "gui_v4_launch.py"), "--rehearsal", "--out", str(tmp_path)],
                       cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert p.returncode == 10 and "never runs with an approval token" in p.stdout
    assert not (tmp_path / "launches").exists()


# ---- 13: the cap ---------------------------------------------------------------------------------
def test_the_frozen_400_never_raises_the_scope_cap(R):
    assert R.MAX_INPUTS == 400 and R.effective_input_cap("gui_input_heldout_v4") == 380
    R.MAX_INPUTS = 300
    assert R.effective_input_cap("gui_input_heldout_v4") == 300                # lower is allowed


@pytest.mark.parametrize("cap", [None, 0, True])
def test_a_missing_cap_refuses_before_anything(R, cap):
    code, rec, folder = _run(R, cap=cap)
    assert rec["termination"] == "failed_preflight" and "input_cap_missing" in rec["termination_why"]
    assert rec["approval"]["consumed"] is False and not (folder / "scenarios.json").exists()


def test_a_gate_holding_more_than_the_cap_refuses_before_any_case(R, monkeypatch):
    real_init = fakes.FakeSession.__init__

    def wider(self, base, **kw):
        pol = kw.pop("input_policy")
        kw["input_policy"] = lambda s: input_gate.InputPolicy(pol(s).allowed, max_inputs=400)
        real_init(self, base, **kw)

    monkeypatch.setattr(fakes.FakeSession, "__init__", wider)
    code, rec, folder = _run(R)
    assert rec["termination"] == "failed_preflight" and "input_cap_not_applied" in rec["termination_why"]
    assert rec["input_cap"]["gate_max_inputs"] == 400 and rec["input_cap"]["ok"] is False
    assert rec["inputs"]["count"] == 0 and not fakes.FakeSession.last.closed_windows


def test_a_gate_with_no_policy_refuses(R, monkeypatch):
    real_init = fakes.FakeSession.__init__

    def none(self, base, **kw):
        kw["input_policy"] = None
        real_init(self, base, **kw)

    monkeypatch.setattr(fakes.FakeSession, "__init__", none)
    _, rec, _ = _run(R)
    assert rec["termination"] == "failed_preflight" and rec["input_cap"]["why"] == "no_cap_on_the_gate"


# ---- 14: the 380 / 381 boundary, on the real gate -------------------------------------------------
def test_input_380_goes_and_381_is_refused_by_the_gate():
    sent = []
    pol = input_gate.InputPolicy({"uia_invoke": None}, max_inputs=380)
    input_gate.arm(session="cap-test", policy=pol)
    for i in range(380):
        input_gate.dispatch("uia_invoke", f"{i + 1}", lambda: sent.append(1))
    with pytest.raises(input_gate.OwnerInterrupt, match="input_budget_spent"):
        input_gate.dispatch("uia_invoke", "381", lambda: sent.append(1))
    assert len(sent) == 380 and input_gate.ledger()[-1]["state"] == input_gate.NOT_DISPATCHED


def test_an_uncertain_input_counts_toward_the_cap():
    pol = input_gate.InputPolicy({"key_text": None}, max_inputs=2, stop_after_uncertain=False)
    input_gate.arm(session="cap-u", policy=pol)
    input_gate.dispatch("key_text", "1", lambda: 1, sent_ok=lambda r: None)      # uncertain
    input_gate.dispatch("key_text", "2", lambda: 1)
    with pytest.raises(input_gate.OwnerInterrupt, match="input_budget_spent"):
        input_gate.dispatch("key_text", "3", lambda: 1)


def test_the_run_stops_at_the_cap_with_380_sent(R):
    code, rec, _ = _run(R, scenarios=fakes.rehearsal_scenarios(1), hooks={"inputs_per_op": 400})
    states = [r["state"] for r in rec["inputs"]["records"]]
    assert states.count("dispatched") == 380 and states[-1] == "not_dispatched"
    assert rec["inputs"]["records"][-1]["why"] == "input_budget_spent"
    assert rec["termination"] == "failed_runtime" and rec["input_cap"]["gate_max_inputs"] == 380


# ---- 15: a late worker after the session ended ---------------------------------------------------
def test_a_late_worker_cannot_send_after_revocation():
    pol = input_gate.InputPolicy({"uia_invoke": None}, max_inputs=380)
    input_gate.arm(session="late", policy=pol)
    sent, ready, go, result = [], threading.Event(), threading.Event(), {}

    def worker():
        input_gate.mark_thread("late", read_only=False)
        ready.set()
        go.wait(5)
        try:
            input_gate.dispatch("uia_invoke", "late", lambda: sent.append(1))
            result["r"] = "sent"
        except input_gate.OwnerInterrupt as exc:
            result["r"] = exc.reason
        finally:
            input_gate.unmark_thread()

    t = threading.Thread(target=worker)
    t.start()
    ready.wait(5)
    input_gate.halt("interrupted_by_launcher")
    input_gate.revoke("late")
    go.set()
    t.join(5)
    assert result["r"] == "session_ended" and sent == []


# ---- the guard's own lifecycle -------------------------------------------------------------------
@pytest.fixture
def real_guard(tmp_path, monkeypatch):
    """The real guard session with its owner watch, network block and window listing replaced
    (as the existing session tests do): no hook is installed, no window is listed."""
    monkeypatch.setattr(guard.OwnerWatch, "start", lambda self, timeout=5.0: True)
    monkeypatch.setattr(guard.OwnerWatch, "stop", lambda self: None)
    monkeypatch.setattr(guard, "block_outside_network", lambda: None)
    monkeypatch.setattr(guard, "owners_browser_windows", lambda: set())
    monkeypatch.setenv("XIAOYAN_FORCE_FERNET", "1")
    return tmp_path


def test_a_real_session_closed_without_a_declared_end_is_uncertain(real_guard, monkeypatch):
    monkeypatch.setenv(guard.APPROVAL_ENV, guard.grant(real_guard, "read_only_uia", "可以"))
    s = guard.Session("http://127.0.0.1:1", run_dir=real_guard, scope="read_only_uia", read_only=True)
    s.close()
    a = guard._load(real_guard)["approvals"][-1]
    assert s.ended == "uncertain_termination" and a["state"] == "uncertain" and a["termination"] == "uncertain_termination"


def test_a_launcher_stop_spends_the_approval_without_counting_as_the_owners(real_guard, monkeypatch):
    tok = guard.grant(real_guard, "read_only_uia", "可以")
    monkeypatch.setenv(guard.APPROVAL_ENV, tok)
    s = guard.Session("http://127.0.0.1:1", run_dir=real_guard, scope="read_only_uia", read_only=True)
    s.launcher_interrupted("signal:21")
    s.mark_completed()                                    # too late: the ending is already set
    s.close()
    data = guard._load(real_guard)
    a = data["approvals"][-1]
    assert s.ended == "interrupted_by_launcher" and a["state"] == "aborted" and not data.get("interruptions")
    with pytest.raises(guard.GuardViolation, match="approval_already_aborted"):
        guard.Session("http://127.0.0.1:1", run_dir=real_guard, scope="read_only_uia", read_only=True)


# ---- recovery and records ------------------------------------------------------------------------
def test_an_attempt_that_never_ended_is_recovered_once_and_left_as_it_was(tmp_path):
    out = tmp_path / "out"
    folder = srec.unique_run_folder(out / "runs", "t1")
    tok = guard.grant(out, "gui_input_heldout_v4", "可以")
    data = guard._load(out)
    data["approvals"][-1]["state"] = "used"
    guard._save(out, data)
    rec = srec.SessionRecord(folder, scope="gui_input_heldout_v4", session_id=folder.name, input_cap=380)
    rec.data["pid"] = 999999                                                     # long gone
    rec.approval_consumed(tok)
    before = (folder / srec.RECORD).read_bytes()
    found = srec.recover_incomplete(out)
    assert len(found) == 1 and found[0]["input_count"] == srec.INPUT_COUNT_UNVERIFIED
    assert (folder / srec.RECORD).read_bytes() == before                         # the record is untouched
    a = guard._load(out)["approvals"][-1]
    assert a["state"] == "uncertain" and a["termination"] == "uncertain_termination"   # still consumed
    again = srec.recover_incomplete(out)
    assert again[0]["already_recovered"] is True


def test_a_running_attempt_and_the_current_one_are_never_recovered(tmp_path):
    out = tmp_path / "out"
    a = srec.unique_run_folder(out / "runs", "live")
    srec.SessionRecord(a, scope="s", session_id=a.name, input_cap=380)            # this process: alive
    b = srec.unique_run_folder(out / "runs", "cur")
    r = srec.SessionRecord(b, scope="s", session_id=b.name, input_cap=380)
    r.data["pid"] = 999999
    r.save()
    assert srec.recover_incomplete(out, skip={b.name}) == []


def test_every_attempt_gets_a_fresh_folder(tmp_path):
    a = srec.unique_run_folder(tmp_path, "x", clock=lambda: 0)
    b = srec.unique_run_folder(tmp_path, "x", clock=lambda: 0)
    assert a != b and a.exists() and b.exists()


def test_the_approval_secret_is_never_written(R, monkeypatch):
    monkeypatch.setenv(guard.APPROVAL_ENV, "SECRET-TOKEN-0123456789")
    code, rec, folder = _run(R)
    for p in folder.rglob("*"):
        if p.is_file():
            assert "SECRET-TOKEN-0123456789" not in p.read_text(encoding="utf-8", errors="ignore"), p.name
    assert rec["approval"]["fingerprint"] == srec.fingerprint("SECRET-TOKEN-0123456789")


def test_no_browser_is_launched_and_no_sealed_case_is_loaded(R, monkeypatch):
    from app.browser import job_window

    def never(*a, **k):
        raise AssertionError("a sealed case was loaded")

    monkeypatch.setattr(R, "load_heldout", never)
    launches = len(job_window.LAUNCHES)
    _run(R)
    assert len(job_window.LAUNCHES) == launches
