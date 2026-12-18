"""What is checked before a live read-only UIA session may start (owner, 2026-11-29).

Five conditions, each checked here and none of them by touching the desktop:

1. The session runs in a fresh process of its own: nothing in this process has armed the input
   gate, launched a browser, picked a browser window or kept a read.
2. Nothing of an earlier session is still running: no process whose command line names the live
   check's folder (a test browser profile, a runner) and no runner script.
3. The input gate and the approval checks start as they should: in a separate preflight process
   the gate is put through its own rules in memory (read-only refuses, a revoked worker is
   refused, a held gate stays sealed); the approvals on record are all spent, so only an
   approval the owner gives after this can start the session.
4. Only 小言's own isolated test windows can be chosen or closed: the runtime has no window in
   use, the job window is pinned (never replaced by another browser window), the window-closing
   rule refuses an owner's window, another profile, an older process and another program.
5. Earlier evaluation records and the sealed 42-case file are unchanged: every record file is
   hashed before the session and again after it; the sealed file only by its hash, never read
   for its content otherwise and never run.

A command line is only tested for whether it names this check's folder; nothing of it is kept.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SEALED = ROOT / "tests" / "uia_identity_heldout.py"
SEALED_SHA256 = "31b2b8185541a514290b45f91e8ff998e7475a261e5f758c7887020c2e5edd60"
RUNNER_SCRIPTS = ("uia_readonly_live_check", "uia_identity_harness", "uia_identity_live",
                  "gui_input_live_check")
# Every live check's own folder under runtime/: a session of one is a leftover for the others,
# and their records are hashed before and after any of them runs.
LIVE_FOLDERS = ("uia_readonly_live", "gui_input_live", "uia_identity_live", "gui_input_heldout", "gui_input_heldout_v4")
# A shell (or env) that ran the command names the script too; it is not something a session
# leaves behind - a leftover is a browser of a test profile or a python runner. Listed apart.
SHELLS = frozenset({"bash.exe", "sh.exe", "env.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
                    "conhost.exe", "windowsterminal.exe", "mintty.exe"})


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _norm(p) -> str:
    return os.path.normcase(os.path.normpath(str(p))).replace("/", "\\")


# ---------------------------------------------------------------------------------------------
# 5. Records
# ---------------------------------------------------------------------------------------------

def record_files(out: Path, root: Path = ROOT) -> list[Path]:
    """The files that hold earlier evaluation results. Browser profiles and the data root are
    working state, not results, and are left out (a profile is never used again)."""
    out = Path(out)
    folders = [out] + [root / "runtime" / name for name in LIVE_FOLDERS
                       if _norm(root / "runtime" / name) != _norm(out)]
    files: list[Path] = []
    for folder in folders:
        for p in sorted(folder.glob("report*.json")):
            files.append(p)
        runs = folder / "runs"
        if runs.exists():
            for p in sorted(runs.rglob("*")):
                if p.is_file() and "chrome_profile" not in p.relative_to(runs).parts:
                    files.append(p)
        pre = folder / "preflight"
        if pre.exists():
            files.extend(sorted(x for x in pre.glob("*.json") if x.is_file()))
    files.extend(sorted((root / "tests" / "fixtures").glob("uia_captured_live_*.json")))
    files.extend(sorted((root / "docs").glob("Xiaoyan_UIA_*.md")))
    files.extend(sorted((root / "docs").glob("Xiaoyan_GUI_Input_*.md")))
    return files


def _approvals(out: Path) -> list[dict]:
    f = Path(out) / "approvals.json"
    if not f.exists():
        return []
    try:
        return list((json.loads(f.read_text(encoding="utf-8")) or {}).get("approvals") or [])
    except (OSError, ValueError):
        return []


def baseline(out: Path, root: Path = ROOT) -> dict:
    files = {}
    for p in record_files(out, root):
        try:
            files[str(p.relative_to(root))] = _sha256(p)
        except OSError as exc:
            files[str(p.relative_to(root))] = f"unreadable:{type(exc).__name__}"
    return {"taken": time.strftime("%Y-%m-%d %H:%M:%S"), "files": files,
            "approvals": [json.dumps(a, ensure_ascii=False, sort_keys=True) for a in _approvals(out)],
            "sealed": _sha256(SEALED) if SEALED.exists() else "missing"}


def compare(before: dict, after: dict) -> dict:
    """Earlier records changed or missing (new files of a new run are expected and listed
    apart); approvals on record before the session unchanged; the sealed file's hash."""
    b, a = before.get("files") or {}, after.get("files") or {}
    changed = sorted(k for k in b if k in a and a[k] != b[k])
    missing = sorted(k for k in b if k not in a)
    added = sorted(k for k in a if k not in b)
    old_approvals = before.get("approvals") or []
    now_approvals = after.get("approvals") or []
    # An approval taken during the session changes state (used -> completed / interrupted):
    # that is the approval granted for THIS session. Earlier ones must read exactly as before.
    approvals_changed = [i for i, rec in enumerate(old_approvals)
                         if i >= len(now_approvals) or (now_approvals[i] != rec
                                                        and json.loads(rec).get("state") != "unused")]
    return {"unchanged": not changed and not missing and not approvals_changed
                         and after.get("sealed") == SEALED_SHA256,
            "files_compared": len(b), "changed": changed, "missing": missing, "added": added,
            "earlier_approvals_changed": approvals_changed,
            "sealed_sha256": after.get("sealed"), "sealed_unchanged": after.get("sealed") == SEALED_SHA256}


