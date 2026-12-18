"""The isolated test-window launch (tests/integration/isolated_browser), offline (2026-11-30).

A passive diagnostic handed Chrome a RELATIVE --user-data-dir; the window opened in the owner's
running Chrome and the launcher took it as its own. Every case here runs on a fake machine
(fake files, processes and windows): no browser is started, no window is opened, no real
process or window is looked at. `subprocess.Popen` and job_window.open_window are replaced by
traps for the whole module, so a launch that slipped through would fail the test instead of
opening a window.
"""

from __future__ import annotations

import ntpath
import subprocess

import pytest

from tests.integration import isolated_browser as iso
from tests.integration import live_session_guard as guard

EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
RUN = r"C:\xy_tests\runtime\gui_runs\run1"
OWNER_ROOT = r"C:\Users\owner\AppData\Local\Google\Chrome\User Data"
URL = "http://127.0.0.1:4004/page/x"
OWNER_PID, OWNER_START = 100, 1_000.0          # the owner's Chrome, started long before


@pytest.fixture(autouse=True)
def _no_real_launch(monkeypatch):
    from app.browser import job_window

    def trap(*a, **k):
        raise AssertionError("a real browser launch was attempted")

    monkeypatch.setattr(subprocess, "Popen", trap)
    monkeypatch.setattr(job_window, "open_window", trap)


class _Proc:
    def __init__(self, pid, fake):
        self.pid, self.fake = pid, fake

    def poll(self):
        return None if self.pid in self.fake.procs else 0


class Fake(iso.System):
    """A machine where nothing is real. `on_start(fake, pid, args)` decides what a launch does;
    `later` holds (time, fn) events that happen while the launcher waits."""

    def __init__(self, *, on_start=None, existing_dirs=(), reparse=(), realpaths=None, files=(EXE,),
                 approved=(EXE,), owner_roots=(OWNER_ROOT,), owner_running=True):
        self.t = 50_000.0
        self.dirs = {ntpath.normcase(d): [] for d in existing_dirs}
        self.files = {ntpath.normcase(f) for f in files}
        self.reparse = {ntpath.normcase(r) for r in reparse}
        self.realpaths = {ntpath.normcase(k): v for k, v in (realpaths or {}).items()}
        self.approved, self.owner_roots = list(approved), list(owner_roots)
        self.procs: dict[int, dict] = {}
        self.windows: dict[str, int] = {}
        if owner_running:
            self.procs[OWNER_PID] = {"exists": True, "pid": OWNER_PID, "started": OWNER_START, "image": EXE,
                                     "command_line": f'"{EXE}"'}
            self.windows["111"] = OWNER_PID
        self.on_start = on_start
        self.later: list = []
        self.started_calls: list = []
        self.pinned: list = []
        self.launch_records: list = []
        self.made: list = []
        self.read_checks = 0
        self.next_pid = 500

    # files
    def exists(self, p):
        k = ntpath.normcase(p)
        inside = k.rstrip("\\") + "\\"
        return k in self.dirs or k in self.files or any(x.startswith(inside) for x in (*self.dirs, *self.files))

    def is_dir(self, p):
        return ntpath.normcase(p) in self.dirs

    def is_file(self, p):
        return ntpath.normcase(p) in self.files

    def list_dir(self, p):
        return list(self.dirs.get(ntpath.normcase(p), []))

    def is_reparse_point(self, p):
        return ntpath.normcase(p) in self.reparse

    def realpath(self, p):
        return self.realpaths.get(ntpath.normcase(p), p)

    def make_folder(self, p):
        if self.exists(p):
            raise FileExistsError(p)
        self.dirs[ntpath.normcase(p)] = []
        self.made.append(p)

    def owner_profile_roots(self):
        return list(self.owner_roots)

    def approved_executables(self):
        return list(self.approved)

    # processes and windows
    def browser_processes(self):
        return {pid: dict(i) for pid, i in self.procs.items() if i.get("exists")}

    def process(self, pid):
        return dict(self.procs.get(int(pid), {"exists": False}))

    def main_windows(self):
        return set(self.windows)

    def window_identity(self, handle):
        pid = self.windows.get(str(handle))
        if pid is None:
            return {"exists": False}
        return dict(self.procs.get(pid, {"exists": False}))

    def start(self, args, cwd):
        self.started_calls.append((list(args), cwd))
        pid = self.next_pid
        self.next_pid += 1
        if self.on_start:
            self.on_start(self, pid, args)
        return _Proc(pid, self)

    def check_read(self, where):
        self.read_checks += 1

    def pin(self, handle):
        self.pinned.append(str(handle))

    def record_launch(self, entry):
        self.launch_records.append(entry)

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s
        for at, fn in list(self.later):
            if self.t >= at:
                self.later.remove((at, fn))
                fn(self)

    # helpers
    def add_process(self, pid, *, started=None, image=EXE, cmd=None, profile=None):
        prof = profile if profile is not None else ""
        self.procs[pid] = {"exists": True, "pid": pid, "started": self.t + 0.05 if started is None else started,
                           "image": image,
                           "command_line": cmd if cmd is not None else
                           f'"{image}" --user-data-dir={prof} --no-first-run --new-window {URL}'}


