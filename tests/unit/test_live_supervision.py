"""The live runners' outside supervisor, hang diagnosis and approval text (2026-12-07).

An account_bind run hung at its /me read for ten minutes: its own 120 s timer and Ctrl+C both ran
inside the hung process, and its approval had been written through PowerShell with the account
name turned into U+FFFD. Here:

* a REAL child python process hangs - once with the interpreter free (time.sleep), once holding
  it in a C call (so no Python thread of the child can run) - and the supervisor, another
  process, still ends it at its budget, gets its stacks, closes the windows it opened (stand-in)
  and cleans its data (stand-in);
* Ctrl+C that the child ignores, and closing the console, end it too;
* the diagnosis holds code locations and call names only;
* an approval is written in UTF-8, read back and compared; a damaged one never starts a run.

No browser, no window, no model: the child is a plain python script; the window close and the
data cleanup are stand-ins (their real parts are the runner's own, tested elsewhere).
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load():
    spec = importlib.util.spec_from_file_location("live_supervision_t", ROOT / "scripts" / "live_supervision.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sup = _load()

CHILD = textwrap.dedent('''
    import ctypes, importlib.util, sys, time
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("s", sys.argv[1])
    s = importlib.util.module_from_spec(spec); spec.loader.exec_module(s)
    run_dir, mode = Path(sys.argv[2]), sys.argv[3]
    p = s.Progress(run_dir, {"starting": 30, "browser": 1.0}, backup_after_s=0.3)
    p.start_stacks()
    p.window(4242, 777, ["t1"])
    p.doing("tool:social_accounts"); p.done("tool:social_accounts", True)
    p.phase("browser")
    p.doing("runtime:read_page")

    def read_the_profile_page_and_never_return():
        if mode == "holds":                        # a C call that keeps the interpreter
            ctypes.PyDLL("kernel32").Sleep(60000)
        else:
            time.sleep(60)

    if mode == "ignores_ctrl_c":
        import signal
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    read_the_profile_page_and_never_return()
''')


def _child(tmp_path, mode):
    script = tmp_path / "child.py"
    script.write_text(CHILD, encoding="utf-8")
    return lambda: subprocess.Popen([sys.executable, str(script), str(ROOT / "scripts" / "live_supervision.py"),
                                     str(tmp_path), mode])


def _stand_ins():
    seen = {"closed": [], "cleaned": []}

    def close(handle, entry, timeout_s=3.0):
        seen["closed"].append((handle, entry))
        return {"closed": True, "reason": ""}

    def clean():
        seen["cleaned"].append(time.time())
        return {"cleaned": True}

    return seen, close, clean


BUDGETS = {"starting": 30.0, "quiet": 5.0, "browser": 1.0, "answering": 0.0, "between": 5.0, "closing": 5.0}


@pytest.mark.parametrize("mode", ["sleeps", "holds"])
def test_a_hung_child_is_ended_from_outside_at_its_budget_with_its_stacks(tmp_path, mode):
    seen, close, clean = _stand_ins()
    t0 = time.monotonic()
    report = sup.supervise(tmp_path, BUDGETS, spawn=_child(tmp_path, mode), clean_data=clean, close_window=close,
                           kill_grace_s=2.0, poll_s=0.1)
    took = time.monotonic() - t0
    assert report["ended"] == "killed:time_limit:browser" and took < 15
    assert report["end_child"]["child"] == "ended"
    assert report["ran_out"] == [{"phase": "browser", "budget_s": 1.0}]
    assert report["progress"]["doing"]["what"] == "runtime:read_page"          # where it stopped
    assert report["progress"]["last_done"]["what"] == "tool:social_accounts"
    frames = [f for d in report["stacks"] for th in d["threads"] for f in th["frames"]]
    assert any("read_the_profile_page_and_never_return" in f for f in frames), report["stacks"]
    assert seen["closed"] == [("4242", {"pid": 777, "tabs": ["t1"]})] and len(seen["cleaned"]) == 1
    assert report["cleanup"] == {"cleaned": True}
    saved = json.loads((tmp_path / sup.SUPERVISOR_FILE).read_text(encoding="utf-8"))
    assert saved["ended"] == report["ended"] and not (tmp_path / sup.STACKS_RAW).exists()
    text = json.dumps(saved, ensure_ascii=False)
    assert str(Path.home()) not in text and str(Path.home()).replace("\\", "/") not in text


def test_ctrl_c_the_child_ignores_ends_it_after_the_grace(tmp_path):
    seen, close, clean = _stand_ins()
    hooks = {}
    budgets = dict(BUDGETS, browser=60.0)
    import threading

    threading.Timer(1.5, lambda: hooks["on"]("ctrl_c", False)).start()
    report = sup.supervise(tmp_path, budgets, spawn=_child(tmp_path, "ignores_ctrl_c"), clean_data=clean,
                           close_window=close, stop_grace_s=1.0, poll_s=0.1,
                           install_console=lambda on: hooks.setdefault("on", on))
    assert report["ended"] == "killed:console:ctrl_c" and report["end_child"]["child"] == "ended"
    assert seen["cleaned"] and seen["closed"]


def test_closing_the_console_ends_the_child_and_cleans_up_at_once(tmp_path):
    seen, close, clean = _stand_ins()
    hooks = {}
    import threading

    def close_console():
        t0 = time.monotonic()
        hooks["on"]("console_closed", True)
        hooks["took"] = time.monotonic() - t0

    threading.Timer(1.5, close_console).start()
    report = sup.supervise(tmp_path, dict(BUDGETS, browser=60.0), spawn=_child(tmp_path, "sleeps"),
                           clean_data=clean, close_window=close, poll_s=0.1,
                           install_console=lambda on: hooks.setdefault("on", on))
    assert report["ended"] == "killed:console:console_closed" and hooks["took"] < 4.0   # inside Windows' ~5 s
    assert seen["cleaned"] and seen["closed"]


def test_a_child_that_ends_by_itself_is_left_its_own_result(tmp_path):
    seen, close, clean = _stand_ins()
    script = tmp_path / "ok.py"
    script.write_text("import sys; sys.exit(0)", encoding="utf-8")
    report = sup.supervise(tmp_path, BUDGETS, spawn=lambda: subprocess.Popen([sys.executable, str(script)]),
                           clean_data=clean, close_window=close, keep_binding=lambda: True, poll_s=0.1)
    assert report["ended"] == "exited:0" and report["cleanup"] == {"skipped": "kept_identity_passed"}
    assert "end_child" not in report and seen["cleaned"] == []


# ---- budgets ---------------------------------------------------------------------------------
def test_time_is_added_up_per_kind_of_part_on_the_supervisors_clock():
    now = [0.0]
    b = sup.Budget({"starting": 10, "browser": 120, "answering": 120, "between": 45, "closing": 60, "quiet": 70},
                   clock=lambda: now[0])
    now[0] = 5; b.see("browser")
    now[0] = 65; b.see("answering")                   # 60 s of browser
    now[0] = 165; b.see("browser")                    # 100 s answering, not counted as browser
    now[0] = 224; assert b.over() == ("", 0.0)
    now[0] = 226; kind, past = b.over()
    assert kind == "browser" and past == pytest.approx(1.0)     # 60 + 61 = 121 > 120
    b.see("made_up_phase")
    assert b.phase == "between"


def test_the_account_bind_budget_keeps_the_browser_part_to_120_seconds():
    harness = _runner()
    bud = harness.budgets(harness.SCENARIOS["account_bind"])
    assert bud["browser"] == 120.0 and bud["answering"] == float(harness.ANSWER_WINDOW_S)
    assert harness.budgets(harness.SCENARIOS["pages"])["answering"] == 0.0


# ---- closing the run's own window, ending only the child's own processes ----------------------
def test_a_window_is_closed_only_while_it_is_still_the_runs_own():
    entry = {"pid": 10, "tabs": ["a", "b"]}
    closed = []
    close = lambda h: (closed.append(h), {"closed": True})[1]          # noqa: E731
    ok = sup.close_owned_window(5, entry, pid_of=lambda h: 10, tabs_of=lambda h: ["a"], close=close)
    assert ok["closed"] and closed == [5]
    assert sup.close_owned_window(5, entry, pid_of=lambda h: 0, tabs_of=None, close=None)["reason"] == "already_gone"
    assert sup.close_owned_window(5, entry, pid_of=lambda h: 11, tabs_of=None, close=None)["reason"] == \
        "not_the_same_window"
    assert sup.close_owned_window(5, entry, pid_of=lambda h: 10, tabs_of=lambda h: ["a", "owner"],
                                  close=None)["reason"] == "holds_a_tab_not_ours"
    fresh = {"pid": 10, "tabs": []}
    assert sup.close_owned_window(5, fresh, pid_of=lambda h: 10, tabs_of=lambda h: ["x", "y"],
                                  close=None)["reason"] == "new_window_holds_more_than_its_first_tab"
    hung = sup.close_owned_window(5, entry, pid_of=lambda h: 10, tabs_of=lambda h: time.sleep(5), close=None,
                                  timeout_s=0.3)
    assert hung["reason"] == "tabs_unreadable_in_time_left_open"         # a hung read never closes blindly


def test_only_the_childs_python_and_shell_processes_are_ended_never_a_browser():
    class Proc:
        pid = 100

        def kill(self):
            self.killed = True

        def wait(self, t):
            return 0

    table = {100: (1, "python.exe"), 101: (100, "chrome.exe"), 102: (100, "powershell.exe"),
             103: (102, "conhost.exe"), 104: (100, "python.exe")}
    ended = []
    out = sup.end_child(Proc(), started_at=50.0, snapshot=lambda: table,
                        creation_time=lambda pid: 10.0 if pid == 104 else 60.0,
                        terminate=lambda pid, ms: ended.append(pid) or True)
    assert sorted(ended) == [102, 103]                    # 104 is older than the child: not its own
    assert "chrome.exe" in out["left_running"] and out["child"] == "ended"


def test_the_diagnosis_keeps_code_locations_only():
    home = str(Path.home())
    raw = (f"\n=== requested 1.0 ===\nThread 0x0001 (most recent call first):\n"
           f'  File "{ROOT}\\app\\browser\\windows_uia_bridge.py", line 812 in _descendants\n'
           f'  File "{home}\\AppData\\Local\\Programs\\Python\\Python311\\Lib\\threading.py", line 320 in wait\n'
           f'  File "{ROOT}\\.venv\\Lib\\site-packages\\comtypes\\_memberspec.py", line 5 in call\n'
           f'  File "D:\\somewhere\\secret_name\\x.py", line 1 in f\n')
    out = sup.redact_stacks(raw)
    frames = out[0]["threads"][0]["frames"]
    assert frames == ["app/browser/windows_uia_bridge.py:812 _descendants", "threading.py:320 wait",
                      "comtypes/_memberspec.py:5 call", "x.py:1 f"]
    assert home not in json.dumps(out)


def test_progress_notes_name_the_calls_and_the_windows_opened(tmp_path, monkeypatch):
    harness = _runner()
    prog = sup.Progress(tmp_path, {"browser": 1})
    monkeypatch.setattr(harness.sup, "window_pid", lambda h: 4321)

    class R:
        success = True

    reg = type("Reg", (), {"dispatch": staticmethod(lambda name, *a, **k: R())})
    rr = type("RR", (), {"execute": staticmethod(lambda action, *a, **k: {"success": True})})
    jw = type("JW", (), {"open_window": staticmethod(lambda *a, **k: {"ok": True, "handle": 99})})
    ww = type("WW", (), {"_WINDOWS": {"t": {"handle": 99, "tabs": ["tab1"]}},
                         "close_for_task": staticmethod(lambda *a, **k: {"closed": True})})
    harness.track_progress(rr, reg, jw, ww, progress=prog)
    jw.open_window()
    reg.dispatch("social_accounts", {"name": "王小明"})
    rr.execute("read_page", {"url": "https://www.facebook.com/me"})
    state = json.loads((tmp_path / sup.PROGRESS_FILE).read_text(encoding="utf-8"))
    assert state["last_done"]["what"] == "runtime:read_page" and state["calls_done"] == 3
    assert state["windows"] == {"99": {"pid": 4321, "tabs": ["tab1"]}}
    assert "王小明" not in json.dumps(state, ensure_ascii=False) and "facebook" not in json.dumps(state)


def test_a_window_that_appeared_beside_another_is_never_noted_as_the_runs(tmp_path, monkeypatch):
    """Two new windows at once: one may be the owner's - neither is the run's to close."""
    harness = _runner()
    prog = sup.Progress(tmp_path, {})
    monkeypatch.setattr(harness.sup, "window_pid", lambda h: 1)
    reg = type("Reg", (), {"dispatch": staticmethod(lambda *a, **k: None)})
    rr = type("RR", (), {"execute": staticmethod(lambda *a, **k: {})})
    jw = type("JW", (), {"open_window": staticmethod(lambda *a, **k: {"ok": True, "handle": 7, "new_count": 2})})
    ww = type("WW", (), {"_WINDOWS": {}, "close_for_task": staticmethod(lambda *a, **k: {})})
    harness.track_progress(rr, reg, jw, ww, progress=prog)
    jw.open_window()
    assert json.loads((tmp_path / sup.PROGRESS_FILE).read_text(encoding="utf-8"))["windows"] == {}


# ---- approval text -----------------------------------------------------------------------------
NAME = "王小明"


def _approval(**extra):
    return {"scope": "xiaoyan_fb_account_bind_live", "state": "unused", "approved_at": "2026-12-07T12:00:00",
            "facebook_account_name": NAME, **extra}


def test_an_approval_is_written_in_utf8_read_back_and_checked(tmp_path):
    f = tmp_path / "approval_bind.json"
    body = sup.write_approval(f, _approval())
    assert f.read_bytes().decode("utf-8", errors="strict").count(NAME) == 1
    assert sup.approval_text_problem(f.read_bytes(), need_digest=True) == ""
    assert body["text_fields"] == ["approved_at", "facebook_account_name", "scope"]
    with pytest.raises(ValueError, match="approval_exists"):
        sup.write_approval(f, _approval())
    data = json.loads(f.read_text(encoding="utf-8"))
    data.update(state="used", used_at=1.0)               # what the runner writes later
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert sup.approval_text_problem(f.read_bytes(), need_digest=True) == ""
    data["facebook_account_name"] = "王小華"              # someone changes the name
    f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert sup.approval_text_problem(f.read_bytes(), need_digest=True) == "digest_mismatch"


@pytest.mark.parametrize("name, why", [
    ("\ufffd\ufffd\ufffd", "replacement_character:facebook_account_name"),   # what PowerShell made of it
    ("?唾閮", "question_mark:facebook_account_name"),
    ("çŽ‹å°", "looks_misdecoded:facebook_account_name"),                   # UTF-8 read as cp1252
    ("王\x07明", "control_character:facebook_account_name"),
    ("王\ue000明", "private_use_character:facebook_account_name"),
    (" ", "empty:facebook_account_name"),
])
def test_a_damaged_name_is_refused(name, why, tmp_path):
    raw = json.dumps(_approval(facebook_account_name=name), ensure_ascii=False).encode("utf-8")
    assert sup.approval_text_problem(raw) == why
    with pytest.raises(ValueError):
        sup.write_approval(tmp_path / "a.json", _approval(facebook_account_name=name))
    assert list(tmp_path.iterdir()) == []                                  # nothing left behind


def test_bytes_that_are_not_utf8_or_without_a_digest_are_refused():
    assert sup.approval_text_problem(json.dumps(_approval(), ensure_ascii=False).encode("cp950")) == "not_utf8"
    assert sup.approval_text_problem(json.dumps(_approval(), ensure_ascii=False).encode("utf-8")) == "no_digest"
    plain = json.dumps({"scope": "x", "state": "unused", "approved_at": "2026-12-07T12:00:00"}).encode()
    assert sup.approval_text_problem(plain) == "" and sup.approval_text_problem(plain, need_digest=True) == "no_digest"


def test_a_field_added_after_writing_is_refused(tmp_path):
    f = tmp_path / "a.json"
    body = sup.write_approval(f, _approval())
    f.write_text(json.dumps(dict(body, kept_identity="C:\\x"), ensure_ascii=False), encoding="utf-8")
    assert sup.approval_text_problem(f.read_bytes()) == "field_not_in_digest"


# ---- the runner -------------------------------------------------------------------------------
def _runner():
    spec = importlib.util.spec_from_file_location("fb_runner_sup_t", ROOT / "scripts" / "facebook_pages_list_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_damaged_approval_never_starts_or_claims_a_run(tmp_path, monkeypatch):
    harness = _runner()
    monkeypatch.setattr(harness.base, "_use_run_data", lambda d: pytest.fail("nothing may start"))
    f = tmp_path / "approval_bind.json"
    f.write_text(json.dumps(_approval(facebook_account_name="\ufffd\ufffd\ufffd"), ensure_ascii=False),
                 encoding="utf-8")
    assert harness.run(tmp_path, "account_bind") == 2
    assert harness.supervise(tmp_path, "account_bind") == 2
    assert not (tmp_path / "approval_bind.json.claim").exists()
    assert json.loads(f.read_text(encoding="utf-8"))["state"] == "unused"


def test_the_approve_command_writes_from_a_utf8_file_and_shows_the_code_points(tmp_path, capsys):
    harness = _runner()
    given = tmp_path / "input.json"
    given.write_text(json.dumps({"facebook_account_name": NAME}, ensure_ascii=False), encoding="utf-8")
    assert harness.approve(tmp_path, "account_bind", given) == 0
    out = capsys.readouterr().out
    assert "U+738B U+5C0F U+660E" in out
    data = json.loads((tmp_path / "approval_bind.json").read_text(encoding="utf-8"))
    assert data["scope"] == "xiaoyan_fb_account_bind_live" and data["state"] == "unused"
    assert data["facebook_account_name"] == NAME and data["approved_by"] == "owner"
    assert harness.approve(tmp_path, "account_bind", given) == 2           # never overwritten
    given.write_bytes(json.dumps({"facebook_account_name": NAME}, ensure_ascii=False).encode("cp950"))
    assert harness.approve(tmp_path / "other", "account_bind", given) == 2  # not UTF-8
    given.write_text(json.dumps({"facebook_account_name": NAME, "state": "used"}), encoding="utf-8")
    assert harness.approve(tmp_path / "other", "account_bind", given) == 2  # only the owner's values


def test_a_live_run_starts_only_as_the_supervisors_child(tmp_path, monkeypatch):
    harness = _runner()
    monkeypatch.setattr(harness, "run", lambda *a: pytest.fail("not without a supervisor"))
    monkeypatch.setattr(sys, "argv", ["x", "run", "--run-dir", str(tmp_path), "--scenario", "account_bind"])
    assert harness.main() == 2
    monkeypatch.setattr(sys, "argv", ["x", "run", "--run-dir", str(tmp_path), "--scenario", "account_bind",
                                      "--supervised"])
    assert harness.main() == 2                                              # no launch token
    monkeypatch.setenv(sup.LAUNCH_TOKEN_ENV, "0" * 64)
    assert harness.main() == 2                                              # a token nobody issued
    assert sup.LAUNCH_TOKEN_ENV not in __import__("os").environ             # taken out whatever the answer


def test_the_runner_starts_its_child_through_the_launch_not_the_venv_redirector():
    import inspect

    src = inspect.getsource(_runner().supervise)
    assert "sup.spawn_child(" in src and "sys.executable" not in src


# ---- the launch check, piece by piece (in this process) -------------------------------------
def _issued(tmp_path):
    import os

    token = sup.issue_launch(tmp_path)
    rec = json.loads((tmp_path / sup.LAUNCH_FILE).read_text(encoding="utf-8"))
    me = os.getpid()
    ok = dict(ppid=lambda: me, creation_time=lambda pid: rec["supervisor_created"])
    return token, rec, ok


def test_a_launch_is_accepted_once_and_only_with_every_piece_right(tmp_path):
    token, rec, ok = _issued(tmp_path)
    assert rec["supervisor_created"] > 0 and token not in (tmp_path / sup.LAUNCH_FILE).read_text(encoding="utf-8")
    env = {sup.LAUNCH_TOKEN_ENV: token, "__PYVENV_LAUNCHER__": "x"}
    assert sup.check_launch(tmp_path, environ=env, **ok) == ""
    assert env == {}                                                        # token and venv hint taken out
    assert sup.check_launch(tmp_path, environ={sup.LAUNCH_TOKEN_ENV: token}, **ok) == "launch_token_already_used"


def test_a_wrong_expired_or_copied_launch_is_refused(tmp_path):
    token, rec, ok = _issued(tmp_path)

    def check(**kw):
        return sup.check_launch(tmp_path, environ={sup.LAUNCH_TOKEN_ENV: kw.pop("token", token)}, **{**ok, **kw})

    assert sup.check_launch(tmp_path, environ={}, **ok) == "no_launch_token"
    assert check(token="f" * 64) == "wrong_launch_token"
    assert check(now=lambda: rec["issued_at"] + sup.LAUNCH_VALID_S + 1) == "launch_token_expired"
    assert check(ppid=lambda: rec["supervisor_pid"] + 1) == "parent_is_not_the_supervisor"   # copied token
    assert check(creation_time=lambda pid: rec["supervisor_created"] + 9) == "supervisor_process_changed"
    assert check(prefix=str(tmp_path)) == "not_the_supervisors_python"
    assert check() == ""                                                     # none of the above used it up
    old = token
    sup.issue_launch(tmp_path)                                               # a newer launch
    assert sup.check_launch(tmp_path, environ={sup.LAUNCH_TOKEN_ENV: old}, **ok) == "wrong_launch_token"


# ---- the real venv redirector of this machine (no browser, no network, no model) -------------
VENV_PY = ROOT / ".venv" / "Scripts" / "python.exe"
GATE_CHILD = textwrap.dedent('''
    import ctypes, importlib.util, json, os, sys, time
    from pathlib import Path
    root, run_dir, mode = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location("h", root / "scripts" / "facebook_pages_list_live.py")
    h = importlib.util.module_from_spec(spec); spec.loader.exec_module(h)
    had = h.sup.LAUNCH_TOKEN_ENV in os.environ
    why = h.started_by_supervisor(run_dir, True)
    (run_dir / ("gate_" + mode + ".json")).write_text(json.dumps({
        "why": why, "had_token": had, "token_left": h.sup.LAUNCH_TOKEN_ENV in os.environ,
        "pid": os.getpid(), "ppid": os.getppid(), "prefix": sys.prefix}), encoding="utf-8")
    if why:
        sys.exit(2)
    p = h.sup.Progress(run_dir, {"starting": 30, "browser": 1.0}, backup_after_s=0.3)
    p.start_stacks()
    p.window(4242, 777, ["t1"])
    p.phase("browser")
    p.doing("runtime:read_page")

    def read_the_page_and_never_return():
        if mode == "holds":
            ctypes.PyDLL("kernel32").Sleep(60000)
        else:
            time.sleep(60)

    if mode == "ignores_ctrl_c":
        import signal
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    if mode == "raises":
        raise RuntimeError("an error the run did not expect")
    if mode == "exits":
        sys.exit(0)
    read_the_page_and_never_return()
''')
SUPERVISOR = textwrap.dedent('''
    import importlib.util, json, os, sys, threading, time
    from pathlib import Path
    root, run_dir, mode, child = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
    sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location("s", root / "scripts" / "live_supervision.py")
    s = importlib.util.module_from_spec(spec); spec.loader.exec_module(s)
    seen = {"closed": [], "cleaned": 0}

    def close(handle, entry, timeout_s=3.0):
        seen["closed"].append(handle)
        return {"closed": True, "reason": ""}

    def clean():
        seen["cleaned"] += 1
        return {"cleaned": True}

    hooks = {}
    if mode == "ignores_ctrl_c":
        threading.Timer(4.0, lambda: hooks["on"]("ctrl_c", False)).start()
    budgets = {"starting": 90.0, "quiet": 5.0, "browser": 60.0 if mode == "ignores_ctrl_c" else 1.0,
               "answering": 0.0, "between": 5.0, "closing": 5.0}
    report = s.supervise(run_dir, budgets, spawn=lambda: s.spawn_child(run_dir, [child, root, run_dir, mode],
                                                                       cwd=str(root)),
                         clean_data=clean, close_window=close, kill_grace_s=2.0, stop_grace_s=1.0, poll_s=0.1,
                         install_console=lambda on: hooks.setdefault("on", on))
    report["me"] = os.getpid()
    report["seen"] = seen
    (run_dir / "sup_out.json").write_text(json.dumps(report), encoding="utf-8")
''')


def _through_the_redirector(tmp_path, mode):
    """The supervisor started the way the PowerShell launcher starts it: through the venv's own
    python.exe (the redirector); its child started by the code under test."""
    if not VENV_PY.is_file():
        pytest.skip("no .venv on this machine")
    child, supervisor = tmp_path / "gate_child.py", tmp_path / "supervisor.py"
    child.write_text(GATE_CHILD, encoding="utf-8")
    supervisor.write_text(SUPERVISOR, encoding="utf-8")
    env = {k: v for k, v in __import__("os").environ.items() if k != sup.LAUNCH_TOKEN_ENV}
    done = subprocess.run([str(VENV_PY), str(supervisor), str(ROOT), str(tmp_path), mode, str(child)],
                          cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=90)
    out = tmp_path / "sup_out.json"
    assert out.is_file(), done.stderr[-2000:]
    report = json.loads(out.read_text(encoding="utf-8"))
    gate = json.loads((tmp_path / f"gate_{mode}.json").read_text(encoding="utf-8"))
    return report, gate


def _alive(pid):
    from app.bootstrap import procs

    return pid in procs.snapshot()


def test_through_the_real_redirector_the_child_passes_and_its_parent_is_the_supervisor(tmp_path):
    report, gate = _through_the_redirector(tmp_path, "exits")
    assert gate["why"] == "" and gate["had_token"] and not gate["token_left"]
    assert gate["ppid"] == report["me"] and report["child_pid"] == gate["pid"]     # the process it holds
    assert Path(gate["prefix"]) == ROOT / ".venv"
    assert report["ended"] == "exited:0" and report["seen"]["cleaned"] == 1


@pytest.mark.parametrize("mode", ["sleeps", "holds"])
def test_through_the_real_redirector_a_hung_run_is_ended_with_its_stacks_and_cleaned(tmp_path, mode):
    report, gate = _through_the_redirector(tmp_path, mode)
    assert gate["why"] == "" and gate["ppid"] == report["me"]
    assert report["ended"] == "killed:time_limit:browser" and report["end_child"]["child"] == "ended"
    frames = [f for d in report["stacks"] for th in d["threads"] for f in th["frames"]]
    assert any("read_the_page_and_never_return" in f for f in frames), report["stacks"]
    assert report["seen"] == {"closed": ["4242"], "cleaned": 1} and not _alive(gate["pid"])


def test_through_the_real_redirector_ctrl_c_and_an_error_still_clean_up(tmp_path):
    (tmp_path / "c").mkdir()
    report, gate = _through_the_redirector(tmp_path / "c", "ignores_ctrl_c")
    assert gate["why"] == "" and report["ended"] == "killed:console:ctrl_c"
    assert report["seen"]["cleaned"] == 1 and not _alive(gate["pid"])
    (tmp_path / "e").mkdir()
    report, gate = _through_the_redirector(tmp_path / "e", "raises")
    assert gate["why"] == "" and report["ended"] == "exited:1" and report["seen"]["cleaned"] == 1


REAL_RUNNER_SUPERVISOR = textwrap.dedent('''
    import importlib.util, sys
    from pathlib import Path
    root, run_dir = Path(sys.argv[1]), Path(sys.argv[2])
    spec = importlib.util.spec_from_file_location("s", root / "scripts" / "live_supervision.py")
    s = importlib.util.module_from_spec(spec); spec.loader.exec_module(s)
    p = s.spawn_child(run_dir, [root / "scripts" / "facebook_pages_list_live.py", "run", "--run-dir", run_dir,
                                "--scenario", "account_bind", "--supervised"], cwd=str(root))
    sys.exit(p.wait(90))
''')


def test_the_real_runner_started_as_the_supervisor_starts_it_passes_the_launch_check(tmp_path):
    """The runner itself, nothing put on its path by the test (2026-12-07: the real run failed
    on 'No module named app' inside the launch check; the test child had added the path)."""
    if not VENV_PY.is_file():
        pytest.skip("no .venv on this machine")
    import os

    supervisor = tmp_path / "real_supervisor.py"
    supervisor.write_text(REAL_RUNNER_SUPERVISOR, encoding="utf-8")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    env = {k: v for k, v in os.environ.items() if k != sup.LAUNCH_TOKEN_ENV}
    env["PYTHONUTF8"] = "1"
    done = subprocess.run([str(VENV_PY), str(supervisor), str(ROOT), str(run_dir)], cwd=str(ROOT), env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    text = done.stdout + done.stderr
    assert "Traceback" not in text and "starts only through" not in text, text[-3000:]
    assert done.returncode == 2 and "no unused approval" in text, text[-3000:]   # past the launch, no approval
    assert list(run_dir.glob("launch.*.used"))                                 # the token was used, once


def test_the_runner_started_by_hand_or_with_a_copied_token_is_refused(tmp_path):
    if not VENV_PY.is_file():
        pytest.skip("no .venv on this machine")
    import os

    child = tmp_path / "gate_child.py"
    child.write_text(GATE_CHILD, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != sup.LAUNCH_TOKEN_ENV}
    by_hand = subprocess.run([str(VENV_PY), str(child), str(ROOT), str(tmp_path), "alone"], cwd=str(ROOT), env=env,
                             capture_output=True, timeout=60)
    assert by_hand.returncode == 2
    assert json.loads((tmp_path / "gate_alone.json").read_text(encoding="utf-8"))["why"] == "no_launch_token"
    token = sup.issue_launch(tmp_path)                       # a real launch's token, copied into another start
    copied = subprocess.run([str(VENV_PY), str(child), str(ROOT), str(tmp_path), "copied"], cwd=str(ROOT),
                            env={**env, sup.LAUNCH_TOKEN_ENV: token}, capture_output=True, timeout=60)
    assert copied.returncode == 2
    assert json.loads((tmp_path / "gate_copied.json").read_text(encoding="utf-8"))["why"] == \
        "parent_is_not_the_supervisor"


def test_every_live_launcher_keeps_its_text_safe():
    for f in (ROOT / "scripts").glob("*.ps1"):
        raw = f.read_bytes()
        assert all(b < 128 for b in raw) or raw.startswith(b"\xef\xbb\xbf"), f.name   # PowerShell 5.1 reads ANSI
    launcher = (ROOT / "scripts" / "facebook_live_supervised.ps1").read_text(encoding="ascii")
    assert "supervise" in launcher and "PYTHONUTF8" in launcher and "InputEncoding" in launcher
    assert "facebook_account_name" not in launcher and "run --run-dir" not in launcher
    fill = (ROOT / "scripts" / "facebook_fill_live.ps1").read_text(encoding="ascii")
    assert '"supervise"' in fill and '"run"' not in fill