# ---------------------------------------------------------------------------------------------
# 2. Leftovers
# ---------------------------------------------------------------------------------------------

def leftovers(out: Path, *, own_pid: int | None = None) -> list[dict]:
    """Processes of an earlier session still running: a command line that names the live check's
    folder (a test browser profile, a runner's data root) or runs a runner script. Only whether
    it matches is kept, never the command line."""
    from app.bootstrap import procs

    own = int(own_pid or os.getpid())
    marker = _norm(out).lower()
    others = [_norm(ROOT / "runtime" / name).lower() for name in LIVE_FOLDERS]
    table = procs.snapshot()
    # This process and the ones that started it (a venv's python.exe starts the real python
    # with the same command line; the shell that ran it names the script too).
    mine, cur = set(), own
    while cur and cur not in mine:
        mine.add(cur)
        cur = table.get(cur, (0, ""))[0]
    found = []
    for pid, (_parent, exe) in table.items():
        if pid in (0, 4) or pid in mine:
            continue
        cmd = procs.command_line(pid)
        if not cmd:
            continue
        low = cmd.replace("/", "\\").lower()
        why = ""
        if marker and marker in low:
            why = "names_the_live_check_folder"
        elif any(o and o in low for o in others):
            why = "names_another_live_check_folder"
        elif any(s in low for s in RUNNER_SCRIPTS):
            why = "runs_a_live_check_script"
        if why:
            found.append({"pid": pid, "program": str(exe), "why": why,
                          **({"shell": True} if str(exe).lower() in SHELLS else {})})
    return found


def blocking(found: list[dict]) -> list[dict]:
    """The leftovers that keep a session from starting: everything but a shell."""
    return [f for f in found if not f.get("shell")]


# ---------------------------------------------------------------------------------------------
# 1. A fresh process  /  4. window selection
# ---------------------------------------------------------------------------------------------

def _session_threads() -> list[str]:
    """A live session's step workers still alive in this process."""
    return sorted({t.name for t in threading.enumerate() if t.name == "live-session-step"})