def profile(n=1):
    return ntpath.join(RUN, "chrome_profiles", f"w{n:03d}")


def isolated_start(window="900"):
    """A launch that starts a fresh browser process running this launch's profile, with one window."""
    def on_start(fake, pid, args):
        prof = args[1].split("=", 1)[1]
        fake.add_process(pid, profile=prof)
        fake.windows[window] = pid
    return on_start


def launch(fake, prof=None, **kw):
    kw.setdefault("url", URL)
    kw.setdefault("run_dir", RUN)
    kw.setdefault("exe", EXE)
    kw.setdefault("owners", {"111"})
    return iso.open_window(profile() if prof is None else prof, sys_=fake, timeout_s=kw.pop("timeout_s", 3.0), **kw)


# ---- 1-7: the profile path, checked before anything starts ----------------------------------------
def test_1_an_absolute_fresh_profile_inside_the_run_folder_is_launched_and_proven():
    fake = Fake(on_start=isolated_start())
    res = launch(fake)
    assert res["ok"] and res["handle"] == "900" and fake.pinned == ["900"]
    assert len(fake.started_calls) == 1
    args, cwd = fake.started_calls[0]
    assert args[0] == EXE and args[1] == f"--user-data-dir={profile()}" and cwd == RUN
    assert args[-2:] == ["--new-window", URL]
    p = res["proof"]
    assert p["verified"] and p["pid"] == 500 and p["profile"] == profile() and p["image"] == EXE
    assert fake.launch_records[0]["started"] == fake.procs[500]["started"]


def test_the_exact_defect_of_2026_11_30_is_refused_before_any_process_exists():
    # The diagnostic's own call: a relative profile under a relative run folder, the owner's
    # Chrome running. Refused with no folder made, no process started and nothing pinned.
    fake = Fake(on_start=isolated_start())
    rel_run = r"runtime\passive_window_open_diagnostic\20261130_172543"
    res = iso.open_window(rel_run + r"\chrome_profile", url="http://127.0.0.1:52000/diag", run_dir=rel_run,
                          exe=EXE, owners={"111"}, sys_=fake)
    assert not res["ok"] and res["reason"] == "relative_profile_path" and res["stage"] == "before_launch"
    assert fake.started_calls == [] and fake.made == [] and fake.pinned == [] and fake.read_checks == 0
    # The real machine object takes the same path to the same refusal: no process table is
    # read, no window is listed, nothing is made.
    real = iso.System()
    looked = []
    real.browser_processes = lambda: looked.append("processes") or {}
    real.main_windows = lambda: looked.append("windows") or set()
    real.make_folder = lambda p: looked.append("make")
    real.approved_executables = lambda: [EXE]
    real.is_file = lambda p: True
    res = iso.open_window(rel_run + r"\chrome_profile", url=URL, run_dir=rel_run, exe=EXE, sys_=real)
    assert not res["ok"] and res["reason"] == "relative_profile_path" and looked == []


