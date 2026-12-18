"""A Chrome window of a live test session's own, launched only when isolation is proven
(2026-11-30, after the passive window-open diagnostic).

What went wrong: a diagnostic script handed Chrome a RELATIVE --user-data-dir. Chrome did not
start a browser process of its own with it; the new window appeared in the owner's running
Chrome (default profile, started days before). The launcher it used (app/browser/job_window.
open_window) takes ANY new main window of the browser's program name as "the window it opened"
and pins it; the session then only wrote down whose window it was, and the check came at
cleanup - after the window had been opened, pinned and watched.

The rules here, every one checked BEFORE a process is started (fail closed, nothing retried,
never another browser, profile or configuration):

* the profile folder: given, absolute with a drive and a root, already canonical (no "." or
  ".." parts, no doubled or trailing separators, no forward slashes), not a network or device
  path, inside this run's folder, not under any of the browsers' own profile folders, not
  reached through a junction, symbolic link or other reparse point anywhere on its way, not
  used by any running browser process, and empty (made fresh for this one launch);
* the program: exactly one of the approved Chrome installs, a real file, not redirected;
* the working directory: the run folder, given explicitly;
* the page: about:blank or a page of the local test server (http://127.0.0.1:<port>/...).

After the start, a window is the session's only when its process is the very process this
launch started (same pid AND creation time), with the approved program, the browser's main
process (no --type=), and this launch's absolute profile on its command line. A window of a
process that existed before the launch means Chrome handed the launch to an existing browser:
an isolation failure, the window is NOT the session's and is never touched. Only after that
proof is the window made the one the runtime works in (pinned).

Everything that talks to Windows goes through a `System` object, so every rule is tested
offline with fake processes and windows (tests/unit/test_isolated_browser_launch.py).
"""

from __future__ import annotations

import ntpath
import os
import subprocess
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

START_TOLERANCE_S = 1.0           # process-table clock vs time.time()
SAME_START_S = 0.001              # one process: same pid and the same creation time
LAUNCH_TIMEOUT_S = 15.0
POLL_S = 0.25
PROCESS_READ_S = 2.0              # how long the launched process may take to become readable
FILE_ATTRIBUTE_REPARSE_POINT = 0x400

CHROME_NAME = "chrome.exe"