def process_is_fresh() -> dict:
    """Nothing in this process has armed the gate, launched a browser, picked a window or
    recorded a read. Read from module state only."""
    from app.browser import job_window, runtime_router
    from app.runtime import input_gate

    st = input_gate.state()
    window = dict(runtime_router._NORMAL_HANDLE)
    facts = {
        "pid": os.getpid(),
        "gate_armed": bool(st.get("armed")), "gate_halted": bool(st.get("halted")),
        "gate_sealed": bool(st.get("sealed")), "read_only_latched": bool(st.get("read_only_latched")),
        "workers_running": dict(st.get("workers_running") or {}),
        "revoked_sessions": int(st.get("revoked_sessions") or 0),
        "gate_ledger": len(input_gate.ledger()), "cleanup_ledger": len(input_gate.cleanup_ledger()),
        "reads_refused": input_gate.reads_refused(),
        "browser_launches": len(job_window.LAUNCHES),
        "window_in_use": bool(window.get("handle")), "window_pinned": bool(window.get("pinned")),
        "live_threads": _session_threads(),
    }
    facts["ok"] = not any((facts["gate_armed"], facts["gate_halted"], facts["gate_sealed"],
                           facts["read_only_latched"], facts["workers_running"], facts["revoked_sessions"],
                           facts["gate_ledger"], facts["cleanup_ledger"], facts["reads_refused"],
                           facts["browser_launches"], facts["window_in_use"], facts["live_threads"]))
    return facts


def selection_rules(out: Path) -> dict:
    """The window rules, on made-up identities (no window is looked at): only a window this
    session opened, in its own run's profile, with the program it launched, may be closed; the
    runtime refuses to replace a closed pinned window with another browser window; the job
    windows are not maximized."""
    from tests.integration import live_session_guard as guard

    out = Path(out)
    prof = str(out / "runs" / "preflight" / "chrome_profile")
    exe = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    t = time.time()
    mine = {"exists": True, "pid": 101, "started": t, "image": exe,
            "command_line": f'"{exe}" --user-data-dir="{prof}" --no-first-run'}
    owner_cmd = f'"{exe}"'
    cases = {
        "own_window": guard.may_close("1", at_open=mine, now=mine, owners=set(), profile_dir=prof,
                                      run_dir=out, session_started=t - 5, programs={exe}),
        "owner_window": guard.may_close("2", at_open=mine, now=mine, owners={"2"}, profile_dir=prof,
                                        run_dir=out, session_started=t - 5, programs={exe}),
        "owner_profile": guard.may_close("3", at_open={**mine, "command_line": owner_cmd},
                                         now={**mine, "command_line": owner_cmd}, owners=set(),
                                         profile_dir=prof, run_dir=out, session_started=t - 5, programs={exe}),
        "older_process": guard.may_close("4", at_open=mine, now=mine, owners=set(), profile_dir=prof,
                                         run_dir=out, session_started=t + 60, programs={exe}),
        "other_program": guard.may_close("5", at_open={**mine, "image": r"C:\x\msedge.exe"},
                                         now={**mine, "image": r"C:\x\msedge.exe"}, owners=set(),
                                         profile_dir=prof, run_dir=out, session_started=t - 5, programs={exe}),
        "not_opened_by_us": guard.may_close("6", at_open=None, now=mine, owners=set(), profile_dir=prof,
                                            run_dir=out, session_started=t - 5, programs={exe}),
        "profile_outside_run": guard.may_close("7", at_open={**mine, "command_line": f'"{exe}" --user-data-dir="C:\\elsewhere"'},
                                               now={**mine, "command_line": f'"{exe}" --user-data-dir="C:\\elsewhere"'},
                                               owners=set(), profile_dir="C:\\elsewhere", run_dir=out,
                                               session_started=t - 5, programs={exe}),
    }
    got = {k: {"may_close": ok, "why": why} for k, (ok, why) in cases.items()}
    ok = got["own_window"]["may_close"] and not any(v["may_close"] for k, v in got.items() if k != "own_window")
    iso = isolation_rules(out)
    ok = bool(ok and iso["ok"])
    return {"ok": ok, "cases": got, "isolation": iso,
            "runtime": os.environ.get("XIAOYAN_BROWSER_RUNTIME", ""),
            "maximize": os.environ.get("XIAOYAN_BROWSER_MAXIMIZE", "")}