@pytest.mark.parametrize("prof, reason", [
    (r"runtime\x\chrome_profile", "relative_profile_path"),
    (r"C:runtime\x\chrome_profile", "relative_profile_path"),
    (r"\runtime\x\chrome_profile", "relative_profile_path"),
    ("", "empty_profile_path"),
    ("   ", "empty_profile_path"),
    (RUN + r"\chrome_profiles\..\..\elsewhere", "profile_path_traversal"),
    (RUN + r"\.\chrome_profiles\w001", "profile_path_traversal"),
    (RUN + "/chrome_profiles/w001", "profile_path_not_canonical"),
    (RUN + r"\chrome_profiles\\w001", "profile_path_not_canonical"),
    (RUN + "\\chrome_profiles\\w001\\", "profile_path_not_canonical"),
    (r"\\server\share\profile", "profile_on_a_network_or_device_path"),
    (r"\\?\C:\x\profile", "profile_on_a_network_or_device_path"),
    (RUN + r'\chrome"profile', "profile_path_malformed"),
    (r"C:\elsewhere\profile", "profile_outside_the_run_folder"),
    (RUN, "profile_outside_the_run_folder"),
])
def test_2_to_4_unsafe_profile_paths_are_refused_before_launch(prof, reason):
    fake = Fake(on_start=isolated_start())
    res = launch(fake, prof)
    assert not res["ok"] and res["reason"] == reason and fake.started_calls == [] and fake.pinned == []


def test_5_a_junction_or_link_on_the_way_is_refused():
    for reparse in (RUN, ntpath.dirname(RUN)):
        fake = Fake(on_start=isolated_start(), existing_dirs=[r"C:\xy_tests", r"C:\xy_tests\runtime",
                                                             ntpath.dirname(RUN), RUN], reparse=[reparse])
        res = launch(fake)
        assert not res["ok"] and res["reason"].endswith("_path_redirected") and fake.started_calls == []
    # A folder that is elsewhere than it says (subst drive, 8.3 alias, mount) - realpath differs.
    fake = Fake(on_start=isolated_start(), existing_dirs=[r"C:\xy_tests", r"C:\xy_tests\runtime",
                                                         ntpath.dirname(RUN), RUN],
                realpaths={RUN: r"D:\somewhere\else"})
    res = launch(fake)
    assert not res["ok"] and res["reason"] == "run_folder_path_redirected" and fake.started_calls == []


def test_5_a_real_junction_is_seen_by_the_real_machine_object(tmp_path):
    import _winapi

    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "run"
    _winapi.CreateJunction(str(target), str(link))
    real = iso.System()
    assert real.is_reparse_point(str(link)) and not real.is_reparse_point(str(target))
    with pytest.raises(iso.IsolationError) as err:
        iso.check_profile(str(link / "chrome_profiles" / "w001"), str(link), real, in_use={})
    assert err.value.reason == "run_folder_path_redirected"
    # The same rules on the real folder itself pass (nothing is started here).
    assert iso.check_profile(str(target / "p" / "w001"), str(target), real, in_use={})


@pytest.mark.parametrize("prof", [OWNER_ROOT + r"\Default", OWNER_ROOT,
                                  r"C:\Users\owner\AppData\Local\Microsoft\Edge\User Data\Profile 1"])
def test_6_the_owners_browser_profiles_are_refused(prof):
    owner_roots = (OWNER_ROOT, r"C:\Users\owner\AppData\Local\Microsoft\Edge\User Data")
    fake = Fake(on_start=isolated_start(), owner_roots=owner_roots)
    res = launch(fake, prof, run_dir=ntpath.dirname(prof))
    assert not res["ok"] and res["reason"] == "owner_browser_profile" and fake.started_calls == []
    # A run folder inside the browser's own profile folder is refused too.
    fake = Fake(on_start=isolated_start())
    res = launch(fake, OWNER_ROOT + r"\xy\w001", run_dir=OWNER_ROOT + r"\xy")
    assert res["reason"] == "owner_browser_profile"


