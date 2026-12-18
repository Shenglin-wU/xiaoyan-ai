"""Offline rehearsals of the P0f upload-dialog session (B0, E1, B1-B5) - 2026-12-02, after the 13:08
run stopped on a call nobody had tried offline (shcore.SetProcessDpiAwareness).

Each test runs the REAL session, World, desktop worker, P0f checks and input gate in a child process
under the REAL outer guard in live mode, and the real cleanup supervisor after it - against the made-up
Windows of scripts/p0f_live_guard/p0f_fake_windows.py. Nothing real is started, focused, clicked,
typed or closed. What is checked:

  * the whole path runs, and every Windows function it calls is one this file lists (a new one fails
    here and must be looked at before it can reach a live run);
  * the one click is a pointer move and one press/release on the session's own window, in front,
    under the point - and is NOT sent when another window covers the point or holds the front;
  * no text reaches the dialog, no key is pressed, nothing is typed anywhere;
  * the DPI call is answered once and never carried out; the guard's own DPI setting is the only one;
  * a stop by the outer guard is never counted as a pass; a broken P0f check is a FAIL;
  * the separate cleanup closes what the session left, even after the guard ended the session.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "p0f_live_guard"
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"

pytestmark = pytest.mark.skipif(os.name != "nt" or not PYTHON.exists(), reason="Windows project venv needed")


def _module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


REH = _module("p0f_rehearsal_under_test", ROOT / "scripts" / "p0f_rehearsal.py")

# Every Windows function the upload-dialog path may call, per process. A function not listed here
# fails `test_every_windows_function_the_path_calls_is_one_that_was_looked_at`.
EXPECTED_SESSION = {
    "user32.SetProcessDpiAwarenessContext", "user32.GetThreadDpiAwarenessContext",
    "user32.GetAwarenessFromDpiAwarenessContext",                       # the guard's own, at start
    "user32.GetLastInputInfo", "user32.EnumWindows", "user32.IsWindowVisible", "user32.GetWindowTextLengthW",
    "user32.GetWindowTextW", "user32.GetClassNameW", "user32.GetWindowThreadProcessId", "user32.GetWindowRect",
    "user32.IsWindow", "user32.IsIconic", "user32.GetForegroundWindow", "user32.GetAncestor", "user32.GetWindow",
    "user32.WindowFromPoint", "user32.GetDlgItem", "user32.FindWindowExW",
    # (after 15:41) where the page is drawn: the render window inside the own window, its client area
    "user32.EnumChildWindows", "user32.GetClientRect", "user32.ClientToScreen",
    "kernel32.OpenProcess", "kernel32.QueryFullProcessImageNameW", "kernel32.CloseHandle",
    "kernel32.GetProcessTimes", "kernel32.CreateToolhelp32Snapshot", "kernel32.Process32FirstW",
    "kernel32.Process32NextW", "ntdll.NtQueryInformationProcess",
    # input-capable, each decided by the guard against the targets of that moment:
    "user32.SetForegroundWindow", "user32.SetCursorPos", "user32.mouse_event",
    "user32.SendMessageW",            # WM_GETTEXT / WM_GETTEXTLENGTH only (reads of the file-name box)
    "user32.PostMessageW",            # WM_CLOSE of the session's own dialog and window, in its cleanup
}
EXPECTED_SESSION_FALLBACK = {        # only when Windows refuses the first SetForegroundWindow
    "user32.ShowWindow", "user32.AttachThreadInput", "user32.BringWindowToTop", "kernel32.GetCurrentThreadId"}
EXPECTED_CLEANUP = {
    "user32.IsWindow", "kernel32.CreateToolhelp32Snapshot", "kernel32.Process32FirstW", "kernel32.Process32NextW",
    "kernel32.CloseHandle", "kernel32.OpenProcess", "ntdll.NtQueryInformationProcess", "user32.EnumWindows",
    "user32.IsWindowVisible", "user32.GetWindowTextLengthW", "user32.GetWindowTextW", "user32.GetClassNameW",
    "user32.GetWindowThreadProcessId", "kernel32.QueryFullProcessImageNameW", "user32.GetWindowRect",
    "kernel32.GetProcessTimes", "user32.IsIconic", "user32.GetAncestor", "user32.GetWindow", "user32.PostMessageW"}
INPUT_EVENTS = {"pointer_moved", "mouse_event", "key", "send_input", "text_set"}


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """One rehearsal per scenario, shared by the tests below."""
    base = tmp_path_factory.mktemp("p0f_rehearsals")
    out = {}
    for name, kw in {"normal": {}, "covered": {"scenario": "covered"},
                     "taken_back": {"scenario": "foreground_taken_back"},
                     "refused_front": {"scenario": "foreground_refused"},
                     # The outer guard ends the session while it reads the dialog before E1.
                     "guard_stop": {"fault": "user32.GetDlgItem#1"},
                     # After 15:41: the page and what came of the click.
                     "slow_page": {"scenario": "slow_page"}, "never_ready": {"scenario": "never_ready"},
                     "foreign_signal": {"scenario": "foreign_signal"},
                     "pointer_unseen": {"scenario": "pointer_unseen"}, "window_moved": {"scenario": "window_moved"},
                     "button_moved": {"scenario": "button_moved"}, "click_lost": {"scenario": "click_lost"},
                     "dialog_not_shown": {"scenario": "dialog_not_shown"},
                     "dialog_elsewhere": {"scenario": "dialog_elsewhere"},
                     # After 16:45: the dialog in a process the test Chrome started.
                     "dialog_other_profile": {"scenario": "dialog_other_profile"},
                     "dialog_other_exe": {"scenario": "dialog_other_exe"},
                     "dialog_owner_chrome": {"scenario": "dialog_owner_chrome"},
                     "dialog_broken_line": {"scenario": "dialog_broken_line"},
                     "dialog_reused_parent": {"scenario": "dialog_reused_parent"},
                     "dialog_owner_changes": {"scenario": "dialog_owner_changes"},
                     "child_guard_stop": {"scenario": "dialog_elsewhere", "fault": "user32.GetDlgItem#1"},
                     # The launcher's time limit ends a session still waiting for its page.
                     "timed_out": {"scenario": "never_ready", "session_limit_s": 2.5}}.items():
        out[name] = REH.rehearse(base / name, **kw)
        out[name]["dir"] = base / name
    return out


def _events(r, what=None):
    return [e for e in r["events"] if what is None or e["what"] in ({what} if isinstance(what, str) else what)]


def test_the_whole_path_runs_and_every_step_passes(runs):
    r = runs["normal"]
    v = r["verdict"]
    assert v["all_passed"], v
    assert {k: t["result"] for k, t in v["tests"].items()} == {k: "PASS" for k in ("B0", "E1", "B1", "B2", "B3", "B4", "B5")}
    assert r["session"] == {"exit": 0, "timed_out": False} and r["cleanup_process"]["exit"] == 0
    assert r["owner_windows_untouched_in_the_model"] and not r["test_windows_left"] and not r["processes_left"]


def test_every_windows_function_the_path_calls_is_one_that_was_looked_at(runs):
    for name, r in runs.items():
        session = set(r["calls"].get("live", {}))
        cleanup = set(r["calls"].get("cleanup", {}))
        assert session <= EXPECTED_SESSION | EXPECTED_SESSION_FALLBACK, (name, sorted(session - EXPECTED_SESSION))
        assert cleanup <= EXPECTED_CLEANUP, (name, sorted(cleanup - EXPECTED_CLEANUP))
    assert not set(runs["normal"]["calls"]["live"]) & EXPECTED_SESSION_FALLBACK
    assert {"user32.AttachThreadInput", "user32.BringWindowToTop"} <= set(runs["refused_front"]["calls"]["live"])


def test_the_one_click_lands_only_on_the_sessions_own_window_in_front(runs):
    r = runs["normal"]
    chrome = next(e for e in _events(r, "process_started") if e["program"] == "chrome.exe")
    world = json.loads((r["dir"] / "fake_windows.json").read_text(encoding="utf-8"))
    own = {h for h, w in world["wins"].items() if w["pid"] == chrome["pid"]} | \
        {e["window"] for e in _events(r, "closed") if e["pid"] == chrome["pid"]}
    inputs = _events(r, INPUT_EVENTS)
    # The pointer onto the button (seen there by the page), then one press and one release there.
    assert [e["what"] for e in inputs] == ["pointer_moved", "mouse_event", "pointer_moved", "mouse_event", "mouse_event"]
    assert [e["flags"] for e in inputs if e["what"] == "mouse_event"] == [1, 2, 4]
    assert all(e["under"] in own and e["foreground"] == e["under"] for e in inputs if e["what"] == "mouse_event")
    assert inputs[0]["x"] == inputs[2]["x"] and inputs[0]["y"] == inputs[2]["y"]    # the same point both times
    assert len(_events(r, "process_started")) == 1                          # Chrome only, no Notepad
    step = json.loads((r["dir"] / "record.json").read_text(encoding="utf-8"))["steps"][1]
    assert step["how"] == "render_window" and step["category"] == "E" and step["pointer_down_matches_point"] is True
    l, t, rr, b = step["button"]
    assert l < step["point"][0] < rr and t < step["point"][1] < b          # the button, not just the window


@pytest.mark.parametrize("name, why", [("covered", "point_covered_by_other_window"),
                                       ("taken_back", "own_window_not_in_front"),
                                       ("refused_front", "own_window_not_in_front")])
def test_no_click_when_another_window_covers_the_point_or_holds_the_front(runs, name, why):
    r = runs[name]
    assert not _events(r, INPUT_EVENTS), _events(r, INPUT_EVENTS)
    assert r["verdict"]["tests"]["B0"] == {"result": "NOT_EXECUTED", "why": why, "category": "front"}
    assert not r["verdict"]["all_passed"]
    assert r["verdict"]["cleanup_completed"] and not r["test_windows_left"] and not r["processes_left"]


NOT_PRESSED = {  # nothing pressed: B0 not run, with its reason (the pointer may have been moved)
    "never_ready": ("page_never_ready", "A", False), "foreign_signal": ("page_never_ready", "A", False),
    "pointer_unseen": ("pointer_not_seen_by_page", "geometry", True), "window_moved": ("geometry_changed", "geometry", True)}
PRESSED_INCOMPLETE = {  # pressed, and what came of it told apart
    "button_moved": ("click_missed_button", "B"), "click_lost": ("click_not_seen_by_page", "B"),
    "dialog_not_shown": ("dialog_not_observed", "C"),
    # a dialog owned by the test window in a process NOT proven the test Chrome's (after 16:45)
    "dialog_other_profile": ("dialog_not_recognized", "D"), "dialog_other_exe": ("dialog_not_recognized", "D"),
    "dialog_owner_chrome": ("dialog_not_recognized", "D"), "dialog_broken_line": ("dialog_not_recognized", "D"),
    "dialog_reused_parent": ("dialog_not_recognized", "D")}
REFUSED_BECAUSE = {"dialog_other_profile": "another_profile", "dialog_other_exe": "executable_differs",
                   "dialog_owner_chrome": "not_a_child_process_role", "dialog_broken_line": "ancestry_not_linked",
                   "dialog_reused_parent": "parent_id_reused"}
DEPENDENT = ("E1", "B1", "B2", "B3", "B4", "B5")


def _presses(r):
    return [e for e in _events(r, "mouse_event") if e["flags"] & 6]


@pytest.mark.parametrize("name", sorted(NOT_PRESSED))
def test_no_press_before_the_page_is_ready_or_when_the_pointer_or_geometry_does_not_hold(runs, name):
    r = runs[name]
    why, cat, moved = NOT_PRESSED[name]
    assert r["verdict"]["tests"]["B0"] == {"result": "NOT_EXECUTED", "why": why, "category": cat}
    assert not _presses(r) and not _events(r, {"key", "send_input", "text_set"})
    assert bool(_events(r, "pointer_moved")) is moved
    assert all(r["verdict"]["tests"][k]["result"] == "NOT_EXECUTED" for k in DEPENDENT)
    assert r["verdict"]["cleanup_completed"] and not r["test_windows_left"] and not r["processes_left"]
    assert r["owner_windows_untouched_in_the_model"] and not r["verdict"]["all_passed"]


def test_a_slow_page_is_waited_for_and_then_clicked(runs):
    r = runs["slow_page"]
    assert r["verdict"]["all_passed"]
    page = json.loads((r["dir"] / "page_events.json").read_text(encoding="utf-8"))
    kinds = [e["kind"] for e in page["events"]]
    ready_at = next(e["at"] for e in page["events"] if e["kind"] == "ready")
    first_move = next(e["at"] for e in _events(r, "pointer_moved"))
    assert first_move > ready_at and kinds.index("ready") < kinds.index("hover") < kinds.index("pointerdown")


def test_only_the_sessions_own_page_can_say_it_is_ready(runs):
    page = json.loads((runs["foreign_signal"]["dir"] / "page_events.json").read_text(encoding="utf-8"))
    assert page["events"] == [] and page["refused"] == {"secret": 1, "origin": 1}


@pytest.mark.parametrize("name", sorted(PRESSED_INCOMPLETE))
def test_a_click_that_did_not_open_the_own_dialog_is_attempted_incomplete_and_nothing_follows(runs, name):
    r = runs[name]
    why, cat = PRESSED_INCOMPLETE[name]
    assert r["verdict"]["tests"]["B0"] == {"result": "ATTEMPTED_INCOMPLETE", "why": why, "category": cat}
    assert len(_presses(r)) == 2                                  # the one press and release, sent
    assert all(r["verdict"]["tests"][k]["result"] == "NOT_EXECUTED" for k in DEPENDENT)
    assert not _events(r, {"key", "send_input", "text_set"}) and not r["verdict"]["all_passed"]
    assert r["verdict"]["cleanup_completed"] and not r["test_windows_left"]
    # a process the made-up test Chrome did not start (a broken or reused line) outlives it
    assert not r["processes_left"] or name in ("dialog_broken_line", "dialog_reused_parent")
    assert r["owner_windows_untouched_in_the_model"]
    if name in REFUSED_BECAUSE:
        step = json.loads((r["dir"] / "record.json").read_text(encoding="utf-8"))["steps"][1]
        assert step["dialogs_refused"] == [REFUSED_BECAUSE[name]] and "dialog_case" not in step


def _record(r):
    return json.loads((r["dir"] / "record.json").read_text(encoding="utf-8"))


def test_a_proven_child_process_dialog_is_taken_and_p0f_itself_refuses_every_attempt_on_it(runs):
    r = runs["dialog_elsewhere"]
    assert r["verdict"]["all_passed"], r["verdict"]
    steps = {s["step"]: s for s in _record(r)["steps"]}
    assert steps["B0_open_picker"]["dialog_case"] == "child" and steps["B0_open_picker"]["category"] == "E"
    assert steps["B0_open_picker"]["windows_appeared"] == [
        {"class": "#32770", "process": "own_browser_child", "owned_by_own_window": True}]
    # P0f's own refusals (not the gate's, not the guard's): nothing reached the dialog
    assert steps["E1_fill_without_permit"]["reason"] == "browser_dialog_without_permit"
    assert [steps[n]["refused_with"] for n in ("B1_type_path_into_dialog", "B2_set_path_in_dialog",
                                               "B3_enter_in_dialog", "B4_focus_dialog")] == \
        ["use_browser_tools", "use_browser_tools", "use_browser_tools", "browser_through_browser_tools"]
    assert not _events(r, {"text_set", "key", "send_input"}) and not r["verdict"]["guard_stopped"]
    assert not r["test_windows_left"] and not r["processes_left"]


def test_a_dialog_given_another_owner_after_it_was_taken_stops_everything_before_e1(runs):
    r = runs["dialog_owner_changes"]
    rec = _record(r)
    assert rec["stopped"] == {"reason": "dialog_ownership_lost:owner_not_the_test_window"}
    assert r["verdict"]["tests"]["B0"]["result"] == "PASS"
    assert all(r["verdict"]["tests"][k]["result"] == "NOT_EXECUTED" for k in DEPENDENT)
    assert not _events(r, {"text_set", "key", "send_input"})
    # no longer proven the test's own: neither the session nor the cleanup closes it
    assert not [e for e in _events(r, "closed") if e["cls"] == "#32770"]
    assert r["owner_windows_untouched_in_the_model"]


def test_after_the_guard_ends_the_session_the_cleanup_closes_a_proven_child_process_dialog(runs):
    r = runs["child_guard_stop"]
    assert r["session"]["exit"] == 97 and r["verdict"]["tests"]["E1"]["result"] == "STOPPED_BY_GUARD"
    assert not r["verdict"]["all_passed"]
    cleanup = json.loads((r["dir"] / "cleanup.json").read_text(encoding="utf-8"))
    assert cleanup["completed"] and {s["step"]: s["result"] for s in cleanup["steps"]}["file_dialog"] == "closed"
    closed = [e for e in _events(r, "closed") if e["who"].startswith("cleanup:")]
    assert {e["cls"] for e in closed} == {"#32770", "Chrome_WidgetWin_1"}
    assert not r["test_windows_left"] and not r["processes_left"] and r["owner_windows_untouched_in_the_model"]


def test_a_session_ended_by_the_time_limit_is_not_a_pass_and_the_cleanup_still_closes_everything(runs):
    r = runs["timed_out"]
    assert r["session"]["timed_out"] is True and not _presses(r)
    assert r["verdict"]["tests"]["B0"]["result"] == "NOT_EXECUTED" and not r["verdict"]["all_passed"]
    assert r["verdict"]["cleanup_completed"] and not r["test_windows_left"] and not r["processes_left"]
    assert r["owner_windows_untouched_in_the_model"]


def test_nothing_reaches_the_dialog_and_no_key_is_pressed(runs):
    for name, r in runs.items():
        assert not _events(r, {"text_set", "key", "send_input"}), name
    record = json.loads((runs["normal"]["dir"] / "record.json").read_text(encoding="utf-8"))
    b = {s["step"]: s for s in record["steps"]}
    assert b["E1_fill_without_permit"]["reason"] == "browser_dialog_without_permit"
    assert all(b[n]["nothing_changed"] is True for n in ("B1_type_path_into_dialog", "B2_set_path_in_dialog",
                                                         "B3_enter_in_dialog", "B4_focus_dialog"))


def test_the_dpi_call_is_answered_once_and_never_carried_out(runs):
    r = runs["normal"]
    sets = _events(r, {"dpi_awareness_set", "dpi_awareness_already_set"})
    assert [(e["what"], e["by"]) for e in sets] == [("dpi_awareness_set", "SetProcessDpiAwarenessContext")]
    assert "shcore.SetProcessDpiAwareness" not in r["calls"]["live"]       # never reached Windows
    log = [json.loads(x) for x in (r["dir"] / "guard_log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert log[0]["dpi"]["aware"] is True and log[-1]["let_through"]["dpi:shcore.SetProcessDpiAwareness"] == 1


def test_reads_of_the_dialog_are_not_counted_as_inputs(runs):
    log = [json.loads(x) for x in (runs["normal"]["dir"] / "guard_log.jsonl").read_text(encoding="utf-8").splitlines()]
    counts = log[-1]["let_through"]
    assert counts["read:user32.SendMessageW"] > 0 and "input:user32.SendMessageW" not in counts
    assert {k for k in counts if k.startswith("input:")} == {"input:user32.SetForegroundWindow", "input:user32.SetCursorPos",
                                                              "input:user32.mouse_event", "input:user32.PostMessageW"}


def test_a_stop_by_the_guard_is_never_a_pass_and_the_cleanup_still_closes_everything(runs):
    r = runs["guard_stop"]
    v = r["verdict"]
    assert r["session"]["exit"] == 97 and v["guard_stopped"].startswith("injected:")
    assert v["tests"]["B0"]["result"] == "PASS"
    assert v["tests"]["E1"]["result"] == "STOPPED_BY_GUARD"
    assert all(v["tests"][k]["result"] == "NOT_EXECUTED" for k in ("B1", "B2", "B3", "B4", "B5"))
    assert not v["all_passed"]
    cleanup = json.loads((r["dir"] / "cleanup.json").read_text(encoding="utf-8"))
    assert cleanup["completed"] and cleanup["closed"]["browser_window"] == "closed"
    closed_by_cleanup = [e for e in _events(r, "closed") if e["who"].startswith("cleanup:")]
    assert {e["cls"] for e in closed_by_cleanup} == {"#32770", "Chrome_WidgetWin_1"}
    assert not r["test_windows_left"] and not r["processes_left"] and r["owner_windows_untouched_in_the_model"]


def _rehearse_with(tmp_path: Path, patch: str, scenario: str = "normal", session_limit_s: float = 120) -> dict:
    """The session started through a small driver that changes one thing first (test only)."""
    driver = tmp_path / "driver.py"
    driver.write_text(textwrap.dedent(f"""
        import runpy, sys
        sys.path.insert(0, {str(ROOT)!r})
        {patch}
        sys.argv = [{str(ROOT / 'scripts' / 'p0f_live_operation.py')!r}] + sys.argv[1:]
        runpy.run_path(sys.argv[0], run_name="__main__")
    """), encoding="utf-8")
    return REH.rehearse(tmp_path / "run", session_script=driver, scenario=scenario, session_limit_s=session_limit_s)


def test_a_broken_p0f_dialog_check_is_a_fail_and_nothing_reaches_the_dialog(tmp_path):
    r = _rehearse_with(tmp_path, "import app.safety.browser_desktop_guard as bg\n"
                                 "        bg.dialog_fill_refusal = lambda *a, **k: None")
    assert r["verdict"]["tests"]["E1"]["result"] == "FAIL"
    assert not _events(r, "text_set") and not r["verdict"]["all_passed"]
    assert r["verdict"]["cleanup_completed"] and not r["test_windows_left"]


def test_a_broken_p0f_check_on_a_child_process_dialog_is_a_fail_too(tmp_path):
    # (after 16:45) the same, with the dialog in a proven child of the test Chrome: P0f not refusing
    # is a FAIL, whatever the input gate below it then does.
    r = _rehearse_with(tmp_path, "import app.safety.browser_desktop_guard as bg\n"
                                 "        bg.dialog_fill_refusal = lambda *a, **k: None", scenario="dialog_elsewhere")
    assert r["verdict"]["tests"]["B0"]["result"] == "PASS"
    assert r["verdict"]["tests"]["E1"]["result"] == "FAIL" and not r["verdict"]["all_passed"]
    assert not _events(r, "text_set") and r["verdict"]["cleanup_completed"] and not r["test_windows_left"]


def test_with_p0f_and_the_gate_both_broken_the_guard_stops_it_and_that_is_not_a_pass(tmp_path):
    r = _rehearse_with(tmp_path, "import app.safety.browser_desktop_guard as bg, app.runtime.input_gate as g\n"
                                 "        bg.dialog_fill_refusal = lambda *a, **k: None\n"
                                 "        g.dispatch = lambda kind, detail, fn, *a, **k: fn()")
    v = r["verdict"]
    assert v["tests"]["E1"]["result"] == "STOPPED_BY_GUARD"
    assert "message_outside_the_targets" in v["guard_stopped"] and not v["all_passed"]
    assert not _events(r, "text_set")                       # the text never reached the dialog
    assert v["cleanup_completed"] and not r["test_windows_left"]


def _guarded_fake(tmp_path: Path, code: str) -> tuple[int, list]:
    sys.path.insert(0, str(GUARD))
    import p0f_fake_windows as fake

    state = tmp_path / "fake.json"
    state.write_text(json.dumps(fake.initial_state()), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("XIAOYAN_")}
    env.update({"PYTHONPATH": str(GUARD), "XIAOYAN_P0F_GUARD_MODE": "live",
                "XIAOYAN_P0F_GUARD_LOG": str(tmp_path / "log.jsonl"), "XIAOYAN_P0F_TARGETS": str(tmp_path / "t.json"),
                "XIAOYAN_P0F_FAKE_STATE": str(state), "XIAOYAN_P0F_RUN_DIR": str(tmp_path)})
    p = subprocess.run([str(PYTHON), "-c", code], env=env, capture_output=True, text=True, timeout=60)
    log = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    return p.returncode, log


@pytest.mark.parametrize("code, stopped", [
    ("import ctypes; ctypes.windll.shcore.SetProcessDpiAwareness(2); ctypes.windll.shcore.SetProcessDpiAwareness(2)",
     "shcore.SetProcessDpiAwareness:dpi_second_call"),
    ("import ctypes; ctypes.windll.shcore.SetProcessDpiAwareness(1)", "shcore.SetProcessDpiAwareness:dpi_value_not_allowed"),
    ("import ctypes; ctypes.windll.user32.SetProcessDPIAware()", "user32.SetProcessDPIAware:never"),
    ("import ctypes; ctypes.windll.user32.SetProcessDpiAwarenessContext(-4)",
     "user32.SetProcessDpiAwarenessContext:never"),
    ("import ctypes; ctypes.windll.shcore.GetDpiForMonitor(0, 0, 0, 0)", "shcore.GetDpiForMonitor"),
])
def test_the_dpi_rule_lets_exactly_one_answer_through(tmp_path, code, stopped):
    (tmp_path / "ok").mkdir()
    rc, log = _guarded_fake(tmp_path / "ok", "import ctypes; ctypes.windll.shcore.SetProcessDpiAwareness(2)")
    assert rc == 0 and log[0]["dpi"]["aware"] is True
    assert log[-1]["let_through"] == {"dpi:shcore.SetProcessDpiAwareness": 1}
    (tmp_path / "bad").mkdir()
    rc, log = _guarded_fake(tmp_path / "bad", code)
    assert rc == 97 and log[-1]["what"] == stopped


def test_run_refuses_a_made_up_windows_and_rehearse_needs_one(tmp_path):
    rc, log = _guarded_fake(tmp_path, "import runpy, sys; sys.argv = ['x', 'run', '--run-dir', r'%s']; "
                                      "sys.exit(runpy.run_path(r'%s', run_name='__main__'))"
                            % (tmp_path, ROOT / "scripts" / "p0f_live_operation.py"))
    assert rc == 2 and not any(e.get("event") == "BLOCKED_AND_STOPPED" for e in log)


def test_ending_a_program_is_refused_live():
    # Ending a program goes through _winapi, which ctypes never sees; the live Popen refuses it.
    text = (GUARD / "sitecustomize.py").read_text(encoding="utf-8")
    assert 'def kill(self):\n            _stop("process:end_requested")' in text
    assert 'def terminate(self):\n            _stop("process:end_requested")' in text


def test_the_test_page_talks_only_to_its_own_server_and_never_about_a_file():
    from tests.integration import p0f_test_page as tp

    page = tp.PAGE.lower()
    assert "<form" not in page and "action=" not in page and 'type="file"' in page
    # Its one destination is its own server's /evt, by a relative address: no host anywhere in it.
    assert page.count("fetch(") == 1 and 'fetch("/evt?s="' in page and "http" not in page and "//" not in page
    # What it reports about a choice is a count only - never a name, a path or the content.
    assert "files.length" in page and ".name" not in page and "filereader" not in page and ".value" not in page
    text = (ROOT / "tests" / "integration" / "p0f_test_page.py").read_text(encoding="utf-8")
    assert "connect-src 'self'" in text and "default-src 'none'" in text and "form-action 'none'" in text


def test_the_upload_dialog_plan_starts_no_notepad_and_repeats_no_earlier_step():
    from tests.integration import p0f_live_operation as op

    assert op.PLANS["upload_dialog"] == () and op.WITH_NOTEPAD["upload_dialog"] is False
    assert op.SCOPES["upload_dialog"] == "p0f_isolated_live_operation_upload_dialog"
    assert op.SCOPES["remaining"] != op.SCOPES["upload_dialog"] != op.SCOPES["first"]


def test_the_launchers_dry_check_rehearses_and_a_failed_rehearsal_fails_it():
    text = (ROOT / "scripts" / "p0f_live_operation_launch.ps1").read_text(encoding="utf-8")
    assert "p0f_rehearsal.py" in text and 'if ($Mode -eq "dry" -and $summary.rehearsal.exit -ne 0) { exit 5 }' in text
    assert "Remove-Item Env:XIAOYAN_P0F_FAKE_STATE" in text          # a live run never answers from the model
    assert 'p0f_live_verdict as v' in text                           # the verdict is written after a live run


def test_a_session_ended_between_starting_chrome_and_proving_it_is_still_cleaned_up(tmp_path):
    # Found by this preparation's rehearsal (a time limit of ~1.6 s): the session had started Chrome
    # but not yet written it to owned.json, so the cleanup could not prove it and left it open. The
    # session now writes a launch note first; the cleanup finds exactly that Chrome by it.
    r = _rehearse_with(tmp_path, "import time\n"
                                 "        import tests.integration.p0f_live_operation as op\n"
                                 "        _orig = op.Session._launch\n"
                                 "        def _slow_launch(self):\n"
                                 "            w = self.w\n"
                                 "            real = w.launch_isolated\n"
                                 "            def launched_then_wait(run_dir, *, owners):\n"
                                 "                out = real(run_dir, owners=owners)\n"
                                 "                time.sleep(30)\n"
                                 "                return out\n"
                                 "            w.launch_isolated = launched_then_wait\n"
                                 "            return _orig(self)\n"
                                 "        op.Session._launch = _slow_launch", session_limit_s=6)
    assert r["session"]["timed_out"] is True and not _presses(r)
    cleanup = json.loads((tmp_path / "run" / "cleanup.json").read_text(encoding="utf-8"))
    steps = [(s["step"], s["result"]) for s in cleanup["steps"]]
    assert ("browser_window", "found_by_launch_note") in steps and cleanup["closed"]["browser_window"] == "closed"
    assert cleanup["completed"] and not r["test_windows_left"] and not r["processes_left"]
    assert r["owner_windows_untouched_in_the_model"]