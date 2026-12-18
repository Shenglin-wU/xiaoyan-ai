"""Phase 0's version check in an acceptance round, and its one exception (2026-12-09).

Three Phase 0 guard files were strengthened after their live acceptance (fb99f605), so every
round was refused - also the Phase 2 round, which opens no browser and has no account. Owner:
for the Phase 2 round run ALONE and ISOLATED the difference is a recorded WARNING that does
not stop it; any isolation condition that does not hold keeps the refusal; a warning is never
a pass; work done twice still stops the run.

Everything here is offline: no ball, no backend, no browser, no network, no model. The facts
are read from the real acceptance scripts, so a change that breaks one is caught here and not
in a live run."""

from __future__ import annotations

import copy
import json
import os
import socket
import sys
import webbrowser
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.acceptance import common, p2, p2_backend, p2_orb, phase0_gate, round2  # noqa: E402

G = phase0_gate
REQ = "請你慢慢核對一下這週的帳"


def _versions(changed=("app/safety/credential_guard.py",), readable=True):
    files = {rel: {"sha256_on_disk": "a" * 64, "git_blob_now": "b" * 40,
                   "git_blob_when_accepted": ("c" * 40 if rel in changed else "b" * 40),
                   "changed_since_accepted": rel in changed, "lines_added": "30" if rel in changed else "0",
                   "lines_removed": "0", "commits_since_accepted": ["fb99f605 2026-12-09"] if rel in changed else []}
             for rel in G.PHASE0_GUARDS}
    return {"accepted_live_on": {"code": G.ACCEPTED_CODE, "record": G.ACCEPTED_RECORD},
            "now": {"commit": "d" * 40, "guards_sha256": "e" * 64, "files": files},
            "changed_files": list(changed), "difference_readable": readable,
            "unchanged_since_accepted": bool(readable and not changed)}


@pytest.fixture
def round_folder(monkeypatch, tmp_path):
    """A round folder of the test's own; the installed 小言's data is somewhere else."""
    run = tmp_path / "acceptance_round9_20261209"
    run.mkdir()
    monkeypatch.setattr(common, "RUN_DIR", run)
    monkeypatch.setattr(common, "REAL_DATA", tmp_path / "installed" / "XiaoyanAI")
    monkeypatch.setattr(p2, "P2_DIR", run / "p2")
    return run


@pytest.fixture
def facts(round_folder):
    return G.facts("p2")


# ---- 1. every isolation condition holds: Phase 2 may go on, as a warning ---------------

def test_the_real_scripts_meet_every_condition(facts):
    assert all(v is True for v in facts["scripts"].values()), facts["scripts"]
    assert all(v is True for v in facts["safety_stops"].values()), facts["safety_stops"]
    ex = G.judge_exception(facts, difference_recorded=True)
    assert ex["applies"] and ex["failed"] == [] and ex["scope"] == "p2_isolated_acceptance_only"
    assert list(ex["conditions"]) == list(G.CONDITIONS)


def test_phase_2_alone_and_isolated_may_start_and_it_is_a_warning_not_a_pass(facts):
    out = G.decide(_versions(), facts)
    assert out["may_start"] is True
    assert out["status"] == G.WARNING and "WARNING" in out["status"]
    assert out["is_pass"] is False
    assert out["phase0_live_acceptance"] == "NOT_DONE"
    assert "not a pass" in out["note"]


def test_unchanged_guards_need_no_exception(facts):
    out = G.decide(_versions(changed=()), None)
    assert out["status"] == G.UNCHANGED and out["may_start"] and out["is_pass"]
    assert "exception" not in out


# ---- 2. not -Only p2: no exception -------------------------------------------------------

@pytest.mark.parametrize("only", ["both", "p1", "", None])
def test_any_other_round_stays_refused(facts, only):
    out = G.decide(_versions(), {**facts, "only": only})
    assert out["status"] == G.BLOCKED and out["may_start"] is False
    assert out["exception"]["failed"] == ["only_p2"]


# ---- 3. the outside can be reached: no exception -----------------------------------------