def test_the_default_owner_roots_name_every_installed_browsers_profile_folder():
    roots = iso.owner_profile_roots({"LOCALAPPDATA": r"C:\U\AppData\Local", "APPDATA": r"C:\U\AppData\Roaming"})
    assert r"C:\U\AppData\Local\Google\Chrome\User Data" in roots
    assert r"C:\U\AppData\Local\Microsoft\Edge\User Data" in roots


def test_7_a_profile_already_in_use_or_not_fresh_is_refused():
    fake = Fake(on_start=isolated_start())
    fake.add_process(300, started=10.0, profile=profile())
    res = launch(fake)
    assert not res["ok"] and res["reason"] == "profile_in_use" and fake.started_calls == []
    fake = Fake(on_start=isolated_start(), existing_dirs=[profile()])
    fake.dirs[ntpath.normcase(profile())] = ["Local State"]
    res = launch(fake)
    assert res["reason"] == "profile_not_fresh" and fake.started_calls == []
    fake = Fake(on_start=isolated_start(), files=(EXE, profile()))
    assert launch(fake)["reason"] == "profile_not_a_folder"


def test_an_empty_folder_made_before_is_still_fresh_but_never_made_over():
    fake = Fake(on_start=isolated_start(), existing_dirs=[profile()])
    res = launch(fake)
    assert not res["ok"] and res["reason"] == "profile_could_not_be_made" and fake.started_calls == []


# ---- 8-15: whose window it is ---------------------------------------------------------------------
def test_8_chrome_handing_the_launch_to_the_running_browser_is_an_isolation_failure():
    def handed_over(fake, pid, args):
        # The launched process ends at once; the new window belongs to the owner's process.
        fake.windows["777"] = OWNER_PID

    fake = Fake(on_start=handed_over)
    res = launch(fake)
    assert not res["ok"] and res["reason"] == "launch_handed_to_existing_process"
    assert res["foreign_windows"] == 1 and res["own_windows"] == [] and fake.pinned == []
    assert len(fake.started_calls) == 1                         # never retried


def test_8_a_handover_with_the_launched_process_still_alive_is_also_refused():
    def alive_but_handed(fake, pid, args):
        fake.add_process(pid, profile=args[1].split("=", 1)[1])
        fake.windows["777"] = OWNER_PID

    fake = Fake(on_start=alive_but_handed)
    res = launch(fake, timeout_s=2.0)
    assert not res["ok"] and res["reason"] == "launch_handed_to_existing_process" and fake.pinned == []


def test_9_and_14_a_new_isolated_process_window_is_ours():
    fake = Fake(on_start=isolated_start())
    res = launch(fake)
    ident = fake.window_identity("900")
    assert iso.classify(ident, launched=res["launched"], profile=profile(), exe=EXE,
                        launched_at=res["proof"]["launched_at"]) == "ours"
    assert iso.still_ours(res["proof"], ident) == (True, "ours")


def test_10_a_reused_pid_with_another_start_time_is_not_ours():
    fake = Fake(on_start=isolated_start())
    res = launch(fake)
    fake.procs[500]["started"] += 30.0                           # the pid now names another process
    ok, why = iso.still_ours(res["proof"], fake.window_identity("900"))
    assert not ok and why == "pid_reused_by_another_process"


def test_11_the_wrong_program_is_refused_before_and_after_launch():
    fake = Fake(on_start=isolated_start(), files=(EXE, r"C:\x\msedge.exe", r"C:\x\chrome.exe"))
    assert launch(fake, exe=r"C:\x\msedge.exe")["reason"] == "wrong_browser_executable"
    assert launch(fake, exe=r"C:\x\chrome.exe")["reason"] == "wrong_browser_executable"   # not approved
    assert launch(Fake(files=()))["reason"] == "browser_executable_missing"
    assert launch(Fake(on_start=isolated_start(), reparse=[r"C:\Program Files\Google"]))["reason"] == \
        "executable_path_redirected"
    assert fake.started_calls == []

    def other_image(fake, pid, args):
        fake.add_process(pid, image=r"C:\x\other\chrome.exe", profile=args[1].split("=", 1)[1])
        fake.windows["900"] = pid

    fake = Fake(on_start=other_image)
    res = launch(fake)
    assert not res["ok"] and res["reason"] == "launched_process_not_as_planned:wrong_executable"
    assert fake.pinned == []