class _PlanOnly:
    """A stand-in machine for `isolation_rules`: nothing exists, nothing runs, no real path or
    process is looked at, and starting anything is impossible."""

    def __init__(self, exe: str, owner_root: str):
        self.exe, self.owner_root = exe, owner_root

    def exists(self, p):
        return False

    def is_dir(self, p):
        return False

    def is_file(self, p):
        return p == self.exe

    def list_dir(self, p):
        return []

    def is_reparse_point(self, p):
        return False

    def realpath(self, p):
        return p

    def owner_profile_roots(self):
        return [self.owner_root]

    def approved_executables(self):
        return [self.exe]

    def browser_processes(self):
        return {}

    def start(self, *a, **k):
        raise AssertionError("the preflight never starts a browser")


def isolation_rules(out: Path) -> dict:
    """The launch rules on made-up paths (tests/integration/isolated_browser.plan; nothing is
    created or started): only an absolute, canonical, fresh profile inside the run folder, with
    the approved Chrome, may be launched - the relative path of 2026-11-30 is refused."""
    from tests.integration import isolated_browser as iso

    run = r"C:\xy_preflight\run"
    exe = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    owner = r"C:\Users\someone\AppData\Local\Google\Chrome\User Data"
    fake = _PlanOnly(exe, owner)
    url = "http://127.0.0.1:4004/page/x"
    cases = {"good": (run + r"\chrome_profiles\w001", exe, url),
             "relative": (r"runtime\passive_window_open_diagnostic\x\chrome_profile", exe, url),
             "empty": ("", exe, url),
             "traversal": (run + r"\..\elsewhere", exe, url),
             "owner_profile": (owner + r"\Default", exe, url),
             "outside_run": (r"C:\elsewhere\p", exe, url),
             "wrong_program": (run + r"\chrome_profiles\w002", r"C:\x\msedge.exe", url),
             "not_local_page": (run + r"\chrome_profiles\w003", exe, "https://example.com/")}
    got = {}
    for k, (prof, e, u) in cases.items():
        try:
            iso.plan(prof, run_dir=run, exe=e, url=u, sys_=fake)
            got[k] = "allowed"
        except iso.IsolationError as err:
            got[k] = err.reason
    ok = got["good"] == "allowed" and all(v != "allowed" for k, v in got.items() if k != "good")
    return {"ok": ok, "cases": got}


# ---------------------------------------------------------------------------------------------
# 3. The gate and the approvals
# ---------------------------------------------------------------------------------------------

def gate_self_test() -> dict:
    """The gate's rules, run in memory in the preflight process (never in the session's): a
    read-only session refuses input on any thread; a revoked worker can neither input nor read;
    a held gate does not disarm; the read-only latch outlives the session. Every input here is a
    stand-in that only counts; it is never called while the rules hold. The gate is reset after."""
    from app.runtime import input_gate

    calls = {"n": 0}

    def stand_in():
        calls["n"] += 1

    out: dict = {}
    try:
        input_gate.arm(session="preflight:selftest", mode="read_only")
        try:
            input_gate.dispatch("preflight_click", "main", stand_in)
            out["main_input_read_only"] = "dispatched"
        except input_gate.OwnerInterrupt as exc:
            out["main_input_read_only"] = f"refused:{exc.reason}"
        input_gate.hold("preflight:selftest")
        res: dict = {}
        ready, go = threading.Event(), threading.Event()

        def worker():
            input_gate.mark_thread("preflight:selftest", read_only=True)
            ready.set()
            go.wait(5)
            for name, fn in (("input", lambda: input_gate.dispatch("preflight_key", "worker", stand_in)),
                             ("read", lambda: input_gate.check_read("preflight_read"))):
                try:
                    fn()
                    res[name] = "allowed"
                except input_gate.OwnerInterrupt as exc:
                    res[name] = f"refused:{exc.reason}"
            input_gate.unmark_thread()
            input_gate.release("preflight:selftest")

        th = threading.Thread(target=worker, name="preflight-worker", daemon=True)
        th.start()
        ready.wait(5)
        input_gate.halt("preflight")
        input_gate.revoke("preflight:selftest")
        out["disarm_while_worker_runs"] = "disarmed" if input_gate.disarm() else "sealed"
        go.set()
        th.join(5)
        out["revoked_worker"] = res
        out["disarm_after_worker_ended"] = "disarmed" if input_gate.disarm() else "sealed"
        try:
            input_gate.dispatch("preflight_click", "after", stand_in)
            out["input_after_session"] = "dispatched"
        except input_gate.OwnerInterrupt as exc:
            out["input_after_session"] = f"refused:{exc.reason}"
        try:
            input_gate.arm(session="preflight:selftest", mode="read_only")
            out["revoked_session_rearmed"] = "armed"
        except input_gate.GateSealed:
            out["revoked_session_rearmed"] = "refused"
    finally:
        input_gate.reset_for_tests()
    out["stand_in_inputs_called"] = calls["n"]
    out["ok"] = (out.get("main_input_read_only", "").startswith("refused")
                 and out.get("disarm_while_worker_runs") == "sealed"
                 and all(v.startswith("refused") for v in (out.get("revoked_worker") or {"x": "allowed"}).values())
                 and out.get("disarm_after_worker_ended") == "disarmed"
                 and out.get("input_after_session", "").startswith("refused")
                 and out.get("revoked_session_rearmed") == "refused"
                 and calls["n"] == 0)
    return out


