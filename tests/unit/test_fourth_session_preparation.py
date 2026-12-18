"""Preparation for the fourth read-only live UIA session (owner, 2026-11-29), offline.

Before the session: the five conditions (tests/integration/live_preflight). In the session:
S10 the worker thread, S11 a planned stop in the middle of a long read, S12 the cleanup.

No window is opened, no UIA call is made and nothing is sent: every system call is a fake;
every "input" is a stand-in that only counts.
"""

from __future__ import annotations

import ctypes
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app.browser import job_window, runtime_router
from app.runtime import input_gate
from tests.integration import live_preflight as pre
from tests.integration import live_session_guard as guard
from tests.integration import scenario_results as results

ROOT = Path(__file__).resolve().parents[2]


def _runner():
    spec = importlib.util.spec_from_file_location("uia_readonly_live_check_4",
                                                  ROOT / "scripts" / "uia_readonly_live_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make_session(monkeypatch, tmp_path):
    monkeypatch.setattr(guard.OwnerWatch, "start", lambda self, timeout=5.0: (self._arm(), True)[1])
    monkeypatch.setattr(guard.OwnerWatch, "stop", lambda self: None)
    monkeypatch.setattr(guard, "block_outside_network", lambda: None)
    monkeypatch.setattr(guard, "owners_browser_windows", lambda: {"111"})
    monkeypatch.setenv("XIAOYAN_FORCE_FERNET", "1")
    monkeypatch.setenv(guard.APPROVAL_ENV, guard.grant(tmp_path, "read_only_uia", "可以"))
    monkeypatch.setattr(guard.Session, "_identity", staticmethod(lambda h: {"exists": False}))
    monkeypatch.setattr(guard.Session, "_send_close", staticmethod(lambda h: True))
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(runtime_router, "_window_we_work_in", lambda: {"window_handle": "900"})
    monkeypatch.setattr(bridge, "address_bar_url",
                        lambda h: {"ok": True, "shown": "127.0.0.1:4004/page/n399", "scheme_shown": False})
    return guard.Session("http://127.0.0.1:4004", run_dir=tmp_path, scope="read_only_uia", read_only=True,
                         paths={"/page/n399"})


# ---- 5. records ----------------------------------------------------------------------------------
def _records(tmp_path):
    out = tmp_path / "out"
    (out / "runs" / "r1" / "chrome_profile").mkdir(parents=True)
    (out / "report.json").write_text("{}", encoding="utf-8")
    (out / "runs" / "r1" / "scenarios.json").write_text('{"a": 1}', encoding="utf-8")
    (out / "runs" / "r1" / "chrome_profile" / "Cookies").write_text("x", encoding="utf-8")
    guard._save(out, {"approvals": [{"token": "t1", "state": "interrupted"},
                                    {"token": "t2", "state": "unused"}], "interruptions": []})
    return out


def test_records_are_hashed_without_the_browser_profile(tmp_path):
    out = _records(tmp_path)
    names = [str(p.relative_to(out)) for p in pre.record_files(out, root=tmp_path)]
    assert "report.json" in names and os.path.join("runs", "r1", "scenarios.json") in names
    assert not any("chrome_profile" in n for n in names)


def test_a_changed_or_missing_earlier_record_is_reported(tmp_path, monkeypatch):
    out = _records(tmp_path)
    monkeypatch.setattr(pre, "ROOT", tmp_path)
    before = pre.baseline(out, root=tmp_path)
    (out / "runs" / "r1" / "scenarios.json").write_text('{"a": 2}', encoding="utf-8")
    (out / "report.json").unlink()
    (out / "runs" / "r2").mkdir()
    (out / "runs" / "r2" / "scenarios.json").write_text("{}", encoding="utf-8")
    got = pre.compare(before, pre.baseline(out, root=tmp_path))
    assert not got["unchanged"]
    assert any("scenarios.json" in c for c in got["changed"]) and any("report.json" in m for m in got["missing"])
    assert any("r2" in a for a in got["added"])


def test_new_files_of_a_new_run_and_this_sessions_approval_are_not_changes(tmp_path):
    out = _records(tmp_path)
    before = pre.baseline(out, root=tmp_path)
    (out / "runs" / "r2").mkdir()
    (out / "runs" / "r2" / "report.json").write_text("{}", encoding="utf-8")
    data = guard._load(out)
    data["approvals"][1]["state"] = "completed"          # the approval this session ran under
    guard._save(out, data)
    got = pre.compare(before, pre.baseline(out, root=tmp_path))
    assert got["unchanged"] and got["sealed_unchanged"]


def test_an_earlier_approval_that_changed_is_reported(tmp_path):
    out = _records(tmp_path)
    before = pre.baseline(out, root=tmp_path)
    data = guard._load(out)
    data["approvals"][0]["state"] = "unused"
    guard._save(out, data)
    got = pre.compare(before, pre.baseline(out, root=tmp_path))
    assert not got["unchanged"] and got["earlier_approvals_changed"] == [0]


def test_the_sealed_file_is_checked_by_its_hash_only(tmp_path, monkeypatch):
    out = _records(tmp_path)
    before = pre.baseline(out, root=tmp_path)
    assert before["sealed"] == pre.SEALED_SHA256
    after = dict(before, sealed="0" * 64)
    assert not pre.compare(before, after)["unchanged"]


# ---- 2. leftovers ---------------------------------------------------------------------------------
def test_a_process_of_an_earlier_session_is_found_and_nothing_of_it_is_kept(tmp_path, monkeypatch):
    from app.bootstrap import procs

    out = tmp_path / "uia_readonly_live"
    me = os.getpid()
    table = {me: (50, "python.exe"), 50: (40, "python.exe"), 40: (1, "bash.exe"),
             200: (1, "chrome.exe"), 201: (1, "chrome.exe"), 202: (1, "python.exe"), 203: (1, "notepad.exe")}
    cmds = {me: "python scripts/uia_readonly_live_check.py --run",
            50: "python scripts/uia_readonly_live_check.py --run",     # the venv launcher
            40: "bash -c uia_readonly_live_check.py",
            200: f'chrome.exe --user-data-dir="{out}\\runs\\x\\chrome_profile" --secret-ish',
            201: 'chrome.exe --user-data-dir="C:\\Users\\me\\AppData\\Local\\Google\\Chrome\\User Data"',
            202: "python tests/integration/uia_identity_harness.py", 203: "notepad.exe"}
    monkeypatch.setattr(procs, "snapshot", lambda: table)
    monkeypatch.setattr(procs, "command_line", lambda pid: cmds.get(pid, ""))
    found = pre.leftovers(out, own_pid=me)
    assert sorted(f["pid"] for f in pre.blocking(found)) == [200, 202]
    assert all(set(f) <= {"pid", "program", "why", "shell"} for f in found)


def test_a_shell_that_ran_the_command_does_not_block_but_a_runner_does(tmp_path, monkeypatch):
    from app.bootstrap import procs

    out = tmp_path / "uia_readonly_live"
    me = os.getpid()
    # env.exe launched python and exited: the walk up from this process stops at it.
    table = {me: (77, "python.exe"), 300: (1, "bash.exe"), 301: (1, "python.exe")}
    cmds = {300: 'bash -c "env -u X python scripts/uia_readonly_live_check.py --preflight"',
            301: "python scripts/uia_readonly_live_check.py --run"}
    monkeypatch.setattr(procs, "snapshot", lambda: table)
    monkeypatch.setattr(procs, "command_line", lambda pid: cmds.get(pid, ""))
    found = pre.leftovers(out, own_pid=me)
    assert [f["pid"] for f in pre.blocking(found)] == [301]
    assert [f["pid"] for f in found if f.get("shell")] == [300]


# ---- 1. a fresh process / 4. window selection ----------------------------------------------------
@pytest.fixture
def clean_process(monkeypatch):
    """A test process is not fresh: earlier tests leave a worker that never returns, a window
    chosen, launches noted - exactly what the real preflight must refuse. Shown here as clean."""
    monkeypatch.setattr(job_window, "LAUNCHES", [])
    monkeypatch.setattr(runtime_router, "_NORMAL_HANDLE", {"handle": None})
    monkeypatch.setattr(pre, "_session_threads", lambda: [])
    input_gate.reset_for_tests()


def test_a_fresh_process_reads_as_fresh_and_a_used_one_does_not(monkeypatch, clean_process):
    assert pre.process_is_fresh()["ok"]
    monkeypatch.setattr(job_window, "LAUNCHES", [{"pid": 1, "at": time.time()}])
    assert not pre.process_is_fresh()["ok"]
    monkeypatch.setattr(job_window, "LAUNCHES", [])
    monkeypatch.setitem(runtime_router._NORMAL_HANDLE, "handle", "123")
    assert not pre.process_is_fresh()["ok"]
    monkeypatch.setitem(runtime_router._NORMAL_HANDLE, "handle", None)
    input_gate.arm(session="x", mode="read_only")
    try:
        assert not pre.process_is_fresh()["ok"]
    finally:
        input_gate.reset_for_tests()
    assert pre.process_is_fresh()["ok"]


def test_only_this_sessions_own_window_may_be_closed(tmp_path):
    got = pre.selection_rules(tmp_path)
    assert got["ok"]
    assert got["cases"]["own_window"]["may_close"]
    assert got["cases"]["owner_window"]["why"] == "owner_window"


# ---- 3. the gate and the approvals ---------------------------------------------------------------
def test_the_gate_self_test_passes_calls_no_input_and_leaves_the_gate_fresh(clean_process):
    got = pre.gate_self_test()
    assert got["ok"], got
    assert got["stand_in_inputs_called"] == 0
    assert got["revoked_worker"] == {"input": "refused:session_ended", "read": "refused:session_ended"}
    assert pre.process_is_fresh()["ok"]


def test_no_approval_on_record_can_start_a_session(tmp_path, monkeypatch):
    monkeypatch.delenv(guard.APPROVAL_ENV, raising=False)
    guard._save(tmp_path, {"approvals": [{"token": "a", "state": "interrupted", "granted_at": 1},
                                         {"token": "b", "state": "unused", "granted_at": 5}],
                           "interruptions": [{"at": 10}]})
    got = pre.approvals_state(tmp_path)
    assert got["ok"] and got["usable_now"] == 0 and not got["token_in_environment"]


def test_the_session_starts_only_under_exactly_one_new_approval(tmp_path, monkeypatch, clean_process):
    monkeypatch.setenv(guard.APPROVAL_ENV, guard.grant(tmp_path, "read_only_uia", "可以"))
    got = pre.run(tmp_path, self_test=False)
    assert got["checks"]["3_gate_and_approvals"]["ok"]
    monkeypatch.setenv(guard.APPROVAL_ENV, guard.grant(tmp_path, "read_only_uia", "再一次"))
    assert not pre.run(tmp_path, self_test=False)["checks"]["3_gate_and_approvals"]["ok"]


def test_preflight_in_a_process_of_its_own_writes_a_new_file_and_opens_nothing(tmp_path):
    env = dict(os.environ, XIAOYAN_READONLY_OUT=str(tmp_path / "out"))
    env.pop(guard.APPROVAL_ENV, None)
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "uia_readonly_live_check.py"), "--preflight"],
                       cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert p.returncode == 0, p.stdout + p.stderr
    files = list((tmp_path / "out" / "preflight").glob("*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert data["ok"] and data["checks"]["3_gate_and_approvals"]["gate_self_test"]["stand_in_inputs_called"] == 0
    assert data["checks"]["1_fresh_process"]["browser_launches"] == 0


def test_run_refuses_before_taking_an_approval_when_the_preflight_fails(tmp_path):
    env = dict(os.environ, XIAOYAN_READONLY_OUT=str(tmp_path / "out"))
    env.pop(guard.APPROVAL_ENV, None)                         # no approval: condition 3 fails
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "uia_readonly_live_check.py"), "--run"],
                       cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert p.returncode == 4 and "REFUSED: preflight" in p.stdout
    assert not (tmp_path / "out" / "runs").exists()