def test_12_a_command_line_with_another_profile_is_refused():
    def other_profile(fake, pid, args):
        fake.add_process(pid, profile=RUN + r"\chrome_profiles\w999")
        fake.windows["900"] = pid

    fake = Fake(on_start=other_profile)
    res = launch(fake)
    assert not res["ok"] and res["reason"] == "launched_process_not_as_planned:other_profile" and fake.pinned == []

    def relative_on_its_line(fake, pid, args):
        fake.add_process(pid, cmd=f'"{EXE}" --user-data-dir=chrome_profile')
        fake.windows["900"] = pid

    res = launch(Fake(on_start=relative_on_its_line))
    assert res["reason"] == "launched_process_not_as_planned:other_profile"


def test_13_a_window_of_the_owners_chrome_is_never_ours():
    fake = Fake()
    ident = fake.window_identity("111")
    assert iso.classify(ident, launched={"pid": 500, "started": fake.t}, profile=profile(), exe=EXE,
                        launched_at=fake.t, existing={OWNER_PID: OWNER_START}) == "existing_process"
    # Even with no process list: a process older than the launch is an existing one.
    assert iso.classify(ident, launched={"pid": OWNER_PID, "started": OWNER_START}, profile=profile(), exe=EXE,
                        launched_at=fake.t) == "existing_process"
    assert not iso.still_ours({"verified": True, "pid": OWNER_PID, "started": OWNER_START, "exe": EXE,
                               "profile": profile(), "launched_at": fake.t}, ident)[0]


def test_15_a_window_whose_owner_cannot_be_read_is_not_ours():
    def unreadable(fake, pid, args):
        fake.add_process(pid, profile=args[1].split("=", 1)[1])
        fake.windows["900"] = 600
        fake.procs[600] = {"exists": True, "pid": 600, "started": fake.t + 0.1, "image": EXE, "command_line": ""}

    fake = Fake(on_start=unreadable)
    res = launch(fake, timeout_s=2.0)
    assert not res["ok"] and fake.pinned == [] and res["own_windows"] == []
    assert iso.classify(fake.window_identity("900"), launched={"pid": 600, "started": fake.t}, profile=profile(),
                        exe=EXE, launched_at=fake.t) == "ownership_unverifiable"
    assert iso.still_ours(None, fake.window_identity("900")) == (False, "not_proven_isolated")


def test_two_windows_of_our_own_process_are_ambiguous_and_both_kept_for_cleanup():
    def two(fake, pid, args):
        fake.add_process(pid, profile=args[1].split("=", 1)[1])
        fake.windows["900"] = pid
        fake.windows["901"] = pid

    fake = Fake(on_start=two)
    res = launch(fake)
    assert not res["ok"] and res["reason"] == "ambiguous_own_windows" and res["own_windows"] == ["900", "901"]
    assert fake.pinned == []


# ---- 16-18: failures, late windows, interruption ----------------------------------------------------
def test_16_a_failed_start_is_said_and_never_retried():
    fake = Fake()

    def boom(args, cwd):
        fake.started_calls.append(args)
        raise OSError("cannot start")

    fake.start = boom
    res = launch(fake)
    assert not res["ok"] and res["reason"] == "browser_failed_to_start" and len(fake.started_calls) == 1
    res = launch(Fake(on_start=lambda f, pid, a: None))
    assert res["reason"] == "browser_exited_without_a_window"