class IsolationError(Exception):
    """The launch cannot be proven isolated. `reason` is a short code, never a path."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(reason if not detail else f"{reason}:{detail}")
        self.reason = reason
        self.detail = detail


# ---------------------------------------------------------------------------------------------
# What talks to Windows (replaced by fakes in the offline tests)
# ---------------------------------------------------------------------------------------------

def approved_executables(env=None) -> list[str]:
    """The Chrome installs a test window may be started from (machine-wide or per-user)."""
    env = os.environ if env is None else env
    out = []
    for var, sub in (("ProgramFiles", r"Google\Chrome\Application\chrome.exe"),
                     ("ProgramFiles(x86)", r"Google\Chrome\Application\chrome.exe"),
                     ("LOCALAPPDATA", r"Google\Chrome\Application\chrome.exe")):
        base = env.get(var)
        if base:
            out.append(ntpath.join(base, sub))
    return out


def owner_profile_roots(env=None) -> list[str]:
    """The browsers' own profile folders (where the owner's profiles live)."""
    env = os.environ if env is None else env
    local = env.get("LOCALAPPDATA") or ""
    roaming = env.get("APPDATA") or ""
    out = []
    if local:
        for sub in (r"Google\Chrome\User Data", r"Google\Chrome Beta\User Data", r"Google\Chrome Dev\User Data",
                    r"Google\Chrome SxS\User Data", r"Chromium\User Data", r"Microsoft\Edge\User Data",
                    r"Microsoft\Edge Beta\User Data", r"Microsoft\Edge Dev\User Data",
                    r"BraveSoftware\Brave-Browser\User Data", r"Vivaldi\User Data"):
            out.append(ntpath.join(local, sub))
    if roaming:
        out.append(ntpath.join(roaming, r"Opera Software"))
    return out


class System:
    """The real machine. Every method is read-only except `make_folder` and `start`."""

    def exists(self, p: str) -> bool:
        return os.path.lexists(p)

    def is_dir(self, p: str) -> bool:
        return os.path.isdir(p)

    def is_file(self, p: str) -> bool:
        return os.path.isfile(p)

    def list_dir(self, p: str) -> list[str]:
        return os.listdir(p)

    def is_reparse_point(self, p: str) -> bool:
        try:
            st = os.lstat(p)
        except OSError:
            return False
        return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT) or os.path.islink(p)

    def realpath(self, p: str) -> str:
        return os.path.realpath(p)

    def make_folder(self, p: str) -> None:
        os.makedirs(os.path.dirname(p), exist_ok=True)     # the run's profile root
        os.mkdir(p)                       # the profile itself: never over an existing one

    def owner_profile_roots(self) -> list[str]:
        return owner_profile_roots()

    def approved_executables(self) -> list[str]:
        return approved_executables()

    def browser_processes(self) -> dict[int, dict]:
        """pid -> {started, image, command_line} for every process named chrome.exe."""
        from app.bootstrap import procs

        out = {}
        for pid, (_ppid, name) in procs.snapshot().items():
            if str(name).lower() == CHROME_NAME:
                out[int(pid)] = self.process(int(pid))
        return out

    def process(self, pid: int) -> dict:
        from app.bootstrap import procs

        started = procs.creation_time(int(pid)) if pid > 0 else 0.0
        if not started:
            return {"exists": False}
        return {"exists": True, "pid": int(pid), "started": started, "image": procs.image_path(int(pid)),
                "command_line": procs.command_line(int(pid))}

    def main_windows(self) -> set[str]:
        """Main windows of chrome.exe (not its short-lived helper windows)."""
        from app.browser import system_browser_discovery as disc
        from app.desktop.drivers import windows_uia as wd

        return {str(w["window_handle"]) for w in wd.list_windows(max_windows=400)
                if str(w.get("process_name") or "").lower() == CHROME_NAME and disc.is_main_window(w)}

    def window_identity(self, handle: str) -> dict:
        from tests.integration import live_session_guard as guard

        return guard.window_identity(handle)

    def start(self, args: list[str], cwd: str):
        return subprocess.Popen(args, cwd=cwd, close_fds=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def check_read(self, where: str) -> None:
        from app.runtime import input_gate

        input_gate.check_read(where)

    def pin(self, handle: str) -> None:
        from app.browser import runtime_router

        runtime_router.work_in_window(handle, pinned=True)

    def record_launch(self, entry: dict) -> None:
        # The session's bookkeeping (Session._our_launches) reads the module's list of launches.
        from app.browser import job_window

        job_window.LAUNCHES.append(dict(entry))
        del job_window.LAUNCHES[:-200]

    def now(self) -> float:
        return time.time()

    def sleep(self, s: float) -> None:
        time.sleep(s)


# ---------------------------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------------------------

def _key(p: str) -> str:
    return ntpath.normcase(ntpath.normpath(str(p)))


def _under(child: str, parent: str) -> bool:
    c, p = _key(child), _key(parent)
    return c == p or c.startswith(p.rstrip("\\") + "\\")


def _absolute_canonical(p: str, what: str) -> str:
    """The path as given, refused unless it is already absolute and canonical. Never resolved
    against a working directory: a relative path is the defect this module exists for."""
    s = str(p or "")
    if not s.strip():
        raise IsolationError(f"empty_{what}_path")
    if s.startswith("\\\\") or s.startswith("//"):
        raise IsolationError(f"{what}_on_a_network_or_device_path")
    if s != s.strip() or any(ch in s for ch in '"\x00\r\n\t*?<>|'):
        raise IsolationError(f"{what}_path_malformed")
    parts = s.replace("/", "\\").split("\\")
    if any(x in (".", "..") for x in parts):
        raise IsolationError(f"{what}_path_traversal")
    drive, rest = ntpath.splitdrive(s)
    if len(drive) != 2 or not drive[0].isalpha() or drive[1] != ":" or not rest.startswith("\\"):
        raise IsolationError(f"relative_{what}_path")
    if "/" in s or ntpath.normpath(s) != s or s.endswith("\\") or ":" in rest:
        raise IsolationError(f"{what}_path_not_canonical")
    return s


def _no_redirect_on_the_way(path: str, sys_: System, what: str) -> None:
    """No junction, symbolic link or other reparse point on the way to `path` (each part that
    exists), and the nearest existing folder is where it says it is."""
    drive, rest = ntpath.splitdrive(path)
    cur = drive + "\\"
    nearest = cur
    for part in [x for x in rest.split("\\") if x]:
        cur = ntpath.join(cur, part)
        if not sys_.exists(cur):
            break
        if sys_.is_reparse_point(cur):
            raise IsolationError(f"{what}_path_redirected")
        nearest = cur
    if _key(sys_.realpath(nearest)) != _key(nearest):
        raise IsolationError(f"{what}_path_redirected")


@dataclass
class LaunchPlan:
    exe: str
    profile: str
    run_dir: str
    url: str
    args: list[str] = field(default_factory=list)


def check_url(url: str) -> str:
    from urllib.parse import urlsplit

    u = str(url or "about:blank")
    if u == "about:blank":
        return u
    parts = urlsplit(u)
    if parts.scheme != "http" or parts.hostname != "127.0.0.1" or parts.username or parts.password:
        raise IsolationError("page_not_local")
    try:
        port = parts.port
    except ValueError:
        raise IsolationError("page_not_local") from None
    if not port or parts.netloc != f"127.0.0.1:{port}":
        raise IsolationError("page_not_local")
    return u


def check_executable(exe: str, sys_: System) -> str:
    e = _absolute_canonical(exe, "executable")
    if ntpath.basename(e).lower() != CHROME_NAME:
        raise IsolationError("wrong_browser_executable")
    if _key(e) not in {_key(x) for x in sys_.approved_executables()}:
        raise IsolationError("wrong_browser_executable")
    _no_redirect_on_the_way(e, sys_, "executable")
    if not sys_.is_file(e):
        raise IsolationError("browser_executable_missing")
    return e


def check_profile(profile: str, run_dir: str, sys_: System, *, in_use: Optional[dict] = None) -> str:
    """The profile folder for ONE launch, or IsolationError. `in_use`: the running browser
    processes (pid -> identity), read when not given."""
    p = _absolute_canonical(profile, "profile")
    r = _absolute_canonical(run_dir, "run_folder")
    for root in sys_.owner_profile_roots():
        if root and (_under(p, root) or _under(root, p) or _under(r, root)):
            raise IsolationError("owner_browser_profile")
    if _key(p) == _key(r) or not _under(p, r):
        raise IsolationError("profile_outside_the_run_folder")
    _no_redirect_on_the_way(r, sys_, "run_folder")
    _no_redirect_on_the_way(p, sys_, "profile")
    if sys_.exists(p):
        if not sys_.is_dir(p):
            raise IsolationError("profile_not_a_folder")
        if sys_.list_dir(p):
            raise IsolationError("profile_not_fresh")
    from tests.integration import live_session_guard as guard

    for _pid, ident in (sys_.browser_processes() if in_use is None else in_use).items():
        used = guard.profile_in(str((ident or {}).get("command_line") or ""))
        # A running browser on this folder, or on one inside or around it. A relative profile
        # of another process cannot be placed; it is not taken as a match (it is not ours).
        if used and guard._absolute(used) and (_under(used, p) or _under(p, used)):
            raise IsolationError("profile_in_use")
    return p


def plan(profile: str, *, run_dir: str, exe: str, url: str = "about:blank",
         sys_: Optional[System] = None) -> LaunchPlan:
    """Every check before a launch. Raises IsolationError; starts nothing."""
    sys_ = sys_ or System()
    e = check_executable(exe, sys_)
    u = check_url(url)
    # The running browsers are read last, only once every path rule has passed.
    p = check_profile(profile, run_dir, sys_)
    args = [e, f"--user-data-dir={p}", "--no-first-run", "--no-default-browser-check", "--new-window", u]
    return LaunchPlan(exe=e, profile=p, run_dir=_absolute_canonical(run_dir, "run_folder"), url=u, args=args)


def next_profile(root: str, sys_: Optional[System] = None) -> str:
    """A profile folder not used before: <root>\\wNNN, the first that does not exist."""
    sys_ = sys_ or System()
    r = _absolute_canonical(root, "profile")
    for n in range(1, 1000):
        cand = ntpath.join(r, f"w{n:03d}")
        if not sys_.exists(cand):
            return cand
    raise IsolationError("no_fresh_profile_left")


# ---------------------------------------------------------------------------------------------
# Whose window is it
# ---------------------------------------------------------------------------------------------

def classify(ident: dict, *, launched: dict, profile: str, exe: str, launched_at: float,
             existing: Optional[dict] = None) -> str:
    """'ours' only when the window's process is this launch's very process, as planned.
    `launched`: {pid, started} of the process this launch started. `existing`: pid -> started
    of the browser processes that ran before the launch."""
    from tests.integration import live_session_guard as guard

    if not ident or not ident.get("exists"):
        return "window_gone"
    pid, started = int(ident.get("pid") or 0), float(ident.get("started") or 0.0)
    image, cmd = str(ident.get("image") or ""), str(ident.get("command_line") or "")
    if not pid or not started or not image or not cmd:
        return "ownership_unverifiable"
    old = (existing or {}).get(pid)
    if (old is not None and abs(float(old) - started) <= SAME_START_S) or started < launched_at - START_TOLERANCE_S:
        return "existing_process"
    if pid == int(launched.get("pid") or 0) and abs(started - float(launched.get("started") or 0.0)) > SAME_START_S:
        return "pid_reused_by_another_process"
    if pid != int(launched.get("pid") or 0) or not launched.get("started"):
        return "other_process"
    if _key(image) != _key(exe):
        return "wrong_executable"
    if "--type=" in cmd:
        return "not_the_browser_main_process"
    used = guard.profile_in(cmd)
    if not used or not ntpath.isabs(used) or _key(used) != _key(profile):
        return "other_profile"
    return "ours"


def proof_of(handle: str, ident: dict, *, profile: str, exe: str, launched_at: float) -> dict:
    """What the session keeps about a window proven its own, and re-checks before every step."""
    return {"verified": True, "handle": str(handle), "pid": int(ident["pid"]), "started": float(ident["started"]),
            "image": str(ident["image"]), "exe": str(exe), "profile": str(profile), "launched_at": float(launched_at)}


def still_ours(proof: Optional[dict], ident: dict) -> tuple[bool, str]:
    """Is the window the very one proven at launch? (pid, creation time, program, profile)"""
    if not proof or not proof.get("verified"):
        return False, "not_proven_isolated"
    why = classify(ident, launched={"pid": proof.get("pid"), "started": proof.get("started")},
                   profile=str(proof.get("profile") or ""), exe=str(proof.get("exe") or proof.get("image") or ""),
                   launched_at=float(proof.get("launched_at") or 0.0))
    return why == "ours", why


# ---------------------------------------------------------------------------------------------
# The launch
# ---------------------------------------------------------------------------------------------

def open_window(profile: str, *, url: str, run_dir: str, exe: str = "", owners=(),
                timeout_s: float = LAUNCH_TIMEOUT_S, should_stop: Callable[[], bool] = lambda: False,
                sys_: Optional[System] = None) -> dict:
    """ONE isolated window, or a refusal. Never retried, never another configuration.

    {ok: True, handle, profile, url, proof, pid} - or {ok: False, reason, stage, launched?,
    own_windows: [...] (windows proven this launch's own, for the caller to close),
    foreign_windows: n (new windows that are not this launch's; never touched)}."""
    sys_ = sys_ or System()
    exe = exe or next((x for x in sys_.approved_executables() if sys_.is_file(x)), "")
    try:
        lp = plan(profile, run_dir=run_dir, exe=exe, url=url, sys_=sys_)
    except IsolationError as err:
        return {"ok": False, "reason": err.reason, "stage": "before_launch", "own_windows": [], "foreign_windows": 0}
    sys_.check_read("launch_window")
    try:
        sys_.make_folder(lp.profile)
        # Again after making it: nothing redirected or filled in between.
        check_profile(lp.profile, lp.run_dir, sys_)
    except IsolationError as err:
        return {"ok": False, "reason": err.reason, "stage": "before_launch", "own_windows": [], "foreign_windows": 0}
    except OSError:
        return {"ok": False, "reason": "profile_could_not_be_made", "stage": "before_launch",
                "own_windows": [], "foreign_windows": 0}
    owners = {str(o) for o in owners or ()}
    before_windows = set(sys_.main_windows()) | owners
    existing = {pid: float(i.get("started") or 0.0) for pid, i in sys_.browser_processes().items() if i.get("exists")}
    sys_.check_read("launch_window")            # again: the reads above took time
    launched_at = sys_.now()
    try:
        proc = sys_.start(lp.args, lp.run_dir)
    except OSError:
        return {"ok": False, "reason": "browser_failed_to_start", "stage": "launch", "own_windows": [],
                "foreign_windows": 0}
    pid = int(getattr(proc, "pid", 0) or 0)
    entry = {"pid": pid, "at": launched_at, "profile_dir": lp.profile, "exe": lp.exe, "started": 0.0,
             "isolated": True}
    sys_.record_launch(entry)
    out = {"ok": False, "stage": "after_launch", "launched": {"pid": pid}, "profile": lp.profile,
           "own_windows": [], "foreign_windows": 0}

    # 1. The started process itself, as planned.
    launched: dict = {}
    end = launched_at + PROCESS_READ_S
    while True:
        ident = sys_.process(pid)
        if ident.get("exists"):
            launched = ident
            break
        if sys_.now() >= end or (hasattr(proc, "poll") and proc.poll() is not None):
            break
        sys_.sleep(POLL_S)
    seen_foreign: set[str] = set()

    def foreign_now() -> int:
        for h in set(sys_.main_windows()) - before_windows:
            if h in seen_foreign:
                continue
            why = classify(sys_.window_identity(h), launched=launched or {"pid": pid}, profile=lp.profile,
                           exe=lp.exe, launched_at=launched_at, existing=existing)
            if why != "ours":
                seen_foreign.add(h)
        return len(seen_foreign)

    if not launched:
        out.update(reason="launch_handed_to_existing_process" if foreign_now() else "browser_exited_without_a_window",
                   foreign_windows=len(seen_foreign))
        return out
    lw = classify({**launched, "exists": True}, launched=launched, profile=lp.profile, exe=lp.exe,
                  launched_at=launched_at, existing=existing)
    if lw != "ours":
        out.update(reason=f"launched_process_not_as_planned:{lw}", foreign_windows=foreign_now())
        return out
    entry["started"] = float(launched["started"])
    out["launched"] = {"pid": pid, "started": float(launched["started"])}

    # 2. Its window: proven by the window's own process, never by title, URL or place.
    deadline = launched_at + float(timeout_s)
    mine: list[str] = []
    while sys_.now() < deadline:
        if should_stop():
            out.update(reason="interrupted", foreign_windows=len(seen_foreign), own_windows=mine)
            return out
        mine = []
        for h in sorted(set(sys_.main_windows()) - before_windows):
            if h in seen_foreign:
                continue
            why = classify(sys_.window_identity(h), launched=launched, profile=lp.profile, exe=lp.exe,
                           launched_at=launched_at, existing=existing)
            if why == "ours":
                mine.append(h)
            elif why != "window_gone":
                seen_foreign.add(h)
        if mine:
            break
        alive = sys_.process(pid)
        if not alive.get("exists") or abs(float(alive.get("started") or 0) - float(launched["started"])) > SAME_START_S:
            out.update(reason="launch_handed_to_existing_process" if seen_foreign else "browser_exited_without_a_window",
                       foreign_windows=len(seen_foreign))
            return out
        sys_.sleep(POLL_S)
    out["foreign_windows"] = len(seen_foreign)
    if not mine:
        out["reason"] = "launch_handed_to_existing_process" if seen_foreign else "window_did_not_open"
        return out
    if len(mine) > 1:
        out.update(reason="ambiguous_own_windows", own_windows=mine)
        return out
    handle = mine[0]
    ident = sys_.window_identity(handle)
    if classify(ident, launched=launched, profile=lp.profile, exe=lp.exe, launched_at=launched_at,
                existing=existing) != "ours":
        out.update(reason="ownership_changed_before_use")
        return out
    if should_stop():
        out.update(reason="interrupted", own_windows=mine)
        return out
    proof = proof_of(handle, ident, profile=lp.profile, exe=lp.exe, launched_at=launched_at)
    # Only now, and only this window, becomes the one the runtime works in.
    sys_.check_read("set_window_in_use")
    sys_.pin(handle)
    return {"ok": True, "handle": handle, "profile": lp.profile, "url": lp.url, "proof": proof, "pid": pid,
            "launched": out["launched"], "foreign_windows": len(seen_foreign)}