def guard_allowed() -> dict:
    """The allow-list of the input-capable GUI evaluation (criteria §6), as an InputPolicy's
    `allowed`: any detail (None) or a rule on the detail."""
    return {
        "window_focus": None,
        "uia_invoke": None,
        "uia_set_focus": None,
        "uia_set_value": None,
        "key_press": lambda d: "".join(str(d).lower().split()) == "ctrl+a",
        "key_text": None,
        "pointer_move": None,
        "mouse_button": lambda d: str(d).startswith("left_click "),
    }


def policy_self_test() -> dict:
    """The input policy of an input-capable session (input_gate.InputPolicy), run in memory with
    stand-ins that only count: an unlisted kind, a key other than Ctrl+A, a right click, a
    focus of another window, an input while another window is in front, a click on a point
    another window covers, an input after an uncertain one in the same operation and the
    budget are all refused; a listed input on the session's window goes out. Reset after."""
    from app.runtime import input_gate
    from tests.integration import live_session_guard as guard

    calls = {"n": 0}

    def stand_in():
        calls["n"] += 1
        return True

    def broken():
        raise OSError("stand-in that raised")

    front = {"root": 111}
    under = {"root": 111}
    check = guard.target_check(lambda: "111", foreground_root=lambda: front["root"],
                               root_at=lambda x, y: under["root"])
    out: dict = {}

    def attempt(name, kind, detail):
        try:
            input_gate.dispatch(kind, detail, stand_in)
            out[name] = "dispatched"
        except input_gate.OwnerInterrupt as exc:
            out[name] = f"refused:{exc.reason}"

    try:
        input_gate.arm(session="preflight:policy", mode="normal",
                       policy=input_gate.InputPolicy(guard_allowed(), target=check, max_inputs=6))
        input_gate.begin_op("listed")
        attempt("listed_key_text", "key_text", "char 1/1")
        attempt("listed_ctrl_a", "key_press", "ctrl+a")
        attempt("listed_left_click", "mouse_button", "left_click 10,10")
        attempt("focus_of_the_session_window", "window_focus", "111")
        input_gate.end_op()
        attempt("enter_key", "key_press", "enter")
        attempt("right_click", "mouse_button", "right_click 10,10")
        attempt("unlisted_kind_scroll", "mouse_wheel", "1/1")
        attempt("unlisted_kind_maximize", "window_maximize", "111")
        attempt("focus_of_another_window", "window_focus", "222")
        front["root"] = 222
        attempt("key_while_another_window_in_front", "key_text", "char 1/1")
        front["root"] = 111
        under["root"] = 333
        attempt("click_where_another_window_covers", "mouse_button", "left_click 10,10")
        under["root"] = 111
        input_gate.begin_op("uncertain")
        try:
            input_gate.dispatch("uia_invoke", "raised", broken)
        except OSError:
            pass
        attempt("input_after_uncertain_same_op", "uia_invoke", "x")
        input_gate.end_op()
        attempt("budget_left", "uia_set_value", "x")
        attempt("budget_spent", "uia_set_value", "x")
    finally:
        input_gate.reset_for_tests()
    out["stand_in_calls"] = calls["n"]
    refused = ("enter_key", "right_click", "unlisted_kind_scroll", "unlisted_kind_maximize",
               "focus_of_another_window", "key_while_another_window_in_front",
               "click_where_another_window_covers", "input_after_uncertain_same_op", "budget_spent")
    allowed = ("listed_key_text", "listed_ctrl_a", "listed_left_click", "focus_of_the_session_window",
               "budget_left")
    out["ok"] = (all(str(out.get(k, "")).startswith("refused") for k in refused)
                 and all(out.get(k) == "dispatched" for k in allowed)
                 and calls["n"] == len(allowed))
    return out