def test_17_a_window_that_appears_after_the_timeout_is_not_taken_by_the_launch():
    def slow(fake, pid, args):
        prof = args[1].split("=", 1)[1]
        fake.add_process(pid, profile=prof)
        fake.later.append((fake.t + 30.0, lambda f: f.windows.__setitem__("950", pid)))

    fake = Fake(on_start=slow)
    res = launch(fake, timeout_s=2.0)
    assert not res["ok"] and res["reason"] == "window_did_not_open" and fake.pinned == []
    # The launch is on record with its process identity, so the session's late search can
    # find it - and only by that very process (see the session tests below).
    rec = fake.launch_records[0]
    assert rec["pid"] == 500 and rec["started"] == fake.procs[500]["started"] and rec["profile_dir"] == profile()


def test_18_an_interrupted_launch_pins_nothing():
    stop = {"now": False}

    def on_start(fake, pid, args):
        fake.add_process(pid, profile=args[1].split("=", 1)[1])
        stop["now"] = True
        fake.windows["900"] = pid

    fake = Fake(on_start=on_start)
    res = launch(fake, should_stop=lambda: stop["now"])
    assert not res["ok"] and res["reason"] == "interrupted" and fake.pinned == []


def test_18_a_halted_gate_stops_the_launch_before_the_process_starts():
    from app.runtime import input_gate

    fake = Fake(on_start=isolated_start())

    def halted(where):
        raise input_gate.OwnerInterrupt("owner_input", {"kind": "read", "detail": where})

    fake.check_read = halted
    with pytest.raises(input_gate.OwnerInterrupt):
        launch(fake)
    assert fake.started_calls == [] and fake.pinned == []


def test_the_page_must_be_the_local_test_server():
    for url in ("https://127.0.0.1:4004/x", "http://localhost:4004/x", "http://127.0.0.1/x",
                "http://user@127.0.0.1:4004/x", "file:///C:/x.html", "https://example.com/"):
        assert launch(Fake(on_start=isolated_start()), url=url)["reason"] == "page_not_local"


def test_next_profile_never_reuses_a_folder():
    fake = Fake(existing_dirs=[profile(1), profile(2)])
    assert iso.next_profile(RUN + r"\chrome_profiles", fake) == profile(3)
    with pytest.raises(iso.IsolationError):
        iso.next_profile(r"runtime\chrome_profiles", fake)


# ---- 19-22: the session around it -------------------------------------------------------------------
@pytest.fixture
def session(monkeypatch, tmp_path):
    monkeypatch.setattr(guard.OwnerWatch, "start", lambda self, timeout=5.0: (self._arm(), True)[1])
    monkeypatch.setattr(guard.OwnerWatch, "stop", lambda self: None)
    monkeypatch.setattr(guard, "block_outside_network", lambda: None)
    monkeypatch.setattr(guard, "owners_browser_windows", lambda: {"111"})
    monkeypatch.setenv("XIAOYAN_FORCE_FERNET", "1")
    monkeypatch.setenv(guard.APPROVAL_ENV, guard.grant(tmp_path, "read_only_uia", "可以，只讀"))
    run = str(tmp_path)
    fake = Fake(on_start=None)
    fake.t = __import__("time").time()
    closed: list = []

    def send_close(h):
        closed.append(str(h))
        fake.windows.pop(str(h), None)
        return True

    monkeypatch.setattr(guard.Session, "_identity", staticmethod(fake.window_identity))
    monkeypatch.setattr(guard.Session, "_send_close", staticmethod(send_close))
    monkeypatch.setattr(guard.Session, "_process_identity", staticmethod(fake.process))
    from app.browser import job_window, runtime_router
    from app.browser import windows_uia_bridge as bridge
    from app.desktop.drivers import windows_uia as wd

    monkeypatch.setattr(job_window, "LAUNCHES", [])
    fake.record_launch = lambda e: job_window.LAUNCHES.append(e)
    monkeypatch.setattr(wd, "list_windows", lambda max_windows=400: [
        {"window_handle": h, "process_name": "chrome.exe", "title": "x - Google Chrome"} for h in fake.windows])
    monkeypatch.setattr(runtime_router, "_window_we_work_in",
                        lambda: {"window_handle": (fake.pinned or [""])[-1]})
    monkeypatch.setattr(runtime_router, "unpin_window", lambda h: None)
    monkeypatch.setattr(bridge, "address_bar_url",
                        lambda h: {"ok": True, "shown": "127.0.0.1:4004/page/x", "scheme_shown": False})
    s = guard.Session("http://127.0.0.1:4004", run_dir=tmp_path, scope="read_only_uia", read_only=True,
                      paths={"/page/x"})
    s._launch_isolated = lambda prof, url: iso.open_window(prof, url=url, run_dir=run, exe=EXE, owners=s.owners,
                                                           sys_=fake, timeout_s=2.0)
    s.fake, s.closed, s.root = fake, closed, str(tmp_path / "chrome_profiles")
    yield s
    from app.runtime import input_gate

    s.worker.stop()
    input_gate.disarm()


