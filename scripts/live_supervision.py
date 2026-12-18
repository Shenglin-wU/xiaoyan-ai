"""Hard limits from outside, hang diagnostics, and approval text for the live runners
(2026-12-07, after an account_bind run hung at its /me read for ten minutes: its own 120 s timer
and Ctrl+C both ran inside the hung process and neither ended it, and its approval had been
written through PowerShell with the account name turned into U+FFFD).

* A SUPERVISOR process starts the run as a child in the same console and enforces the limits
  itself: the time the child spends in each kind of part (starting, quiet wait, browser,
  answering, in between, closing) is added up from the child's own progress notes, and past a
  kind's budget the child is first asked for its stacks and then ended - only that child and the
  python / shell processes it started, never a browser. The supervisor then closes 小言's own
  work window (only while every tab in it is one the run opened) and removes the run's test
  binding and secret, in its own process: nothing of the stop depends on the hung child.
* DIAGNOSIS, no personal data: the last call started and the last one finished (tool and
  runtime action NAMES only, never arguments), the stacks of every thread (file, line and
  function only; paths outside this checkout cut to their tail), the phase that ran out, and
  what the window close and the data cleanup found.
* APPROVAL TEXT: an approval is written in UTF-8 by this module, read back byte for byte and
  compared; it carries a digest of its owner-written fields; a run refuses an approval that is
  not strict UTF-8, holds U+FFFD, a question mark or control / private-use characters in a name,
  looks mis-decoded, or no longer matches its digest.

Nothing here opens a browser, asks a model or touches the owner's own windows.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ---- 3. approval text ---------------------------------------------------------------------------
NAME_FIELDS = ("facebook_account_name", "page_name", "categories")
# Keys the runner itself writes after the approval was given: never part of the digest.
RUNNER_KEYS = frozenset({"state", "claimed_at", "used_at", "prestart_failures", "expired_why", "text_fields",
                         "text_sha256"})


def _strings(value, key=""):
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(v, str(k))
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v, key)


def _bad_char(s: str) -> str:
    for ch in s:
        o = ord(ch)
        if ch == "�":
            return "replacement_character"
        if 0xD800 <= o <= 0xDFFF:
            return "lone_surrogate"
        if (o < 0x20 and ch not in "\t\n\r") or 0x7F <= o <= 0x9F:
            return "control_character"
        if 0xE000 <= o <= 0xF8FF:
            return "private_use_character"
    return ""


def name_problem(s: str) -> str:
    """Why a name the owner gave cannot be what they wrote, or ''."""
    if not s.strip():
        return "empty"
    bad = _bad_char(s)
    if bad:
        return bad
    if "?" in s:
        return "question_mark"                 # what a lost character becomes on the way
    if any(0xA0 <= ord(ch) <= 0xFF for ch in s):
        return "looks_misdecoded"              # UTF-8 bytes read as Latin-1 / cp1252
    return ""


def fields_digest(data: dict, fields) -> str:
    owned = {k: data.get(k) for k in sorted(fields)}
    return hashlib.sha256(json.dumps(owned, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def approval_text_problem(raw: bytes, *, need_digest: bool = False) -> str:
    """'' when the approval's bytes are what an approval written by `write_approval` holds."""
    try:
        text = raw.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        return "not_utf8"
    try:
        data = json.loads(text)
    except ValueError:
        return "not_json"
    if not isinstance(data, dict):
        return "not_an_object"
    for key, s in _strings(data):
        bad = _bad_char(s)
        if bad:
            return f"{bad}:{key}"
    for key in NAME_FIELDS:
        if key not in data:
            continue
        vals = data[key] if isinstance(data[key], list) else [data[key]]
        for v in vals:
            why = name_problem(v) if isinstance(v, str) else "not_text"
            if why:
                return f"{why}:{key}"
    names_people = any(k in data for k in NAME_FIELDS)
    fields = data.get("text_fields")
    if fields is None:
        return "no_digest" if (need_digest or names_people) else ""
    if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields) or set(fields) & RUNNER_KEYS:
        return "digest_fields_unreadable"
    if any(k in data and k not in fields and k not in RUNNER_KEYS for k in data):
        return "field_not_in_digest"
    if data.get("text_sha256") != fields_digest(data, fields):
        return "digest_mismatch"
    return ""