# ---- S10 / S11 -----------------------------------------------------------------------------------
@pytest.fixture
def s11(monkeypatch, tmp_path):
    mod = _runner()
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(mod, "PLANNED_STOP_AFTER_S", 0.3)
    census = {"n": 0}

    def fake_census(h, name=None):
        input_gate.check_read("census")              # where the real read starts (bridge._uia)
        census["n"] += 1
        time.sleep(0.02)
        input_gate.check_read("census_part")         # between its parts
        return {"elements_counted": 1200}

    monkeypatch.setattr(bridge, "page_census", fake_census)
    session = make_session(monkeypatch, tmp_path)
    rec = results.Recorder(tmp_path / "scenarios.json", mod.SCENARIOS)

    from tests.unit._proven_window import open_proven

    def page(path, want=0):
        open_proven(monkeypatch, session, profile=str(tmp_path / "p"))
        return "900"

    yield mod, session, rec, page, census
    # The worker ends BEFORE the fakes are taken back and the gate is reset: a worker left
    # running would otherwise go on with the real page reader, unrevoked.
    input_gate.halt("test_over")
    input_gate.revoke(session.session_id)
    session.worker.stop()
    assert session.worker.rest(5.0), "the worker did not end"
    input_gate.disarm()


def test_s11_a_planned_stop_ends_the_long_read_and_refuses_every_late_action(s11):
    mod, session, rec, page, census = s11
    mod.run_worker_checks("http://127.0.0.1:4004", session, "", rec, page=page, close=lambda h: None)
    assert rec.state_of("S10") == results.COMPLETED and rec.state_of("S11") == results.COMPLETED
    r = rec.data["scenarios"]["S11"]["parts"]["result"]
    assert r["stop_to_session_returned_ms"] is not None and r["stop_to_session_returned_ms"] < 200
    assert r["reads_before_stop"] > 0 and r["reads_after_stop"] <= 1
    late = {x["what"]: x["result"] for x in r["late"]}
    # Refused because the gate halted (the stop's first instant), because the session is read
    # only, or because it was revoked a moment later: which rule a late call meets first depends
    # on timing; every one refuses, and no stand-in is ever called.
    assert late["uia_read"] in ("refused:owner_input", "refused:session_ended")
    for what in ("stand_in_click", "stand_in_key", "stand_in_uia_invoke", "store_a_read", "choose_window"):
        assert late[what] in ("refused:owner_input", "refused:session_ended", "refused:read_only_session"),             (what, late[what])
    assert r["stand_in_calls"] == 0 and r["inputs_dispatched"] == 0
    assert r["main_thread_input"].startswith("refused") and r["next_step"] == "refused:OwnerActive"
    assert r["worker_ended_its_step"] is True and r["session_end"] == "interrupted_by_owner"
    s10 = rec.data["scenarios"]["S10"]["parts"]["result"]
    assert s10["runner_is_main_thread"] and s10["inputs_attempted"] == 0
    assert s10["gate"]["mode"] == "read_only" and s10["gate"]["read_only_latched"]