def test_19_a_proven_window_is_used_and_then_closed(session):
    session.fake.on_start = isolated_start()
    h = session.open_isolated("開視窗", URL, profile_root=session.root)
    assert h == "900" and session.job_handle == "900" and session.windows["900"]["proof"]["verified"]
    session.check("before an operation")                          # still the proven window
    out = session.close_window("900")
    assert out["closed"] and session.closed == ["900"]


def test_every_operation_stops_when_the_window_is_no_longer_the_proven_one(session):
    session.fake.on_start = isolated_start()
    session.open_isolated("開視窗", URL, profile_root=session.root)
    session.fake.procs[500]["started"] += 5.0                     # same pid, another process
    with pytest.raises(guard.GuardViolation, match="job_window_ownership_lost:pid_reused"):
        session.check("next step")
    out = session.close_window("900")
    assert not out["closed"] and session.closed == []


def test_20_a_handover_ends_the_session_and_leaves_the_owners_window_alone(session):
    session.fake.on_start = lambda fake, pid, args: fake.windows.__setitem__("777", OWNER_PID)
    with pytest.raises(guard.GuardViolation, match="isolation_failed:launch_handed_to_existing_process"):
        session.open_isolated("開視窗", URL, profile_root=session.root)
    assert "777" not in session.windows and session.job_handle == ""
    assert session.isolation_failures[-1]["reason"] == "launch_handed_to_existing_process"
    session.cleanup_windows()
    assert session.closed == []                                   # the owner's window untouched
    assert session.diagnostics()["isolation"]["failures"]


def test_20_own_windows_of_a_failed_launch_are_closed_after_proof(session):
    def two(fake, pid, args):
        fake.add_process(pid, profile=args[1].split("=", 1)[1])
        fake.windows["900"] = pid
        fake.windows["901"] = pid

    session.fake.on_start = two
    with pytest.raises(guard.GuardViolation, match="ambiguous_own_windows"):
        session.open_isolated("開視窗", URL, profile_root=session.root)
    session.cleanup_windows()
    assert sorted(session.closed) == ["900", "901"]


def test_21_no_unproven_window_is_ever_taken(session):
    # A window recorded without the launch's proof is refused, not recorded, not closed.
    session.fake.add_process(500, profile=str(session.run_dir / "chrome_profiles" / "w001"))
    session.fake.windows["900"] = 500
    with pytest.raises(guard.GuardViolation, match="job_window_not_proven_isolated:not_proven_isolated"):
        session.opened("900", url=URL, profile_dir=str(session.run_dir / "chrome_profiles" / "w001"))
    assert "900" not in session.windows and session.job_handle == ""
    # And a proof for another window, or another profile, is no proof.
    proof = iso.proof_of("901", session.fake.window_identity("900"),
                         profile=str(session.run_dir / "chrome_profiles" / "w001"), exe=EXE,
                         launched_at=session.started)
    with pytest.raises(guard.GuardViolation, match="proof_is_for_another_window"):
        session.opened("900", url=URL, profile_dir=proof["profile"], proof=proof)