def write_approval(path: Path, data: dict) -> dict:
    """Write an approval in UTF-8, read it back and compare. Raises ValueError (and leaves no
    file) when the read-back is not exactly what was meant."""
    path = Path(path)
    if path.exists():
        raise ValueError("approval_exists")
    body = {k: v for k, v in data.items() if k not in ("text_fields", "text_sha256")}
    for key, s in _strings(body):
        bad = _bad_char(s)
        if bad:
            raise ValueError(f"{bad}:{key}")
    fields = sorted(k for k in body if k not in RUNNER_KEYS)
    body.update(text_fields=fields, text_sha256=fields_digest(body, fields))
    raw = (json.dumps(body, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    tmp = path.with_name(path.name + ".writing")
    tmp.write_bytes(raw)
    back = tmp.read_bytes()
    why = "" if back == raw else "bytes_differ"
    why = why or approval_text_problem(back, need_digest=True)
    if not why and json.loads(back.decode("utf-8")) != body:
        why = "content_differs"
    if why:
        tmp.unlink(missing_ok=True)
        raise ValueError(why)
    os.replace(tmp, path)
    return body


def code_points(s: str) -> str:
    return " ".join(f"U+{ord(ch):04X}" for ch in s)


# ---- 2. progress notes and stacks (the child) ---------------------------------------------------
PROGRESS_FILE = "progress.json"
STACKS_RAW = "stacks_raw.txt"
DUMP_REQUEST = "dump_now"


class Progress:
    """What the child is doing, written to the run folder after every change: the phase, the
    last call started / finished (names only), and the windows it opened (handle, process, the
    tab identities it opened). Writing never raises into the run."""

    def __init__(self, run_dir: Path, budgets: dict | None = None, *, backup_after_s: float | None = None):
        self.run_dir = Path(run_dir)
        self.backup_after_s = BACKUP_DUMP_AFTER_S if backup_after_s is None else float(backup_after_s)
        self.file = self.run_dir / PROGRESS_FILE
        self.budgets = dict(budgets or {})
        self._lock = threading.Lock()
        self.state = {"pid": os.getpid(), "started_at": time.time(), "phase": "starting",
                      "phase_since": time.time(), "doing": None, "last_done": None, "calls_done": 0,
                      "windows": {}}
        self._raw = None
        self._save()

    def _save(self) -> None:
        try:
            tmp = self.file.with_name(self.file.name + ".tmp")
            tmp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.file)
        except Exception:  # noqa: BLE001 - a note that cannot be written never stops the run
            pass

    def phase(self, name: str) -> None:
        with self._lock:
            if self.state["phase"] != name:
                self.state.update(phase=name, phase_since=time.time())
                self._save()
        self._arm_backup_dump(name)

    def doing(self, what: str) -> None:
        with self._lock:
            self.state["doing"] = {"what": str(what)[:80], "at": time.time()}
            self._save()

    def done(self, what: str, ok) -> None:
        with self._lock:
            self.state["last_done"] = {"what": str(what)[:80], "ok": ok, "at": time.time()}
            self.state["calls_done"] += 1
            if (self.state.get("doing") or {}).get("what") == str(what)[:80]:
                self.state["doing"] = None
            self._save()

    def window(self, handle, pid: int, tabs=None) -> None:
        with self._lock:
            w = self.state["windows"].setdefault(str(handle), {"pid": int(pid or 0), "tabs": []})
            for t in tabs or []:
                if t and str(t) not in w["tabs"]:
                    w["tabs"].append(str(t))
            self._save()

    # stacks: on request from the supervisor, and as a backup from faulthandler's own C thread
    def start_stacks(self) -> None:
        import faulthandler

        self._raw = open(self.run_dir / STACKS_RAW, "a", encoding="utf-8")   # noqa: SIM115 - kept open
        faulthandler.enable(file=self._raw, all_threads=True)
        threading.Thread(target=self._dump_on_request, daemon=True, name="stack-dump-on-request").start()
        self._arm_backup_dump(self.state["phase"])

    def _dump_on_request(self) -> None:
        import faulthandler

        request = self.run_dir / DUMP_REQUEST
        while True:
            time.sleep(0.2)
            if request.exists():
                try:
                    self._raw.write(f"\n=== requested {time.time():.1f} ===\n")
                    self._raw.flush()
                    faulthandler.dump_traceback(file=self._raw, all_threads=True)
                    self._raw.flush()
                    request.unlink(missing_ok=True)
                except Exception:  # noqa: BLE001
                    pass

    def _arm_backup_dump(self, name: str) -> None:
        """faulthandler's own thread needs no Python lock: if the phase overruns its budget the
        stacks are written even when the main thread holds the interpreter in a C call."""
        if self._raw is None:
            return
        import faulthandler

        budget = self.budgets.get(name)
        faulthandler.cancel_dump_traceback_later()
        if budget:
            faulthandler.dump_traceback_later(float(budget) + self.backup_after_s, repeat=False, file=self._raw)


_FRAME_RE = re.compile(r'^\s*File "(?P<path>[^"]+)", line (?P<line>\d+) in (?P<func>\S+)')
_THREAD_RE = re.compile(r"^(?P<cur>Current thread|Thread) (?P<id>0x[0-9a-fA-F]+)")


def _short_path(path: str) -> str:
    p = path.replace("\\", "/")
    root = str(ROOT).replace("\\", "/").rstrip("/") + "/"
    if p.lower().startswith(root.lower()):
        rel = p[len(root):]
        return rel.split("site-packages/", 1)[1] if "site-packages/" in rel else rel
    for marker in ("site-packages/", "/Lib/", "/lib/"):
        if marker in p:
            return p.split(marker, 1)[1]
    return p.rsplit("/", 1)[-1]


def redact_stacks(raw: str) -> list[dict]:
    """faulthandler's dumps as {thread, frames: ['file:line func']} - nothing but code
    locations; a path is kept only relative to this checkout or the Python library."""
    dumps, threads, cur = [], None, None
    for line in raw.splitlines():
        if line.startswith("=== requested") or line.startswith("Timeout ("):
            threads = []
            dumps.append({"kind": "requested" if line.startswith("===") else "backup", "threads": threads})
            cur = None
            continue
        m = _THREAD_RE.match(line)
        if m:
            if threads is None:
                threads = []
                dumps.append({"kind": "other", "threads": threads})
            cur = {"thread": m.group("id"), "current": m.group("cur") == "Current thread", "frames": []}
            threads.append(cur)
            continue
        m = _FRAME_RE.match(line)
        if m and cur is not None:
            cur["frames"].append(f"{_short_path(m.group('path'))}:{m.group('line')} {m.group('func')}")
    return dumps


# ---- 1. the supervisor --------------------------------------------------------------------------
KILL_GRACE_S = 8.0              # after a budget ran out: the child's own stop, then it is ended
BACKUP_DUMP_AFTER_S = 4.0       # faulthandler's own dump, before the end
STOP_GRACE_S = 8.0              # Ctrl+C: the child stops itself within this, or it is ended
CLOSE_TIMEOUT_S = 3.0           # each step of closing the work window (a hung UI read is left)
SUPERVISOR_FILE = "supervisor.json"
# Ended when they are the child's: never a browser (the work window's browser may be the
# owner's own Chrome, started by the child when none was running).
KILLABLE = frozenset({"python.exe", "pythonw.exe", "powershell.exe", "pwsh.exe", "cmd.exe", "conhost.exe"})


def budgets_for(scenario: dict, *, answer_window_s: float, quiet_within_s: float = 60.0,
                fill_quiet_within_s: float = 60.0) -> dict:
    """Seconds each kind of part may take in total (added up over the run)."""
    asks = bool(scenario.get("bind_first") or scenario.get("phase") == "bind")
    return {"starting": 90.0,
            "quiet": quiet_within_s + 10.0 + (fill_quiet_within_s if scenario.get("bind_first") else 0.0),
            "browser": float(scenario["limit_s"]),
            "answering": float(answer_window_s) if asks else 0.0,
            "between": 45.0,
            "closing": 60.0}


class Budget:
    """Time spent per kind of part, from the phases the child reports (seen by the
    supervisor's own clock). A phase the supervisor does not know counts as 'between'."""

    def __init__(self, budgets: dict, clock=time.monotonic):
        self.budgets, self._clock = dict(budgets), clock
        self.used = {k: 0.0 for k in budgets}
        self.phase, self._since = "starting", clock()

    def see(self, phase: str) -> None:
        phase = phase if phase in self.budgets else "between"
        now = self._clock()
        if phase != self.phase:
            self.used[self.phase] += now - self._since
            self.phase, self._since = phase, now

    def used_now(self, kind: str) -> float:
        return self.used[kind] + (self._clock() - self._since if kind == self.phase else 0.0)

    def over(self) -> tuple[str, float]:
        """(kind, seconds past its budget) for the current phase, or ('', 0)."""
        past = self.used_now(self.phase) - self.budgets[self.phase]
        return (self.phase, past) if past > 0 else ("", 0.0)


def read_progress(run_dir: Path) -> dict:
    try:
        return json.loads((Path(run_dir) / PROGRESS_FILE).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - mid-replace or not written yet
        return {}


def _in_time(fn, timeout_s: float, default):
    """fn() in a thread of its own; `default` when it has not answered in time (a UI read that
    hangs is left behind; the supervisor goes on)."""
    box: dict = {}

    def run():
        try:
            box["v"] = fn()
        except Exception as exc:  # noqa: BLE001
            box["v"] = {"error": type(exc).__name__}

    t = threading.Thread(target=run, daemon=True, name="supervisor-step")
    t.start()
    t.join(timeout_s)
    return box.get("v", default)


def window_pid(handle) -> int:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    if not user32.IsWindow(int(handle)):
        return 0
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(int(handle), ctypes.byref(pid))
    return int(pid.value)


def _tabs_of(handle) -> list | None:
    from app.browser import windows_uia_bridge as bridge

    read = bridge.tab_items_for_window(str(handle))
    els = read.get("elements") if isinstance(read, dict) else None
    return None if els is None else [str(t.get("tab_id") or "") for t in els]


def _close(handle) -> dict:
    from app.browser import job_window

    return job_window.close_window_reporting(str(handle), timeout_s=2.0, leave_unsaved=True)


def close_owned_window(handle, entry: dict, *, pid_of=window_pid, tabs_of=_tabs_of, close=_close,
                       timeout_s: float = CLOSE_TIMEOUT_S) -> dict:
    """Close one window the child opened - the same rule as the task's own close: still that
    window (same process), and every tab in it one the run opened (a window just opened, not
    yet holding a noted tab, may hold its one first tab only). Counts, never titles."""
    pid = pid_of(handle)
    if not pid:
        return {"closed": True, "reason": "already_gone"}
    if int(entry.get("pid") or 0) and pid != int(entry["pid"]):
        return {"closed": False, "reason": "not_the_same_window"}
    tabs = _in_time(lambda: tabs_of(handle), timeout_s, "timeout")
    if tabs == "timeout":
        return {"closed": False, "reason": "tabs_unreadable_in_time_left_open"}
    if not isinstance(tabs, list) or not tabs:
        return {"closed": False, "reason": "tabs_unreadable_left_open"}
    ours = [t for t in entry.get("tabs") or [] if t]
    counts = {"tabs": len(tabs), "ours_noted": len(ours)}
    if ours and any(t not in ours for t in tabs):
        return {"closed": False, "reason": "holds_a_tab_not_ours", **counts}
    if not ours and len(tabs) != 1:
        return {"closed": False, "reason": "new_window_holds_more_than_its_first_tab", **counts}
    out = _in_time(lambda: close(handle), timeout_s + 2.0, "timeout")
    if out == "timeout":
        return {"closed": False, "reason": "close_did_not_answer_in_time", **counts}
    return {"closed": bool(out.get("closed")), "reason": str(out.get("reason") or ""), **counts}


def end_child(proc, *, started_at: float, snapshot=None, creation_time=None, terminate=None) -> dict:
    """End the child and the python / shell processes it started (by parent chain, started
    after it). A browser it started is left: it may be the owner's own Chrome."""
    from app.bootstrap import procs

    snapshot = snapshot or procs.snapshot
    creation_time = creation_time or procs.creation_time
    terminate = terminate or procs.terminate
    table = snapshot()
    kids = procs.descendants(int(proc.pid), table)
    ended, left = [], []
    for pid in reversed(kids):
        name = str((table.get(pid) or (0, ""))[1]).lower()
        if name in KILLABLE and creation_time(pid) >= started_at - 1.0:
            if terminate(pid, 1500):
                ended.append(name)
        else:
            left.append(name)
    try:
        proc.kill()
        proc.wait(5)
        child = "ended"
    except Exception as exc:  # noqa: BLE001
        child = "error:" + type(exc).__name__
    return {"child": child, "children_ended": ended, "left_running": sorted(set(left))}


def supervise(run_dir: Path, budgets: dict, *, spawn, clean_data, keep_binding=lambda: False, clock=time.monotonic,
              sleep=time.sleep, close_window=close_owned_window, end=end_child, poll_s: float = 0.25,
              kill_grace_s: float = KILL_GRACE_S, stop_grace_s: float = STOP_GRACE_S,
              install_console=None) -> dict:
    """Run the child and enforce the budgets from outside. Returns (and writes) the report."""
    run_dir = Path(run_dir)
    (run_dir / DUMP_REQUEST).unlink(missing_ok=True)
    report: dict = {"budgets_s": budgets, "kill_grace_s": kill_grace_s, "started_at": time.time()}
    lock = threading.Lock()
    stop_req: dict = {}

    def on_console(why: str, ends_process: bool) -> None:
        stop_req.setdefault("why", "console:" + why)
        stop_req.setdefault("at", clock())
        if ends_process:
            # About 5 s before Windows ends this process too: end the child now, then clean up.
            with lock:
                if not report.get("ended"):
                    finish("killed:console:" + why, kill=True, quick=True)

    proc = spawn()
    started_at = time.time()
    report.update(child_pid=int(proc.pid), child_started_at=started_at)
    budget = Budget(budgets, clock)
    dump_at: dict = {}

    def finish(why: str, *, kill: bool, quick: bool = False) -> None:
        report["ended"] = why
        prog = read_progress(run_dir)
        report["progress"] = {k: prog.get(k) for k in ("phase", "doing", "last_done", "calls_done")}
        report["time_used_s"] = {k: round(budget.used_now(k), 1) for k in budgets}
        if kill:
            report["end_child"] = end(proc, started_at=started_at)
        else:
            report["child_exit"] = proc.returncode
        raw = run_dir / STACKS_RAW
        if raw.is_file():
            try:
                report["stacks"] = redact_stacks(raw.read_text(encoding="utf-8", errors="replace"))
                raw.unlink()
            except OSError as exc:
                report["stacks_error"] = type(exc).__name__
        report["windows"] = {}
        for handle, entry in (prog.get("windows") or {}).items():
            report["windows"][str(len(report["windows"]) + 1)] = close_window(
                handle, entry, timeout_s=1.0 if quick else CLOSE_TIMEOUT_S)
        if kill or not keep_binding():
            report["cleanup"] = _in_time(clean_data, 2.0 if quick else 20.0, {"cleaned": False,
                                                                              "reason": "cleanup_timeout"})
        else:
            report["cleanup"] = {"skipped": "kept_identity_passed"}
        report["finished_at"] = time.time()
        write_report(run_dir, report)

    if install_console:
        install_console(on_console)
    while True:
        with lock:
            if report.get("ended"):
                break
            code = proc.poll()
            if code is not None:
                finish(f"exited:{code}", kill=False)
                break
            budget.see(str(read_progress(run_dir).get("phase") or "starting"))
            kind, past = budget.over()
            if kind and kind not in dump_at:
                dump_at[kind] = clock()
                report.setdefault("ran_out", []).append({"phase": kind, "budget_s": budgets[kind]})
                (run_dir / DUMP_REQUEST).write_text("1", encoding="utf-8")
            if kind and past >= kill_grace_s:
                sleep(1.0)                      # the requested dump: written within a second
                finish("killed:time_limit:" + kind, kill=True)
                break
            if stop_req and clock() - stop_req["at"] >= stop_grace_s:
                (run_dir / DUMP_REQUEST).write_text("1", encoding="utf-8")
                sleep(1.0)
                finish("killed:" + stop_req["why"], kill=True)
                break
        sleep(poll_s)
    return report


# ---- starting the child: the real interpreter, and a launch it can check -------------------------
# 2026-12-07: the first supervised live run refused itself a second in. In a Windows venv,
# Scripts\python.exe is a small redirector that starts the base interpreter as ITS child, so the
# runner's parent was the redirector, never the supervisor. The supervisor now starts the base
# interpreter itself, told which venv to use the way the redirector tells it
# (__PYVENV_LAUNCHER__): the child's parent IS the supervisor, and the process the supervisor
# holds (and ends) is the one that runs. The child accepts the launch only when ALL of these
# hold - none of them alone is enough:
#   * its parent process is the supervisor recorded in the run folder (pid AND start time, so a
#     reused pid is not it), and it runs the supervisor's own Python environment;
#   * it holds the launch's one-time token (passed in its environment only, never on a command
#     line, removed from its environment at once), matching the hash the supervisor wrote;
#   * the token is at most LAUNCH_VALID_S old and was never used before (a marker taken with
#     O_EXCL).
LAUNCH_FILE = "launch.json"
LAUNCH_TOKEN_ENV = "XIAOYAN_LIVE_LAUNCH_TOKEN"
LAUNCH_VALID_S = 60.0
_VENV_HINT = "__PYVENV_LAUNCHER__"


def interpreter() -> tuple[str, dict]:
    """(program, extra environment) that runs THIS Python environment as one process."""
    base = str(getattr(sys, "_base_executable", "") or "")
    if (sys.prefix != sys.base_prefix and base and Path(base).is_file()
            and os.path.normcase(os.path.abspath(base)) != os.path.normcase(os.path.abspath(sys.executable))):
        return base, {_VENV_HINT: sys.executable}
    return sys.executable, {}


def _creation_time(pid: int) -> float:
    # The runner is started as a script (sys.path[0] is scripts\): the project folder is put on
    # the path here, before anything else has (2026-12-07: the launch check failed on
    # "No module named 'app'" in the real run; the test child had added it itself).
    root = str(Path(__file__).resolve().parent.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    from app.bootstrap import procs

    return procs.creation_time(pid)


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def issue_launch(run_dir: Path) -> str:
    """A new one-time token for one child; its hash, the supervisor and the environment are
    written to the run folder. The token itself is only returned."""
    import secrets

    token = secrets.token_hex(32)
    data = {"token_sha256": _sha(token), "supervisor_pid": os.getpid(),
            "supervisor_created": _creation_time(os.getpid()), "issued_at": time.time(),
            "prefix": os.path.normcase(os.path.abspath(sys.prefix))}
    tmp = Path(run_dir) / (LAUNCH_FILE + ".tmp")
    tmp.write_text(json.dumps(data) + "\n", encoding="utf-8")
    os.replace(tmp, Path(run_dir) / LAUNCH_FILE)
    return token


def spawn_child(run_dir: Path, args: list, *, cwd=None, env=None) -> subprocess.Popen:
    """Start `python <args>` as the supervisor's direct child with a fresh launch token."""
    program, extra = interpreter()
    child_env = {k: v for k, v in dict(os.environ if env is None else env).items() if k != LAUNCH_TOKEN_ENV}
    child_env.update(extra)
    child_env[LAUNCH_TOKEN_ENV] = issue_launch(run_dir)
    return subprocess.Popen([program, *[str(a) for a in args]], cwd=cwd, env=child_env)


def check_launch(run_dir: Path, *, environ=None, ppid=None, now=None, creation_time=None,
                 prefix: str | None = None) -> str:
    """'' when this process was started by the supervisor of `run_dir` for this launch;
    otherwise why not. The token is taken out of the environment whatever the answer."""
    environ = os.environ if environ is None else environ
    token = str(environ.pop(LAUNCH_TOKEN_ENV, "") or "")
    environ.pop(_VENV_HINT, None)                 # read at start-up; not handed to anything we start
    if not token:
        return "no_launch_token"
    try:
        rec = json.loads((Path(run_dir) / LAUNCH_FILE).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return "no_launch_record"
    if not isinstance(rec, dict) or rec.get("token_sha256") != _sha(token):
        return "wrong_launch_token"
    age = (now or time.time)() - float(rec.get("issued_at") or 0)
    if age > LAUNCH_VALID_S or age < -5:
        return "launch_token_expired"
    sup_pid = int(rec.get("supervisor_pid") or 0)
    if not sup_pid or (ppid or os.getppid)() != sup_pid:
        return "parent_is_not_the_supervisor"
    born = (creation_time or _creation_time)(sup_pid)
    if not born or abs(born - float(rec.get("supervisor_created") or 0)) > 0.5:
        return "supervisor_process_changed"
    mine = os.path.normcase(os.path.abspath(sys.prefix if prefix is None else prefix))
    if mine != rec.get("prefix"):
        return "not_the_supervisors_python"
    marker = Path(run_dir) / f"launch.{rec['token_sha256'][:16]}.used"
    try:
        os.close(os.open(str(marker), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        return "launch_token_already_used"
    except OSError:
        return "launch_token_not_claimed"
    return ""


def write_report(run_dir: Path, report: dict) -> None:
    tmp = Path(run_dir) / (SUPERVISOR_FILE + ".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, Path(run_dir) / SUPERVISOR_FILE)


def install_console_handler(on_event) -> object:
    """The supervisor's own console handler: Ctrl+C / Break ask the child to stop (it got the
    same event); closing the window, logoff and shutdown end the child and clean up here."""
    import ctypes
    from ctypes import wintypes

    events = {0: ("ctrl_c", False), 1: ("ctrl_break", False), 2: ("console_closed", True),
              5: ("logoff", True), 6: ("shutdown", True)}

    def handler(event):
        what = events.get(int(event))
        if not what:
            return False
        try:
            on_event(*what)
        except Exception:  # noqa: BLE001
            pass
        return True

    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    cb = proto(handler)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(cb, True)
    return cb