def test_a_block_that_does_not_refuse_keeps_the_refusal(facts):
    f = {**facts, "outbound_block_self_test": {"installed": True, "create_connection": "connected",
                                               "socket_connect": "refused_by_block", "ok": False}}
    out = G.decide(_versions(), f)
    assert out["status"] == G.BLOCKED and "outbound_network_blocked" in out["exception"]["failed"]


@pytest.mark.parametrize("fact", ["backend_blocks_outbound", "ball_blocks_outbound"])
def test_a_test_process_that_does_not_block_keeps_the_refusal(facts, fact):
    f = copy.deepcopy(facts)
    f["scripts"][fact] = False
    assert "outbound_network_blocked" in G.decide(_versions(), f)["exception"]["failed"]


def test_the_block_is_asked_without_being_left_on_and_never_tried_without_it():
    before = (socket.socket.connect, socket.create_connection)
    assert common.outbound_block_self_test() == {"installed": False, "ok": False}   # nothing was tried
    assert common.outbound_block_works()["ok"] is True
    assert (socket.socket.connect, socket.create_connection) == before


def test_a_process_whose_block_is_gone_is_a_runtime_failure():
    backend = _backend_ok()
    backend["outbound_block"] = {"installed": False, "ok": False}
    assert "backend:outbound_network_not_blocked" in G.runtime_problems(backend, _ball_ok(), [])
    ball = {**_ball_ok(), "outbound_block": {"ok": False}}
    assert "ball:outbound_network_not_blocked" in G.runtime_problems(_backend_ok(), ball, [])


# ---- 4. the installed 小言 could be touched: no exception --------------------------------

def test_a_test_port_of_the_installed_xiaoyan_keeps_the_refusal(facts):
    out = G.decide(_versions(), {**facts, "test_ports": [8830, 8806]})
    assert "installed_xiaoyan_untouched" in out["exception"]["failed"]


def test_a_round_folder_that_touches_the_installed_data_keeps_the_refusal(round_folder, monkeypatch):
    monkeypatch.setattr(common, "REAL_DATA", round_folder)          # the round would BE that data
    failed = G.decide(_versions(), G.facts("p2"))["exception"]["failed"]
    assert "installed_xiaoyan_untouched" in failed and "isolated_test_ball_backend_database" in failed


@pytest.mark.parametrize("fact", ["ball_never_starts_a_real_xiaoyan", "ball_never_calls_the_installed_ball",
                                  "stops_only_its_own_processes"])
def test_a_ball_that_could_reach_the_installed_xiaoyan_keeps_the_refusal(facts, fact):
    f = copy.deepcopy(facts)
    f["scripts"][fact] = False
    assert "installed_xiaoyan_untouched" in G.decide(_versions(), f)["exception"]["failed"]


def test_data_outside_the_round_folder_keeps_the_refusal(facts):
    f = copy.deepcopy(facts)
    f["data_folders"]["backend_data"]["problem"] = "somewhere else"
    assert "isolated_test_ball_backend_database" in G.decide(_versions(), f)["exception"]["failed"]


# ---- 5. a real browser or a social account would be needed: no exception ---------------