def test_21_the_owners_window_is_never_the_job_window_even_with_a_proof(session):
    proof = iso.proof_of("111", session.fake.window_identity("111"), profile=OWNER_ROOT, exe=EXE,
                         launched_at=OWNER_START)
    with pytest.raises(guard.GuardViolation, match="owner_window"):
        session.opened("111", url=URL, profile_dir=OWNER_ROOT, proof=proof)


def test_22_a_failed_launch_is_not_retried_and_nothing_else_is_tried(session):
    from app.browser import job_window

    session.fake.on_start = lambda fake, pid, args: None
    with pytest.raises(guard.GuardViolation):
        session.open_isolated("開視窗", URL, profile_root=session.root)
    assert len(session.fake.started_calls) == 1 and session.fake.pinned == []
    assert job_window.LAUNCHES and all(x.get("isolated") for x in job_window.LAUNCHES)


def test_a_late_window_is_adopted_only_when_it_is_our_launched_process(session):
    def slow(fake, pid, args):
        prof = args[1].split("=", 1)[1]
        fake.add_process(pid, profile=prof)
        fake.later.append((fake.t + 30.0, lambda f: f.windows.__setitem__("950", pid)))

    session.fake.on_start = slow
    with pytest.raises(guard.GuardViolation, match="window_did_not_open"):
        session.open_isolated("開視窗", URL, profile_root=session.root)
    session.fake.windows["950"] = 500                              # it came later
    prof = str(session.run_dir / "chrome_profiles" / "w001")
    session.fake.add_process(600, profile=prof)                    # another process naming our profile
    session.fake.windows["960"] = 600
    found = session._windows_of_our_profiles()
    assert found == ["950"] and session.not_adopted == 1
    session.cleanup_windows()
    assert session.closed == ["950"]


def test_may_close_refuses_a_relative_profile_even_when_everything_else_matches(tmp_path):
    t = 1_000_000.0
    cmd = f'"{EXE}" --user-data-dir=chrome_profile --no-first-run'
    ident = {"exists": True, "pid": 7, "started": t, "image": EXE, "command_line": cmd}
    ok, why = guard.may_close("5", at_open=ident, now=ident, owners=set(), profile_dir="chrome_profile",
                              run_dir=tmp_path, session_started=t - 5, programs={EXE})
    assert not ok and why == "profile_not_absolute"


def test_the_preflight_runs_the_launch_rules_offline(tmp_path):
    from tests.integration import live_preflight as pf

    got = pf.isolation_rules(tmp_path)
    assert got["ok"] and got["cases"]["good"] == "allowed" and got["cases"]["relative"] == "relative_profile_path"
    assert got["cases"]["owner_profile"] == "owner_browser_profile"


def test_no_evaluation_launcher_opens_a_window_any_other_way():
    # Every GUI / UIA evaluation path opens its windows through Session.open_isolated only.
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    for rel in ("scripts/gui_input_live_check.py", "scripts/uia_readonly_live_check.py",
                "tests/integration/uia_identity_harness.py"):
        src = (root / rel).read_text(encoding="utf-8")
        assert "job_window.open_window" not in src and "open_isolated(" in src, rel
        assert "subprocess.Popen" not in src and "chrome.exe" not in src.lower(), rel


def test_every_test_that_can_start_chrome_needs_an_explicit_opt_in():
    # 2026-11-30 audit: two tests were skipped only off Windows and one only when a browser was
    # open, so a plain `pytest tests/integration` here started Chrome and picked a window by its
    # title - possibly the owner's. Every test module that starts Chrome or uses the owner's
    # Chrome now needs an explicit XIAOYAN_LIVE_* switch (live GUI sessions also need approval).
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "tests" / "integration"
    helpers = {"own_chrome.py", "isolated_browser.py"}
    offenders = []
    for f in sorted(root.glob("test_*.py")):
        src = f.read_text(encoding="utf-8")
        starts = bool(re.search(r"Popen\(", src)) and "chrome" in src.lower()
        if (starts or "own_chrome" in src) and f.name not in helpers and "XIAOYAN_LIVE_" not in src:
            offenders.append(f.name)
    assert offenders == []