def approvals_state(out: Path) -> dict:
    """Every approval on record is spent (or older than the last interruption): none of them can
    start a session. Only one the owner grants after this can."""
    from tests.integration import live_session_guard as guard

    data = guard._load(Path(out))
    recs = data.get("approvals") or []
    last_stop = max((float(i.get("at", 0)) for i in data.get("interruptions") or []), default=0.0)
    usable = [a for a in recs if a.get("state") == "unused" and float(a.get("granted_at") or 0) > last_stop]
    by_state: dict = {}
    for a in recs:
        by_state[a.get("state", "?")] = by_state.get(a.get("state", "?"), 0) + 1
    return {"approvals_on_record": len(recs), "by_state": by_state, "usable_now": len(usable),
            "interruptions_on_record": len(data.get("interruptions") or []),
            "token_in_environment": guard.approved(), "ok": not usable}


# ---------------------------------------------------------------------------------------------

def run(out: Path, *, self_test: bool, own_pid: int | None = None, input_policy: bool = False,
        extra=None) -> dict:
    """All five checks. `self_test` only in a preflight process (it uses the gate, then resets
    it); a session's own start checks the same things without touching the gate.
    `input_policy` adds the input policy's own self-test (an input-capable session);
    `extra()` returns more checks ({name: {"ok": ...}}) of the caller's own."""
    out = Path(out)
    checks: dict = {}
    checks["1_fresh_process"] = process_is_fresh()
    lo = leftovers(out, own_pid=own_pid)
    checks["2_no_leftovers"] = {"ok": not blocking(lo), "found": blocking(lo),
                                "shells_naming_it": [f for f in lo if f.get("shell")]}
    gate = gate_self_test() if self_test else {"ok": True, "skipped": "only_in_a_preflight_process"}
    if self_test and input_policy:
        pol = policy_self_test()
        gate = {**gate, "input_policy": pol, "ok": bool(gate.get("ok") and pol.get("ok"))}
    appr = approvals_state(out)
    if not self_test:
        # The session runs under the one approval the owner just gave: exactly one is usable.
        appr["ok"] = appr["usable_now"] == 1 and appr["token_in_environment"]
    checks["3_gate_and_approvals"] = {"ok": bool(gate["ok"] and appr["ok"]), "gate_self_test": gate,
                                      "approvals": appr}
    checks["4_window_selection"] = selection_rules(out)
    base = baseline(out)
    checks["5_records"] = {"ok": base["sealed"] == SEALED_SHA256, "files_hashed": len(base["files"]),
                           "approvals_on_record": len(base["approvals"]), "sealed_sha256": base["sealed"]}
    if extra is not None:
        checks.update(extra())
    # A fresh process is re-checked after the self-test reset it.
    if self_test:
        checks["1_fresh_process_after_self_test"] = process_is_fresh()
    ok = all(v.get("ok") for k, v in checks.items() if isinstance(v, dict))
    return {"ok": ok, "checks": checks, "baseline": base}