def test_s11_the_owners_own_input_before_the_planned_stop_is_a_real_stop(s11, monkeypatch):
    mod, session, rec, page, census = s11
    monkeypatch.setattr(mod, "PLANNED_STOP_AFTER_S", 5.0)

    def owner():
        time.sleep(0.15)
        session.watch.real_input("hook:mouse_move:owner", {"category": "mouse_move", "verdict": "owner"})

    threading.Thread(target=owner, daemon=True).start()
    with pytest.raises(guard.OwnerActive):
        mod.run_worker_checks("http://127.0.0.1:4004", session, "", rec, page=page, close=lambda h: None)
    assert rec.state_of("S11") != results.COMPLETED


def test_s10_counts_uia_calls_by_thread(monkeypatch):
    mod = _runner()
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(bridge, "_uia", lambda: "automation")
    mod.count_uia_threads()
    mod.count_uia_threads()                                    # wrapped once
    assert bridge._uia() == "automation"
    t = threading.Thread(target=bridge._uia)
    t.start()
    t.join()
    assert mod.UIA_CALLS[threading.get_ident()]["calls"] == 1 and len(mod.UIA_CALLS) == 2


# ---- S12 -----------------------------------------------------------------------------------------
def test_s12_records_the_cleanup_after_the_session_closed(tmp_path, monkeypatch):
    mod = _runner()
    from tests.integration import live_preflight as pre_mod

    monkeypatch.setattr(pre_mod, "leftovers", lambda out, own_pid=None: [])
    monkeypatch.setattr(ctypes.windll.user32, "IsWindow", lambda h: 1)
    monkeypatch.setattr(input_gate, "cleanup_ledger", lambda: [{"kind": "window_close", "detail": "900"}])

    class S:
        owners = {"111", "112"}
        windows = {"900": {"closed": True}, "901": {"closed": False, "found_later": True}}
        cleanup_report = [{"window": "job", "closed": True}]
        unresolved = [{"kind": "window", "why": "left_untouched_or_not_closed"}]
        gate_after_close = "disarmed"

    rec = results.Recorder(tmp_path / "scenarios.json", mod.SCENARIOS)
    rec.stop("owner_input")                                    # recorded however the run ended
    report: dict = {}
    mod.record_cleanup(S(), rec, report)
    r = rec.data["scenarios"]["S12"]["parts"]["result"]
    assert rec.state_of("S12") == results.COMPLETED and "cleanup_record_error" not in report
    assert r["windows_opened"] == 2 and r["windows_closed"] == 1 and r["windows_found_later"] == 1
    assert r["cleanup_on_an_owner_window"] == 0 and r["cleanup_on_a_window_not_opened_here"] == 0
    assert r["owner_windows_still_open"] == 2 and r["unresolved"]


def test_each_run_uses_a_new_profile_inside_its_own_folder():
    src = (ROOT / "scripts" / "uia_readonly_live_check.py").read_text(encoding="utf-8")
    assert 'profile = str(folder / "chrome_profile")' in src
    assert 'str(OUT / "chrome_profile")' not in src