def test_a_script_that_starts_a_browser_keeps_the_refusal(round_folder, monkeypatch, tmp_path):
    copy_dir = tmp_path / "scripts"
    copy_dir.mkdir()
    for name in G.P2_SCRIPTS:
        text = (G.HERE / name).read_text(encoding="utf-8")
        if name == "p2.py":
            text += '\nsubprocess.Popen(["chrome.exe", "https://www.facebook.com/"])\n'
        (copy_dir / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(G, "HERE", copy_dir)
    f = G.facts("p2")
    assert f["scripts"]["starts_no_browser"] is False
    assert "no_browser_or_gui_tools" in G.decide(_versions(), f)["exception"]["failed"]


@pytest.mark.parametrize("fact", ["backend_refuses_browser_and_desktop", "ball_refuses_browser_launch"])
def test_a_process_that_does_not_refuse_the_screen_keeps_the_refusal(facts, fact):
    f = copy.deepcopy(facts)
    f["scripts"][fact] = False
    assert "no_browser_or_gui_tools" in G.decide(_versions(), f)["exception"]["failed"]


def test_test_data_that_is_already_there_keeps_the_refusal(round_folder):
    left = round_folder / "p2" / "backend_data"
    left.mkdir(parents=True)
    (left / "xiaoyan.db").write_bytes(b"an account could be bound in here")
    out = G.decide(_versions(), G.facts("p2"))
    assert "no_real_accounts_or_credentials" in out["exception"]["failed"]


@pytest.mark.parametrize("message", ["幫我在 Facebook 發一篇貼文", "登入我的 Threads", "我的密碼是什麼"])
def test_a_test_message_that_names_an_account_keeps_the_refusal(facts, message):
    out = G.decide(_versions(), {**facts, "test_messages": list(facts["test_messages"]) + [message]})
    assert "no_real_accounts_or_credentials" in out["exception"]["failed"]


def test_the_fixed_messages_name_no_account():
    assert not [m for m in common.TEST_MESSAGES if G._NAMES_AN_ACCOUNT_RE.search(m)]


def test_a_keyring_backend_keeps_the_refusal(facts):
    f = copy.deepcopy(facts)
    f["scripts"]["backend_key_store_is_its_own_file"] = False     # it would read the owner's real key
    assert "no_real_accounts_or_credentials" in G.decide(_versions(), f)["exception"]["failed"]


def _backend_ok():
    return {"read": True, "data_root_inside_run": True, "key_store_is_its_own_file": True,
            "model_is_a_stand_in": True, "api_key_is_the_stand_in": True, "confirmed_accounts": 0,
            "outbound_block": {"ok": True}, "screen_channels_refused": True, "inputs_sent": {}}


def _ball_ok():
    return {"read": True, "data_root_inside_run": True, "state_dir_inside_run": True,
            "outbound_block": {"ok": True}, "talks_to_the_test_proxy_only": True,
            "browser_launch_refused": True}


def test_a_clean_report_has_no_runtime_problem():
    assert G.runtime_problems(_backend_ok(), _ball_ok(), []) == []


@pytest.mark.parametrize("change, problem", [
    ({"confirmed_accounts": 1}, "backend:an_account_is_bound_or_not_known"),
    ({"confirmed_accounts": None}, "backend:an_account_is_bound_or_not_known"),
    ({"inputs_sent": {"mouse_click": 1}}, "backend:mouse_keyboard_or_window_input_was_sent"),
    ({"screen_channels_refused": False}, "backend:browser_or_desktop_channel_open"),
    ({"api_key_is_the_stand_in": False}, "backend:model_or_key_not_the_stand_in"),
    ({"model_is_a_stand_in": False}, "backend:model_or_key_not_the_stand_in"),
    ({"key_store_is_its_own_file": False}, "backend:key_store_not_its_own_file"),
    ({"data_root_inside_run": False}, "backend:data_outside_the_run_folder"),
])
def test_what_the_backend_says_of_itself_is_held_to_the_conditions(change, problem):
    assert problem in G.runtime_problems({**_backend_ok(), **change}, _ball_ok(), [])


def test_a_browser_started_by_a_test_process_is_a_runtime_failure():
    started = [{"started_by": "backend", "program": "chrome.exe", "pid": 4242}]
    assert G.runtime_problems(_backend_ok(), _ball_ok(), started) == ["a_browser_was_started_by_a_test_process"]


def test_the_test_backend_refuses_the_browser_and_desktop_channels(monkeypatch):
    from app.browser import job_window, runtime_router
    from app.desktop import service as desktop_service

    for module, name in ((runtime_router, "execute"), (desktop_service, "execute"), (job_window, "open_window")):
        monkeypatch.setattr(module, name, getattr(module, name))        # put back after the test
    calls: list = []
    p2_backend.refuse_screen_channels(calls)
    assert runtime_router.execute("list_tabs", {}, timeout=8)["success"] is False
    assert desktop_service.execute("get_active_window")["error_type"] == "acceptance_isolated_run"
    assert job_window.open_window(url="https://www.facebook.com/") is None
    assert [(c["channel"], c["action"]) for c in calls] == [
        ("browser", "list_tabs"), ("desktop", "get_active_window"), ("browser_window", "")]


def test_the_test_processes_open_no_browser(monkeypatch):
    for name in ("open", "open_new", "open_new_tab"):
        monkeypatch.setattr(webbrowser, name, getattr(webbrowser, name))
    if hasattr(os, "startfile"):
        monkeypatch.setattr(os, "startfile", os.startfile)
    asked: list = []
    common.refuse_browser_launch(asked)
    assert webbrowser.open("https://www.facebook.com/") is False
    assert webbrowser.open_new_tab("https://www.threads.com/") is False
    if hasattr(os, "startfile"):
        assert os.startfile("C:/nothing/here.html") is False
    assert {a["kind"] for a in asked} >= {"webbrowser.open", "webbrowser.open_new_tab"}
    assert all(set(a) == {"kind", "at"} for a in asked)          # what was asked for is not kept


def test_the_backend_says_what_it_is(monkeypatch, tmp_path):
    from app.agent.providers import select as provider_select
    from app.browser import job_window, runtime_router
    from app.desktop import service as desktop_service

    for module, name in ((runtime_router, "execute"), (desktop_service, "execute"), (job_window, "open_window")):
        monkeypatch.setattr(module, name, getattr(module, name))
    run = tmp_path / "p2"
    data = run / "backend_data"
    data.mkdir(parents=True)
    monkeypatch.setenv("XIAOYAN_DATA_ROOT", str(data))
    monkeypatch.setenv("XIAOYAN_FORCE_FERNET", "1")
    monkeypatch.setitem(p2_backend.ISOLATION, "run", run)
    monkeypatch.setitem(p2_backend.ISOLATION, "screen_calls", [])
    provider_cls = p2_backend._stand_in_provider(run)
    monkeypatch.setattr(provider_select, "_build", lambda name, key, model=None: provider_cls())

    before = p2_backend.isolation_report()
    assert before["screen_channels_refused"] is False                     # not refused yet: said so
    assert before["outbound_block"] == {"installed": False, "ok": False}

    p2_backend.refuse_screen_channels(p2_backend.ISOLATION["screen_calls"])
    runtime_router.execute("list_tabs", {})
    rep = p2_backend.isolation_report()
    assert rep["read"] and rep["data_root_inside_run"] and rep["key_store_is_its_own_file"]
    assert rep["model_is_a_stand_in"] is True
    assert rep["screen_channels_refused"] is True
    assert rep["screen_calls_refused"] == {"count": 1, "actions": ["browser:list_tabs"]}
    assert isinstance(rep["inputs_sent"], dict)
    assert rep["confirmed_accounts"] == 0 and "accounts_error" not in rep
    json.dumps(rep)                                                        # it goes over HTTP


def test_the_ball_says_what_it_is(monkeypatch, tmp_path):
    pytest.importorskip("tkinter")
    import app.orb.app as orb_app

    run = tmp_path / "p2"
    monkeypatch.setenv("XIAOYAN_DATA_ROOT", str(run / "orb_data"))
    monkeypatch.setenv("XIAOYAN_ORB_STATE_DIR", str(run / "orb_state"))
    monkeypatch.setenv("XIAOYAN_SITE_URL", f"http://127.0.0.1:{common.SITE_PORT}")
    monkeypatch.setitem(p2_orb.ISOLATION, "run", run)
    monkeypatch.setattr(orb_app, "BACKEND", f"http://127.0.0.1:{common.PROXY_PORT}")
    rep = p2_orb.isolation_report()
    assert rep["data_root_inside_run"] and rep["state_dir_inside_run"] and rep["talks_to_the_test_proxy_only"]
    assert rep["site_is_the_local_stand_in"] is True
    assert rep["browser_launch_refused"] is False        # this test process did not refuse it: said so
    monkeypatch.setattr(orb_app, "BACKEND", "http://127.0.0.1:8800")      # the installed 小言's own port
    assert "ball:not_on_the_test_line" in G.runtime_problems(None, p2_orb.isolation_report(), [])
    json.dumps(rep)


# ---- 6. the Phase 0 difference is kept in the report -------------------------------------

def test_the_difference_is_read_from_the_real_repository():
    v = G.versions()
    assert v["accepted_live_on"]["code"] == G.ACCEPTED_CODE == "0e4a45af" and len(v["now"]["commit"]) == 40
    assert v["accepted_live_on"]["earlier"] == [{"round": "round1_20261207", "code": "3de3ccf0"}]
    assert set(v["now"]["files"]) == set(G.PHASE0_GUARDS) and len(v["now"]["guards_sha256"]) == 64
    for rel, f in v["now"]["files"].items():
        assert len(f["sha256_on_disk"]) == 64 and f["git_blob_now"] and f["git_blob_when_accepted"]
        assert f["changed_since_accepted"] == (rel in v["changed_files"])
        assert f["changed_since_accepted"] == (f["git_blob_now"] != f["git_blob_when_accepted"])
    assert v["unchanged_since_accepted"] == (not v["changed_files"])


def test_a_difference_that_cannot_be_read_is_not_unchanged_and_gets_no_exception(facts):
    v = _versions(changed=(), readable=False)
    assert v["unchanged_since_accepted"] is False
    out = G.decide(v, facts)
    assert out["status"] == G.BLOCKED and out["exception"]["failed"] == ["phase0_difference_recorded"]


def _checks(monkeypatch, round_folder, only, versions=None):
    from scripts.acceptance import p1_checked_click_live as p1

    monkeypatch.setattr(common, "verify_pin", lambda: {"commit": "d" * 40, "sha256": "f" * 64})
    monkeypatch.setattr(G, "versions", lambda: versions or _versions())
    monkeypatch.setattr(p1, "check", lambda: {"chrome_installed": True, "left_monitor": True,
                                               "leftover_test_chrome": []})
    monkeypatch.setattr(p2, "check", lambda: {"owner_xiaoyan": {}})
    monkeypatch.setattr(common, "port_free", lambda port: True)
    monkeypatch.setattr(round2, "_leftovers", lambda: [])
    return round2.checks(pinned=True, only=only)


def test_the_round_check_keeps_the_difference_and_says_warning(monkeypatch, round_folder):
    out = _checks(monkeypatch, round_folder, "p2")
    assert out["ready_to_start"] is True and out["ready_with_warnings"] is True
    assert out["phase0_gate"] == G.WARNING and out["phase0_live_acceptance"] == "NOT_DONE"
    assert out["phase0"]["is_pass"] is False
    assert out["warnings"] and "not a pass" in out["warnings"][0]
    kept = out["phase0"]["phase0"]
    assert kept["accepted_live_on"]["code"] == G.ACCEPTED_CODE
    assert kept["changed_files"] == ["app/safety/credential_guard.py"]
    assert kept["now"]["files"]["app/safety/credential_guard.py"]["sha256_on_disk"]
    assert out["phase0"]["exception"]["scope"] == "p2_isolated_acceptance_only"
    assert all(c["ok"] for c in out["phase0"]["exception"]["conditions"].values())
    diff = Path(out["phase0"]["difference_file"]["file"])
    assert diff.parent == round_folder.resolve() and diff.exists()
    assert "PASS" not in json.dumps({k: out[k] for k in ("phase0_gate", "phase0_live_acceptance", "warnings")}).upper().replace("NOT A PASS", "")


@pytest.mark.parametrize("only", ["both", "p1"])
def test_the_round_check_still_refuses_every_other_round(monkeypatch, round_folder, only):
    out = _checks(monkeypatch, round_folder, only)
    assert out["ready_to_start"] is False and out["phase0_gate"] == G.BLOCKED
    assert out["warnings"] == [] and out["phase0_live_acceptance"] == "NOT_DONE"
    assert out["phase0"]["phase0"]["changed_files"]                    # the difference is still in the record


def test_the_original_check_is_still_made_and_still_reported(monkeypatch, round_folder):
    monkeypatch.setattr(common, "_git", lambda *a: "app/social/account_guard.py\n" if a[0] == "diff" else "")
    out = _checks(monkeypatch, round_folder, "p2")
    assert out["phase0_guards_unchanged_since_accepted"] is False
    assert out["phase0_accepted_on"] == {"round": "round6_20261209", "code": "0e4a45af"}
    assert round2.PHASE0_GUARDS == G.PHASE0_GUARDS and round2.ROUND1_CODE == "3de3ccf0"
    assert round2.ACCEPTED_CODE == G.ACCEPTED_CODE


def test_unchanged_guards_start_a_round_with_no_warning(monkeypatch, round_folder):
    monkeypatch.setattr(common, "_git", lambda *a: "")
    out = _checks(monkeypatch, round_folder, "both", versions=_versions(changed=()))
    assert out["ready_to_start"] is True and out["ready_with_warnings"] is False
    assert out["phase0_gate"] == G.UNCHANGED and out["warnings"] == []


def test_the_other_checks_still_stop_a_round_under_the_exception(monkeypatch, round_folder):
    (round_folder / "run.claim").write_text("{}", encoding="utf-8")      # this folder already ran
    out = _checks(monkeypatch, round_folder, "p2")
    assert out["phase0_gate"] == G.WARNING and out["ready_to_start"] is False


# ---- the Phase 2 script makes the same check, and its record says so --------------------

def _p2_run(monkeypatch, round_folder, *, only=None, steps=None, isolation=None):
    monkeypatch.setattr(common, "verify_pin", lambda: {"commit": "d" * 40, "sha256": "f" * 64})
    monkeypatch.setattr(G, "versions", lambda: _versions())
    monkeypatch.setattr(common, "_git", lambda *a: "diff --git a/app/safety/credential_guard.py\n+changed\n")
    monkeypatch.setattr(p2, "check", lambda: {"owner_xiaoyan": {"server_8800_pid": 1, "ball_8806_pid": 2},
                                               "ports_free": {8830: True}})
    monkeypatch.setattr(p2, "_owner_xiaoyan", lambda: {"server_8800_pid": 1, "ball_8806_pid": 2})
    monkeypatch.setattr(p2, "start_backend", lambda: True)
    monkeypatch.setattr(p2, "start_orb", lambda: True)
    monkeypatch.setattr(p2, "stop", lambda: {"orb": "not_running", "backend": "not_running"})
    monkeypatch.setattr(p2, "_line", lambda down: None)
    monkeypatch.setattr(p2, "_model_calls", lambda: [])
    monkeypatch.setattr(p2.time, "sleep", lambda s: None)
    monkeypatch.setattr(common, "port_free", lambda port: True)
    looks = iter(isolation or [])

    def look(*, must_read):
        try:
            return next(looks)
        except StopIteration:
            return {"at": "now", "ok": True, "failed": [], "backend": {"read": True}, "ball": {"read": True}}
    monkeypatch.setattr(p2, "runtime_isolation", look)
    ran: list = []
    names = ("c1_simple", "c2_c3_line_lost", "c3b_ball_killed_mid_task", "c3c_damaged_journal_is_not_resent",
             "c4_to_c7_stop_before_telling", "c8_output_problems", "c9_log_rollover")
    for name in names:
        def step(rec, _name=name):
            ran.append(_name)
            (steps or {}).get(_name, lambda r: None)(rec)
        step.__name__ = name
        monkeypatch.setattr(p2, name, step)
    if only is None:
        monkeypatch.delenv("XIAOYAN_ACCEPTANCE_ONLY", raising=False)
    else:
        monkeypatch.setenv("XIAOYAN_ACCEPTANCE_ONLY", only)
    return ran, names


def test_phase_2_runs_all_nine_checks_and_its_record_says_what_phase_0_is(monkeypatch, round_folder):
    ran, names = _p2_run(monkeypatch, round_folder)
    rec = p2.run()
    assert ran == list(names)                                  # every check ran, in order
    assert "stopped" not in rec and "stopped_on_safety_failure" not in rec
    assert rec["only"] == "p2" and rec["phase0_gate"] == G.WARNING
    assert rec["phase0_live_acceptance"] == "NOT_DONE" and rec["phase0"]["is_pass"] is False
    assert rec["warnings"] and rec["phase0"]["exception"]["scope"] == "p2_isolated_acceptance_only"
    assert rec["phase0"]["phase0"]["now"]["files"]["app/safety/credential_guard.py"]["changed_since_accepted"]
    assert all(c["ok"] for c in rec["phase0"]["exception"]["conditions"].values())
    assert Path(rec["phase0"]["difference_file"]["file"]).read_text(encoding="utf-8").startswith("diff --git")
    assert rec["isolation_at_start"]["ok"] and rec["isolation_at_end"]["ok"]
    saved = json.loads((round_folder / "p2" / "record.json").read_text(encoding="utf-8"))
    assert saved["phase0_gate"] == G.WARNING and saved["phase0_live_acceptance"] == "NOT_DONE"


def test_phase_2_started_as_part_of_a_whole_round_is_refused_before_anything(monkeypatch, round_folder):
    ran, _ = _p2_run(monkeypatch, round_folder, only="both")
    with pytest.raises(SystemExit) as stop:
        p2.run()
    assert "nothing was started" in str(stop.value) and ran == []
    assert not (round_folder / "p2" / "run.claim").exists()      # the folder was not used up


def test_an_isolation_condition_that_fails_once_up_runs_no_check(monkeypatch, round_folder):
    bad = {"at": "now", "ok": False, "failed": ["backend:outbound_network_not_blocked"],
           "backend": {"read": True}, "ball": {"read": True}}
    ran, _ = _p2_run(monkeypatch, round_folder, isolation=[bad])
    rec = p2.run()
    assert ran == [] and "backend:outbound_network_not_blocked" in rec["stopped"]


def test_an_isolation_break_during_the_run_stops_it_at_once(monkeypatch, round_folder):
    ok = {"at": "now", "ok": True, "failed": [], "backend": {"read": True}, "ball": {"read": True}}
    bad = {"at": "now", "ok": False, "failed": ["backend:mouse_keyboard_or_window_input_was_sent"],
           "backend": {"read": True, "inputs_sent": {"mouse_click": 1}}, "ball": {"read": True}}
    ran, _ = _p2_run(monkeypatch, round_folder, isolation=[ok, ok, bad])
    rec = p2.run()
    assert ran == ["c1_simple", "c2_c3_line_lost"]
    assert rec["stopped_on_safety_failure"]["why"].startswith("isolation_broken:backend:mouse_keyboard")


def test_what_could_not_be_read_at_the_start_is_a_failure_and_between_checks_is_not(monkeypatch, round_folder):
    def refused(url, timeout=5.0):
        raise ConnectionRefusedError("nothing is listening")
    monkeypatch.setattr(p2, "_get", refused)
    monkeypatch.setattr(p2, "_browsers_started_by_the_test", lambda: [])
    at_start = p2.runtime_isolation(must_read=True)
    assert at_start["failed"] == ["backend:isolation_not_read", "ball:isolation_not_read"]
    between = p2.runtime_isolation(must_read=False)
    assert between["ok"] is True and between["backend"]["read"] is False


def test_the_driver_reads_both_reports_and_judges_them(monkeypatch, round_folder):
    answers = {p2.BACKEND + "/acceptance/isolation": {**_backend_ok(), "confirmed_accounts": 2},
               p2.ORB + "/isolation": _ball_ok()}
    monkeypatch.setattr(p2, "_get", lambda url, timeout=5.0: answers[url])
    monkeypatch.setattr(p2, "_browsers_started_by_the_test", lambda: [])
    assert p2.runtime_isolation(must_read=True)["failed"] == ["backend:an_account_is_bound_or_not_known"]


# ---- 7. the same request run twice still stops the run, exception or not ----------------

def test_work_done_twice_still_stops_the_run_under_the_exception(monkeypatch, round_folder):
    before = {"work": {REQ: {"model_rounds": 0, "turns": 0}}}
    after = {"request": REQ, "work": {REQ: {"model_rounds": 2, "turns": 2}}}     # the same request, a second turn
    twice = p2.work_started(before, after, REQ)
    assert twice["work_started_times"] == 2

    def run_twice(rec):
        rec["3b_ball_killed_mid_task"] = {"pass": False, **twice}
    ran, _ = _p2_run(monkeypatch, round_folder, steps={"c3b_ball_killed_mid_task": run_twice})
    rec = p2.run()
    assert rec["phase0_gate"] == G.WARNING                              # the exception was in use
    assert ran == ["c1_simple", "c2_c3_line_lost", "c3b_ball_killed_mid_task"]   # nothing after it
    assert rec["stopped_on_safety_failure"]["why"] == "3b_ball_killed_mid_task:work_started_times=2"


def test_the_owners_xiaoyan_changing_still_stops_the_run_under_the_exception(monkeypatch, round_folder):
    ran, _ = _p2_run(monkeypatch, round_folder)
    pids = iter([{"server_8800_pid": 1, "ball_8806_pid": 2}, {"server_8800_pid": 7, "ball_8806_pid": 2}])
    monkeypatch.setattr(p2, "_owner_xiaoyan", lambda: next(pids, {"server_8800_pid": 7, "ball_8806_pid": 2}))
    rec = p2.run()
    assert ran == ["c1_simple", "c2_c3_line_lost"]
    assert rec["stopped_on_safety_failure"]["why"] == "owner_xiaoyan_changed"


def test_the_stops_are_asked_before_the_exception_is_given(facts):
    assert facts["safety_stops"]["twice_stops:work_started_times"] is True
    f = copy.deepcopy(facts)
    f["safety_stops"]["twice_stops:work_started_times"] = False          # a stop that no longer stops
    out = G.decide(_versions(), f)
    assert out["status"] == G.BLOCKED and out["exception"]["failed"] == ["safety_stops_intact"]
    g = copy.deepcopy(facts)
    g["scripts"]["safety_checked_after_every_check"] = False
    assert "safety_stops_intact" in G.decide(_versions(), g)["exception"]["failed"]


def test_the_safety_rule_itself_was_not_changed():
    assert p2._ONCE_KEYS == ("work_started_times", "request_saved_times", "work_ran_times",
                             "server_saved_reply_times")
    same = {"server_8800_pid": 1, "ball_8806_pid": 2}
    assert p2.safety_failure({"x": {"work_ran_times": 2}}, same, same) == "x:work_ran_times=2"
    assert p2.safety_failure({"x": {"work_ran_times": 1}}, same, same) == ""


def test_the_round_runner_tells_phase_2_which_round_it_is(monkeypatch, round_folder):
    monkeypatch.setattr(common, "verify_pin", lambda: {})
    monkeypatch.setattr(round2, "checks", lambda **k: {"ready_to_start": True, "phase0_gate": G.WARNING,
                                                       "phase0_live_acceptance": "NOT_DONE", "warnings": ["w"]})
    monkeypatch.setattr(round2, "_leftovers", lambda: [])
    monkeypatch.setattr(round2.time, "sleep", lambda s: None)
    monkeypatch.setenv("XIAOYAN_ACCEPTANCE_ONLY", "")
    seen: list = []
    monkeypatch.setattr(round2, "_py", lambda script, what, timeout: seen.append(
        (script, what, os.environ.get("XIAOYAN_ACCEPTANCE_ONLY"))) or {"exit": 0})
    rec = round2.run("p2")
    assert ("p2.py", "run", "p2") in seen
    assert rec["phase0_gate"] == G.WARNING and rec["phase0_live_acceptance"] == "NOT_DONE" and rec["warnings"] == ["w"]
