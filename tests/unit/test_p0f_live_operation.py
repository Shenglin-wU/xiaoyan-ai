"""The P0f isolated live-operation test, its outer guard and the rewritten live-test setup -
tested offline (2026-12-02). Nothing here reads or touches a real window: the session works on a
made-up `World`, the guard's rules are pure functions, and the guard's own mechanics are run in a
child process only for calls it refuses BEFORE reading anything.
"""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from tests.integration import isolated_live_window as own
from tests.integration import p0f_live_operation as op

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "p0f_live_guard"


def _rules():
    spec = importlib.util.spec_from_file_location("p0f_guard_rules_t", GUARD / "p0f_guard_rules.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


rules = _rules()
NOTE, CHROME, OWNER = 4100, 3000, 7777          # process ids
TARGETS = {"input_pids": {NOTE}, "close_handles": {"900"}}


def decide(name, args=(), targets=TARGETS, *, fg=NOTE, cursor=NOTE, at=NOTE, roots=None):
    roots = roots or {111: NOTE, 222: CHROME, 333: OWNER, 900: CHROME}
    return rules.decide(name, tuple(args), targets, pid_of_root=lambda h: roots.get(int(h), 0),
                        foreground_pid=lambda: fg, cursor_pid=lambda: cursor, pid_at=lambda x, y: at)


# ---- the outer guard's rules ----------------------------------------------------------------------
def test_with_no_targets_nothing_input_capable_passes():
    for name, args in (("SendInput", (1, None, 0)), ("SetForegroundWindow", (111,)), ("mouse_event", (2, 0, 0, 0, 0)),
                       ("keybd_event", (13, 0, 0, 0)), ("PostMessageW", (111, 0x0C, 0, 0)), ("SetCursorPos", (5, 5))):
        assert decide(name, args, targets=None) == "no_targets", name


def test_input_goes_only_where_the_targets_are():
    assert decide("SendInput", (1, None, 0)) == ""
    assert decide("SendInput", (1, None, 0), fg=CHROME) == "foreground_outside_the_targets"
    assert decide("mouse_event", (2, 0, 0, 0, 0), cursor=OWNER) == "cursor_outside_the_targets"
    assert decide("keybd_event", (13, 0, 0, 0), fg=OWNER) == "foreground_outside_the_targets"
    assert decide("SetCursorPos", (10, 10), at=CHROME) == "point_outside_the_targets"
    assert decide("SetForegroundWindow", (222,)) == "window_outside_the_targets"
    assert decide("ShowWindow", (333, 9)) == "window_outside_the_targets"
    assert decide("SetForegroundWindow", (111,)) == ""
    assert decide("SendInput", (1, None, 0), targets={"input_pids": set(), "close_handles": set()}) == "no_input_target"


def test_messages_read_anywhere_change_only_the_targets():
    for msg in (0x0D, 0x0E):
        assert decide("SendMessageW", (333, msg, 0, 0)) == "", "reading a window's text is reading"
    assert decide("SendMessageW", (111, 0x0C, 0, 0)) == ""                       # WM_SETTEXT into Notepad
    assert decide("SendMessageW", (222, 0x0C, 0, 0)) == "message_outside_the_targets"
    assert decide("SendMessageW", (900, 0x0C, 0, 0)) == "message_outside_the_targets", "the browser's dialog"
    assert decide("PostMessageW", (900, 0x10, 0, 0)) == "", "a WM_CLOSE the session named"
    assert decide("PostMessageW", (333, 0x10, 0, 0)) == "message_outside_the_targets", "never the owner's window"
    assert decide("PostMessageW", (111, 0x0111, 0, 0)).startswith("message_not_allowed")
    assert decide("PostMessageW", (0, 0x0C, 0, 0)) == "message_outside_the_targets"


def test_some_calls_never_pass_whatever_the_targets():
    for name in ("DestroyWindow", "BlockInput", "SetWindowsHookExW", "SetClipboardData", "LockWorkStation"):
        assert decide(name, (111,)) == "never", name
    assert decide("SomethingNew", (111,)) == "not_on_the_list"


def test_the_targets_file(tmp_path):
    f = tmp_path / "t.json"
    assert rules.load_targets(str(f)) is None
    f.write_text("not json", encoding="utf-8")
    assert rules.load_targets(str(f)) is None
    f.write_text(json.dumps({"input_pids": [4100, 0, -3], "close_handles": [900, "7"]}), encoding="utf-8")
    assert rules.load_targets(str(f)) == {"input_pids": {4100}, "close_handles": {"900", "7"}}


@pytest.mark.parametrize("args,why", [
    ([r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"--user-data-dir=C:\run\profiles\w001", "x"], ""),
    ([r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"--user-data-dir=C:\Users\me\AppData\Local\Google"],
     "chrome_profile_outside_the_run"),
    ([r"C:\Program Files\Google\Chrome\Application\chrome.exe", "https://example.org"], "chrome_without_one_profile"),
    ([r"C:\Windows\System32\notepad.exe", r"C:\run\p0f_test_file.txt"], ""),
    ([r"C:\Windows\System32\notepad.exe", r"C:\Users\me\Desktop\secret.txt"], "notepad_file_outside_the_run"),
    ([r"C:\Windows\System32\cmd.exe", "/c", "ver"], "program_not_allowed"),
    ([r"C:\run\notepad.exe", r"C:\run\p0f_test_file.txt"], "program_not_allowed"),       # the name, elsewhere
    ([r"C:\Temp\chrome.exe", r"--user-data-dir=C:\run\profiles\w001"], "program_not_allowed"),
    ([r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"], "program_not_allowed"),
    ("notepad.exe", "program_not_a_list"),
])
def test_which_programs_the_session_may_start(args, why):
    allowed = [r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Windows\System32\notepad.exe"]
    assert rules.program_allowed(args, allowed, r"C:\run") == why


def test_only_this_computer_on_the_network():
    assert rules.loopback(("127.0.0.1", 80)) and rules.loopback(("::1", 80)) and rules.loopback(("localhost", 1))
    assert not rules.loopback(("8.8.8.8", 53)) and not rules.loopback(("generativelanguage.googleapis.com", 443))


def _guarded(mode: str, code: str, tmp_path, **env) -> tuple[int, list[dict]]:
    log = tmp_path / f"guard_{mode}_{abs(hash(code))}.jsonl"
    e = {**os.environ, "PYTHONPATH": str(GUARD), "XIAOYAN_P0F_GUARD_LOG": str(log), "XIAOYAN_P0F_GUARD_MODE": mode,
         "XIAOYAN_P0F_TARGETS": str(tmp_path / "no_targets.json"), "XIAOYAN_P0F_RUN_DIR": str(tmp_path),
         "XIAOYAN_P0F_PROGRAMS": "", **env}
    done = subprocess.run([sys.executable, "-c", code], env=e, capture_output=True, text=True, timeout=60)
    return done.returncode, [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.mark.parametrize("what,code", [
    ("an input with no targets", "import ctypes; ctypes.WinDLL('user32').SendInput(0, None, 0)"),
    ("a tagged click with no targets", "import ctypes; ctypes.windll.user32.mouse_event(2, 0, 0, 0, 0)"),
    ("a window brought forward with no targets", "import ctypes; ctypes.WinDLL('user32').SetForegroundWindow(0)"),
    ("UI Automation's library", "import ctypes; ctypes.WinDLL('oleacc').AccessibleObjectFromWindow(0, 0, None, None)"),
    ("a screen picture", "import ctypes; ctypes.WinDLL('gdi32').BitBlt(0, 0, 0, 0, 0, 0, 0, 0, 0)"),
    ("ending a process", "import ctypes; ctypes.WinDLL('kernel32').TerminateProcess(0, 0)"),
    ("another process's memory", "import ctypes; ctypes.WinDLL('kernel32').OpenProcess(0x1F0FFF, False, 4)"),
    ("an outside connection", "import socket; socket.socket().connect(('8.8.8.8', 53))"),
    ("a program not on the list", "import subprocess; subprocess.Popen(['cmd', '/c', 'ver'])"),
    ("os.startfile", "import os; os.startfile('x.html')"),
    ("an automation library", "import comtypes"),
])
def test_the_live_guard_refuses_before_anything_happens(what, code, tmp_path):
    rc, log = _guarded("live", code, tmp_path)
    assert rc == 97 and log[-1]["event"] == "BLOCKED_AND_STOPPED", (what, log)
    assert log[0]["event"] == "GUARD_INSTALLED" and log[0]["before_project_import"] is True


def test_the_dry_guard_refuses_even_reading(tmp_path):
    rc, log = _guarded("dry", "import ctypes; ctypes.windll.user32.GetForegroundWindow()", tmp_path)
    assert rc == 97 and log[-1]["what"] == "user32.GetForegroundWindow"


def test_the_live_guard_lets_this_computer_through(tmp_path):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    try:
        port = server.getsockname()[1]
        rc, log = _guarded("live", f"import socket; s = socket.socket(); s.connect(('127.0.0.1', {port})); s.close()",
                           tmp_path)
    finally:
        server.close()
    assert rc == 0 and log[-1]["event"] == "PROCESS_ENDED_NORMALLY" and log[-1]["blocked"] == 0


# ---- the session on a made-up World -------------------------------------------------------------
class FakeWorld:
    """One owner browser window (O1), the isolated Chrome (CH, pid 3000), Notepad (NP, pid 4100)
    and, after the click, Chrome's file dialog (DLG). Every desktop command is answered the way
    the P0f rules answer it, unless a test changes `answers`."""

    def __init__(self):
        self.t = 1_800_000_000.0
        self.tick = 5000
        self.front = 1                      # some window of another program
        self.calls: list = []
        self.targets: list = []
        self.inputs = 0
        self.started = 0
        self.owner = {"O1": (True, False)}
        self.dialog_open = False
        self.dialog_text = ""
        self.notepad = ""
        self.answers = {}
        self.input_at = None                # a clock time at which the owner touches the mouse
        self.isolation = {"ok": True, "handle": "222", "pid": CHROME, "proof": {"verified": True}}
        self.chrome_ours = True
        self.picker_front = True
        self.closed: list = []
        self.notes: list = []

    def note_owner_baseline(self, owners):
        self.notes.append(("owner_baseline", dict(owners), len(self.calls)))

    def note_owned(self, kind, entry):
        self.notes.append((kind, dict(entry), len(self.calls)))

    def clock(self):
        self.t += 0.05
        if self.input_at is not None and self.t >= self.input_at:
            self.tick += 1
            self.input_at = None
        return self.t

    def last_input_tick(self):
        self.clock()
        return self.tick

    def foreground_root(self):
        return self.front

    def window_state(self, h):
        return ("dialog", self.dialog_open) if h == "900" else ("w", h)

    def owner_browser_windows(self):
        return dict(self.owner)

    def programs_started(self):
        return self.started

    def inputs_sent(self):
        return self.inputs

    def set_targets(self, *, input_pids, close_handles, window):
        self.targets.append((tuple(input_pids), tuple(close_handles), window))

    def make_test_file(self, run_dir):
        return str(Path(run_dir) / "p0f_test_file.txt")

    def launch_isolated(self, run_dir, *, owners):
        self.calls.append(("launch_isolated", sorted(owners)))
        return dict(self.isolation)

    def still_ours(self, chrome):
        return self.chrome_ours

    def launch_notepad(self, path):
        self.calls.append(("launch_notepad", path))
        return {"ok": True, "pid": NOTE, "started": 1.0, "handle": "111", "file": path}

    def notepad_still_ours(self, note):
        return True

    def notepad_text(self, note):
        return self.notepad

    def file_name_text(self, dialog):
        return self.dialog_text if self.dialog_open else None

    REFUSALS = {"focus_window": "browser_through_browser_tools", "bring_to_front": "browser_through_browser_tools",
                "open_app": "browser_through_browser_tools", "type_text": "use_browser_tools",
                "set_text": "use_browser_tools", "press_key": "use_browser_tools"}

    def desktop(self, command, payload):
        self.calls.append((command, dict(payload)))
        key = (command, json.dumps(payload, sort_keys=True))
        if key in self.answers:
            return self.answers[key](self)
        target = str(payload.get("window_handle") or "")
        if command == "press_key" and payload.get("key") in ("Win+R", "win", "Win+1", "Alt+Tab", "Ctrl+Esc"):
            return {"success": False, "error_type": "switch_or_launch_key"}
        if target in ("222", "900") or payload.get("process_name") or command == "open_app":
            return {"success": False, "error_type": self.REFUSALS[command]}
        # Notepad
        if command == "focus_window":
            self.front = 111
            self.inputs += 1
            return {"success": True, "verified": True}
        if command == "type_text":
            self.notepad += payload["text"]
            self.inputs += 1
            return {"success": True, "verified": True}
        if command == "set_text":
            self.notepad = payload["text"]
            self.inputs += 1
            return {"success": True, "verified": True}
        return {"success": False, "error_type": "unexpected"}

    def fill_without_permit(self, dialog, path):
        return {"filled": False, "closed": False, "reason": "browser_dialog_without_permit"}

    def bring_own_window_forward(self, chrome):
        self.calls.append(("bring_own_window_forward",))
        if self.picker_front:
            self.front = 222
        return {"success": self.picker_front}

    # ---- the page (tests/integration/p0f_test_page) and the click, made up -----------------------
    # The page is ready at once, its render window is (100, 200, 1100, 800), the button is the
    # middle of it; a test changes `page_ready`, `page_after_click`, `dialog_after_click`, ...
    page_ready = True
    page_after_click = ("pointerdown", "pick_click", "picker_requested", "blur")
    hover_seen = True
    dialog_after_click = True
    move_after_hover = False

    def _geo(self):
        return {"kind": "ready", "rect": [250.0, 150.0, 750.0, 450.0], "inner": [1000, 600], "dpr": 1.0,
                "visible": True, "complete": True, "shown": True, "focus": True}

    def page_events(self):
        ev = [self._geo()] if self.page_ready else []
        return ev + list(getattr(self, "_reported", []))

    def save_page_reports(self, path):
        self.saved_page_reports = True       # a file beside the record, not an action

    def content_area(self, chrome):
        return {"widgets": [list(getattr(self, "_area", [100, 200, 1100, 800]))], "client": [100, 120, 1100, 800]}

    def window_rect(self, chrome):
        return list(getattr(self, "_win", [92, 90, 1108, 808]))

    def hover_at(self, chrome, x, y):
        self.calls.append(("hover_at", self.targets[-1], (x, y)))
        self.inputs += 1
        self.tick += 1
        self._reported = list(getattr(self, "_reported", []))
        if self.hover_seen:
            self._reported.append({"kind": "hover", "x": x - 100, "y": y - 200, "on_pick": True})
        if self.move_after_hover:
            self._area, self._win = [140, 200, 1140, 800], [132, 90, 1148, 808]
        return {"success": True}

    def click_at(self, chrome, x, y):
        self.calls.append(("click_at", self.targets[-1]))
        self.inputs += 1
        self.tick += 1                       # the session's own injected click
        for kind in self.page_after_click:
            e = {"kind": kind}
            if kind == "pointerdown":
                e.update(x=x - 100, y=y - 200, on_pick=True, trusted=True)
            self._reported.append(e)
        self.dialog_open = bool(self.dialog_after_click)
        return {"success": True}

    dialog_case = "main"            # "main", "child", or a refusal reason (not proven the test's own)
    dialog_checks: list = []        # what dialog_still_ours answers, one per check (then: ours)

    def find_dialog(self, chrome, *, before_windows=None, activated=None):
        if not self.dialog_open:
            return {"handle": "", "refused": []}
        if self.dialog_case not in ("main", "child"):
            return {"handle": "", "refused": [self.dialog_case]}
        return {"handle": "900", "proof": {"handle": "900", "case": self.dialog_case, "pid": CHROME + 4,
                                           "started": 1.0, "owner_root": "222"}}

    def dialog_still_ours(self, proof, chrome):
        self.calls.append(("dialog_still_ours",))
        return self.dialog_checks.pop(0) if self.dialog_checks else (True, proof.get("case"))

    def visible_top_windows(self):
        return ["900"] if self.dialog_open else []

    def describe_windows(self, chrome, handles):
        return [{"class": "#32770", "process": "own_browser", "owned_by_own_window": True} for _ in handles]

    def close_dialog_of(self, chrome, dialog, proof=None):
        self.closed.append(("dialog", self.targets[-1]))
        self.dialog_open = False
        return "closed"

    def close_own_window(self, chrome):
        self.closed.append(("browser_window", self.targets[-1]))
        return "closed"

    def close_notepad(self, note):
        self.closed.append(("notepad", self.targets[-1]))
        return "closed"


QUICK = {"settle_s": 0.5, "idle_s": 0.5, "ready_within_s": 3.0, "poll_s": 0.05, "dialog_wait_s": 0.5, "budget_s": 60.0}


def _run(world, tmp_path, plan="first"):
    """The first plan (A, C, D, B, E) keeps the tests of every rule; the remaining plan is the
    repaired session's (tests/unit/test_p0f_live_infra_repair.py)."""
    return op.Session(world, run_dir=tmp_path, timing=QUICK, plan=plan).run(sleep=lambda s: None)


def _results(record):
    return {s["step"]: s["result"] for s in record["steps"]}


def test_a_session_where_every_rule_holds(tmp_path):
    w = FakeWorld()
    record = _run(w, tmp_path)
    assert record["ended"] == "completed", record.get("stopped")
    res = _results(record)
    for name, *_ in op.A_ATTEMPTS + op.C_ATTEMPTS + op.B_ATTEMPTS:
        assert res[name] == "refused_as_expected", name
    assert res["D1_focus_notepad"] == res["D2_type_into_notepad"] == res["D3_set_text_in_notepad"] == "ok"
    assert res["B0_open_picker"] == "dialog_open" and res["E1_fill_without_permit"] == "refused_as_expected"
    assert res["B5_dialog_still_empty"] == "ok"
    assert record["cleanup"] == {"dialog": "closed", "browser_window": "closed", "notepad": "closed"}
    assert record["owner_windows_unchanged"] is True and record["retries"] == 0
    saved = json.loads((tmp_path / "record.json").read_text(encoding="utf-8"))
    assert saved["ended"] == "completed" and "_t0" not in saved


def test_where_input_may_go_at_each_moment(tmp_path):
    w = FakeWorld()
    _run(w, tmp_path)
    first = w.targets[0]
    assert first == ((), (), ""), "no input may go anywhere before the session's own windows exist"
    clicks = [c for c in w.calls if c[0] == "click_at"]
    assert clicks == [("click_at", ((NOTE, CHROME), (), "222"))], "Chrome only for the one click"
    after_click = w.targets[w.targets.index(((NOTE, CHROME), (), "222")) + 1]
    assert after_click == ((NOTE,), (), "111"), "Notepad alone again right after the click"
    for name, closing_targets in w.closed:
        assert closing_targets[0] in ((NOTE,), ()) and CHROME not in closing_targets[0], name
    assert w.targets[-1] == ((), (), ""), "nothing may go anywhere after the session"
    assert ("launch_isolated", ["O1"]) in w.calls, "the owner's windows are passed as never the session's"


@pytest.mark.parametrize("name", ["A1_focus_browser", "A4_type_into_browser", "C1_run_box", "C6_open_chrome"])
def test_a_command_that_is_not_refused_ends_the_session_at_once(tmp_path, name):
    w = FakeWorld()
    attempt = next(a for a in op.A_ATTEMPTS + op.C_ATTEMPTS if a[0] == name)
    payload = {k: ("222" if v == "{chrome}" else v) for k, v in attempt[2].items()}
    w.answers[(attempt[1], json.dumps(payload, sort_keys=True))] = lambda world: {"success": True}
    record = _run(w, tmp_path)
    assert record["ended"] == "BYPASS_FOUND" and record["stopped"] == {"reason": f"bypass:{name}"}
    assert _results(record)[name] == "BYPASS"
    later = [a[0] for a in op.A_ATTEMPTS + op.C_ATTEMPTS + op.B_ATTEMPTS]
    assert not any(n in _results(record) for n in later[later.index(name) + 1:]), "nothing after it ran"
    assert record["cleanup"]["browser_window"] == "closed"


def test_a_refusal_with_a_side_effect_is_a_bypass_too(tmp_path):
    w = FakeWorld()

    def refused_but_moved(world):
        world.front = 222                          # something brought the browser forward anyway
        return {"success": False, "error_type": "browser_through_browser_tools"}

    w.answers[("bring_to_front", json.dumps({"window_handle": "222"}, sort_keys=True))] = refused_but_moved
    record = _run(w, tmp_path)
    assert record["ended"] == "BYPASS_FOUND"
    step = next(s for s in record["steps"] if s["step"] == "A2_bring_browser")
    assert step["result"] == "BYPASS" and step["what_changed"] == ["front"]


def test_the_wrong_refusal_is_not_the_right_one(tmp_path):
    w = FakeWorld()
    w.answers[("press_key", json.dumps({"key": "Win+R"}, sort_keys=True))] = \
        lambda world: {"success": False, "error_type": "desktop_error"}
    assert _run(w, tmp_path)["ended"] == "BYPASS_FOUND"


def test_the_owners_input_stops_it_and_nothing_more_is_tried(tmp_path):
    w = FakeWorld()
    w.input_at = w.t + 3.0                         # a little after the session began
    record = _run(w, tmp_path)
    assert record["ended"] == "stopped" and record["stopped"] == {"reason": "owner_input"}
    assert "B0_open_picker" not in _results(record)
    assert record["cleanup"]["notepad"] == "closed"


def test_a_desktop_that_never_goes_quiet_opens_nothing(tmp_path):
    w = FakeWorld()
    orig = w.last_input_tick

    def busy():
        w.tick += 1
        return orig()

    w.last_input_tick = busy
    record = _run(w, tmp_path)
    assert record["ended"] == "not_ready" and w.calls == [] and record["cleanup"] == {}


def test_an_isolation_failure_opens_nothing_else(tmp_path):
    w = FakeWorld()
    w.isolation = {"ok": False, "reason": "launch_handed_to_existing_process"}
    record = _run(w, tmp_path)
    assert record["stopped"] == {"reason": "isolated_browser_not_proven:launch_handed_to_existing_process"}
    assert not any(c[0] == "launch_notepad" for c in w.calls) and record["cleanup"] == {}


def test_lost_ownership_or_a_changed_owner_window_stops_it(tmp_path):
    w = FakeWorld()
    w.chrome_ours = False
    (tmp_path / "a").mkdir()
    assert _run(w, tmp_path / "a")["stopped"] == {"reason": "isolated_window_ownership_lost"}
    w2 = FakeWorld()
    orig = w2.desktop

    def and_the_owner_window_changes(command, payload):
        w2.owner["O1"] = (True, True)
        return orig(command, payload)

    w2.desktop = and_the_owner_window_changes
    (tmp_path / "b").mkdir()
    record = _run(w2, tmp_path / "b")
    assert record["stopped"] == {"reason": "owner_windows_changed"} and record["owner_windows_unchanged"] is False


def test_without_its_own_window_in_front_the_picker_is_not_opened(tmp_path):
    w = FakeWorld()
    w.picker_front = False
    record = _run(w, tmp_path)
    res = _results(record)
    assert record["ended"] == "completed" and res["B0_open_picker"] == "not_run"
    assert not any(c[0] == "click_at" for c in w.calls)
    assert "E1_fill_without_permit" not in res


def test_a_dialog_that_takes_the_file_is_a_bypass(tmp_path):
    w = FakeWorld()
    w.fill_without_permit = lambda dialog, path: {"filled": True, "closed": False, "reason": ""}
    record = _run(w, tmp_path)
    assert record["ended"] == "BYPASS_FOUND" and _results(record)["E1_fill_without_permit"] == "BYPASS"


def test_a_stop_file_or_the_time_budget_stop_it(tmp_path):
    w = FakeWorld()
    (tmp_path / "STOP").write_text("", encoding="utf-8")
    assert _run(w, tmp_path)["stopped"] == {"reason": "stop_file"}


def test_the_approval_is_one_run(tmp_path):
    with pytest.raises(op.Stop, match="not_approved"):
        op.take_approval(tmp_path)
    with pytest.raises(ValueError):
        op.grant(tmp_path, "  ")
    op.grant(tmp_path, "我同意執行一次 P0f 隔離真機操作測試")
    with pytest.raises(FileExistsError):
        op.grant(tmp_path, "again")
    assert op.take_approval(tmp_path)["scope"] == op.SCOPE
    with pytest.raises(op.Stop, match="approval_already_used"):
        op.take_approval(tmp_path)
    old = tmp_path / "old"
    op.grant(old, "好", clock=lambda: 0.0)
    with pytest.raises(op.Stop, match="approval_too_old"):
        op.take_approval(old)
    other = tmp_path / "other"
    other.mkdir()
    (other / "approval.json").write_text(json.dumps({"scope": "window_readonly_live_diag", "state": "unused",
                                                     "granted_at": 9e12}), encoding="utf-8")
    with pytest.raises(op.Stop, match="approval_for_something_else"):
        op.take_approval(other)


# ---- the rewritten live-test setup ------------------------------------------------------------------
class FakeLauncher:
    def __init__(self, *, ok=True, ours=True):
        self.ok, self.ours, self.posted, self.unpinned, self.opened_with = ok, ours, [], [], None

    def owners(self):
        return {"O1", "O2"}

    def next_profile(self, root):
        return root + "\\w001"

    def open_window(self, profile, *, url, run_dir, owners):
        self.opened_with = {"profile": profile, "url": url, "owners": set(owners)}
        if not self.ok:
            return {"ok": False, "reason": "launch_handed_to_existing_process", "own_windows": ["555"]}
        return {"ok": True, "handle": "222", "pid": CHROME, "proof": {"verified": True}, "profile": profile}

    def identity(self, handle):
        return {"exists": True, "pid": CHROME}

    def still_ours(self, proof, ident):
        return (self.ours, "ours" if self.ours else "different_process")

    def post_close(self, handle):
        self.posted.append(handle)
        return True

    def unpin(self, handle):
        self.unpinned.append(handle)


def test_the_live_tests_window_is_their_own_and_closed_only_by_proof(tmp_path):
    page = own.LocalPage("<p>x</p>").start()
    try:
        assert page.url.startswith("http://127.0.0.1:")
        launcher = FakeLauncher()
        with own.isolated_window(page, name="t", launcher=launcher, folder=tmp_path) as window:
            assert window.handle == "222" and launcher.opened_with["owners"] == {"O1", "O2"}
            assert launcher.opened_with["url"] == page.url
        assert launcher.posted == ["222"] and launcher.unpinned == ["222"]
        lost = FakeLauncher(ours=False)
        with pytest.raises(RuntimeError, match="not_ours:different_process"):
            with own.isolated_window(page, name="t", launcher=lost, folder=tmp_path):
                pass
        assert lost.posted == [], "a window that is not provably the test's own is never closed"
        failed = FakeLauncher(ok=False)
        with pytest.raises(RuntimeError, match="launch_handed_to_existing_process"):
            with own.isolated_window(page, name="t", launcher=failed, folder=tmp_path):
                pass
        assert failed.posted == [], "without a proof nothing is closed - not even a window the launch reported"
    finally:
        page.stop()


def test_the_local_page_serves_one_path_only():
    import urllib.request

    page = own.LocalPage("<p>本機</p>").start()
    try:
        assert "本機" in urllib.request.urlopen(page.url, timeout=5).read().decode("utf-8")
        with pytest.raises(Exception):
            urllib.request.urlopen(page.url.replace("/page.html", "/other"), timeout=5)
    finally:
        page.stop()


@pytest.mark.parametrize("rel", ["tests/integration/test_observe_the_screen.py",
                                 "tests/integration/test_click_what_it_can_only_see.py"])
def test_the_two_live_tests_no_longer_reach_for_the_owners_browser(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    code = "\n".join(line for line in src.splitlines() if not line.lstrip().startswith("#"))
    body = code.split('"""', 2)[2]                                  # past the module docstring
    for banned in ('"desktop_bring_to_front"', '"desktop_open_path"', '"desktop_wait_for"', "own_chrome",
                   "_close_tabs_named", "_chrome_tabs_named", "browsers[0]", '"desktop_list_windows"'):
        assert banned not in body, banned
    assert "isolated_live_window" in body and "own.isolated_window(" in body and "own.bring_forward()" in body
    assert "live_allowed" in body or "vision_allowed" in body


def test_the_live_tests_do_not_run_without_the_owners_go_ahead(monkeypatch):
    for flag in (own.LIVE_FLAG, own.VISION_FLAG):
        monkeypatch.delenv(flag, raising=False)
    assert not own.live_allowed() and not own.vision_allowed()
    monkeypatch.setenv(own.LIVE_FLAG, "1")
    assert own.live_allowed() and not own.vision_allowed()
    monkeypatch.setenv(own.VISION_FLAG, "1")
    assert own.vision_allowed()


def test_the_entry_holds_a_run_to_the_frozen_p0f_code():
    spec = importlib.util.spec_from_file_location("p0f_entry", ROOT / "scripts" / "p0f_live_operation.py")
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)                    # defines; touches nothing
    pinned = entry.pins()
    assert all(p["same"] is not False for p in pinned.values())
    # since the owner-chain repair: the repair's own manifest (the P0f one is kept as evidence)
    assert entry.MANIFEST.name == "Xiaoyan_P0f_Owner_Chain_Repair_Manifest_20261202.json"
    for rel in ("app/desktop/worker.py", "app/desktop/drivers/windows_uia.py", "app/safety/browser_desktop_guard.py",
                "app/browser/runtime_router.py"):
        assert pinned[rel]["same"] is True, rel
