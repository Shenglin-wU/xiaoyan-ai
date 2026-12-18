"""The two faults the second read-only live session found (2026-11-28 15:20), offline.

1. The job window's address is judged part by part (`judge_address`), not as a prefix. The
   session was stopped because Chrome hides http:// in its address bar and the bridge guessed
   https:// for 127.0.0.1:4004/page/n399 - the test profile's own history shows the page was
   http://127.0.0.1:4004/page/n399, with no redirect.
2. Every window the session opened is closed however it ends - but only one proven to be its
   own (`may_close`): same process and start time, started after the session, the browser's
   main process on the run's isolated profile, never the owner's. Closing is WM_CLOSE, never a
   key or a click. A window that cannot be proven is left alone and reported.

No window is opened, no process is read and nothing is sent: every system call is a fake.
"""

from __future__ import annotations

import json
import os

import pytest

from tests.integration import live_session_guard as guard

PAGES = guard.LocalPages(schemes={"http"}, hosts={"127.0.0.1"}, ports={4004},
                         paths={"/page/n399", "/page/n400"})


def judge(shown, pages=PAGES, scheme_shown=None, expected="/page/n399"):
    return guard.judge_address(shown, pages, scheme_shown=scheme_shown, expected_path=expected)


# ---- 1. the address -----------------------------------------------------------------------------
def test_what_stopped_the_session_now_passes():
    # The bar showed the address without a scheme (Chrome hides it); the bridge's guess was https.
    assert judge("127.0.0.1:4004/page/n399", scheme_shown=False) == (True, "ok")


def test_the_bridges_https_guess_is_never_taken_as_the_scheme():
    ok, why = judge("https://127.0.0.1:4004/page/n399", scheme_shown=True)
    assert not ok and why == "scheme_not_approved:https"


def test_http_written_out_is_accepted():
    assert judge("http://127.0.0.1:4004/page/n399") == (True, "ok")


def test_https_is_accepted_only_where_it_is_approved():
    https_only = guard.LocalPages(schemes={"https"}, hosts={"127.0.0.1"}, ports={4004}, paths={"/page/n399"})
    assert judge("https://127.0.0.1:4004/page/n399", https_only) == (True, "ok")
    # a hidden scheme is vouched for only by a plain-HTTP server's own host and port
    assert judge("127.0.0.1:4004/page/n399", https_only, scheme_shown=False) == (
        False, "scheme_hidden_and_http_not_approved")


@pytest.mark.parametrize("shown", ["javascript:alert(1)", "data:text/html,<b>x</b>", "file:///C:/x.html",
                                   "chrome://settings", "about:blank", "ftp://127.0.0.1:4004/page/n399",
                                   "view-source:http://127.0.0.1:4004/page/n399"])
def test_other_schemes_are_refused(shown):
    assert judge(shown)[0] is False


def test_localhost_only_when_approved():
    assert judge("http://localhost:4004/page/n399") == (False, "host_not_approved:localhost")
    with_it = guard.LocalPages(schemes={"http"}, hosts={"127.0.0.1", "localhost"}, ports={4004},
                               paths={"/page/n399"})
    assert judge("http://localhost:4004/page/n399", with_it) == (True, "ok")
    assert judge("localhost:4004/page/n399", with_it, scheme_shown=False) == (True, "ok")


def test_ipv6_loopback_only_when_approved_and_written_in_brackets():
    assert judge("http://[::1]:4004/page/n399")[1] == "host_not_approved:::1"
    v6 = guard.LocalPages(schemes={"http"}, hosts={"::1"}, ports={4004}, paths={"/page/n399"})
    assert judge("http://[::1]:4004/page/n399", v6) == (True, "ok")
    assert judge("[::1]:4004/page/n399", v6, scheme_shown=False) == (True, "ok")
    assert judge("http://::1:4004/page/n399", v6)[0] is False


def test_only_loopback_hosts_can_ever_be_approved():
    with pytest.raises(ValueError):
        guard.LocalPages(schemes={"http"}, hosts={"example.com"}, ports={80}, paths={"/"})
    with pytest.raises(ValueError):
        guard.LocalPages(schemes={"http"}, hosts={"127.0.0.1"}, ports=set(), paths={"/"})


@pytest.mark.parametrize("shown, why", [
    ("http://127.0.0.1:4005/page/n399", "port_not_approved:4005"),
    ("http://127.0.0.1/page/n399", "port_missing"),
    ("http://127.0.0.1:80/page/n399", "port_not_approved:80"),
    ("http://127.0.0.1:04004/page/n399", "netloc_not_canonical"),
    ("http://127.0.0.1:99999/page/n399", "port_malformed"),
    ("http://127.0.0.1:4004:80/page/n399", "port_malformed"),
])
def test_unexpected_ports_are_refused(shown, why):
    assert judge(shown) == (False, why)


@pytest.mark.parametrize("shown", [
    "http://127.0.0.1.evil.com:4004/page/n399",
    "http://localhost.evil.com:4004/page/n399",
    "http://evil.com/127.0.0.1:4004/page/n399",
    "http://evil.com:4004/page/n399?127.0.0.1",
    "http://127.0.0.1:4004.evil.com/page/n399",
    "http://127.1:4004/page/n399",
    "http://2130706433:4004/page/n399",
    "http://0x7f000001:4004/page/n399",
    "http://127.0.0.1.:4004/page/n399",
    "http://127.0.0.2:4004/page/n399",
    "http://xn--127-0-0-1:4004/page/n399",
    "127.0.0.1.evil.com:4004/page/n399",
])
def test_misleading_hostnames_are_refused(shown):
    assert judge(shown)[0] is False


@pytest.mark.parametrize("shown", [
    "http://user:pw@127.0.0.1:4004/page/n399",
    "http://user@127.0.0.1:4004/page/n399",
    "http://127.0.0.1:4004@evil.com/page/n399",
    "evil.com@127.0.0.1:4004/page/n399",
    "http://@127.0.0.1:4004/page/n399",
])
def test_embedded_credentials_are_refused(shown):
    assert judge(shown) == (False, "embedded_credentials")


@pytest.mark.parametrize("shown, why", [
    ("http://127.0.0.1:4004/page/n400", "redirected:/page/n400"),          # another APPROVED page
    ("http://127.0.0.1:4004/page/other", "path_not_approved:/page/other"),
    ("http://127.0.0.1:4004/page/n399/../n400", "path_not_approved:/page/n399/../n400"),
    ("http://127.0.0.1:4004/page/n399?next=http://evil.com", "query_or_fragment_not_approved"),
    ("http://127.0.0.1:4004/page/n399#x", "query_or_fragment_not_approved"),
    ("http://127.0.0.1:4004/page/n399?", "query_or_fragment_not_approved"),
    ("http://127.0.0.1:4004/", "path_not_approved:/"),
])
def test_redirects_and_other_paths_are_refused(shown, why):
    assert judge(shown) == (False, why)


@pytest.mark.parametrize("shown", ["127.0.0.1:4004/page/n399 evil", "http:\\\\127.0.0.1:4004\\page\\n399",
                                   "127.0.0.1:4004/page/n399\x00", "127.0.0.1:4004/pa\tge/n399"])
def test_malformed_text_is_refused(shown):
    assert judge(shown) == (False, "malformed_address")


def test_an_unreadable_bar_is_counted_not_judged():
    assert judge("") == (True, "address_unreadable")
    assert judge("   ") == (True, "address_unreadable")


def test_the_server_itself_names_what_is_approved():
    pages = guard.LocalPages.of_server("http://127.0.0.1:4004", {"/page/n399"})
    assert pages.schemes == {"http"} and pages.hosts == {"127.0.0.1"} and pages.ports == {4004}


# ---- the session's own check ----------------------------------------------------------------------
@pytest.fixture
def session(monkeypatch, tmp_path):
    monkeypatch.setattr(guard.OwnerWatch, "start", lambda self, timeout=5.0: (self._arm(), True)[1])
    monkeypatch.setattr(guard.OwnerWatch, "stop", lambda self: None)
    monkeypatch.setattr(guard, "block_outside_network", lambda: None)
    monkeypatch.setattr(guard, "owners_browser_windows", lambda: {"111", "222"})
    monkeypatch.setenv("XIAOYAN_FORCE_FERNET", "1")
    monkeypatch.setenv(guard.APPROVAL_ENV, guard.grant(tmp_path, "read_only_uia", "可以，只讀"))
    world = {"bar": {}, "procs": {}, "closed": [], "windows": {}}

    def identity(handle):
        return dict(world["procs"].get(str(handle), {"exists": False}))

    monkeypatch.setattr(guard.Session, "_identity", staticmethod(identity))

    def send_close(handle):
        world["closed"].append(str(handle))
        world["procs"].pop(str(handle), None)
        return True

    monkeypatch.setattr(guard.Session, "_send_close", staticmethod(send_close))
    from app.browser import runtime_router
    from app.browser import windows_uia_bridge as bridge

    monkeypatch.setattr(runtime_router, "_window_we_work_in", lambda: {"window_handle": "900"})
    monkeypatch.setattr(runtime_router, "unpin_window", lambda h: None)
    monkeypatch.setattr(bridge, "address_bar_url", lambda h: dict(world["bar"]))
    s = guard.Session("http://127.0.0.1:4004", run_dir=tmp_path, scope="read_only_uia", read_only=True,
                      paths={"/page/n399", "/page/n400"})
    s.world = world
    yield s
    from app.runtime import input_gate

    input_gate.disarm()


def own_process(s, *, started_after=1.0, profile=None, **over):
    profile = profile or str(s.run_dir / "chrome_profile")
    ident = {"exists": True, "pid": 4242, "started": s.started + started_after,
             "image": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             "command_line": f'"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" '
                             f'--user-data-dir={profile} --no-first-run --new-window http://127.0.0.1:4004/page/n399'}
    ident.update(over)
    return ident


def open_job(s, handle="900", path="/page/n399", **ident):
    """A job window proven by the isolated launch (tests/integration/isolated_browser)."""
    from tests.integration import isolated_browser as iso

    s.world["procs"][handle] = own_process(s, **ident)
    prof = str(s.run_dir / "chrome_profile")
    proof = iso.proof_of(handle, s.world["procs"][handle], profile=prof, exe=s.world["procs"][handle]["image"],
                         launched_at=s.started)
    s.opened(handle, url=f"http://127.0.0.1:4004{path}", profile_dir=prof, proof=proof)


def record_as_before(s, handle="900", **ident):
    """A window in the session's record that the launch did NOT prove (how windows were recorded
    before 2026-11-30): the cleanup rules must leave it alone by themselves."""
    s.world["procs"][handle] = own_process(s, **ident)
    s.windows[handle] = {"at_open": dict(s.world["procs"][handle]),
                         "profile_dir": str(s.run_dir / "chrome_profile"), "closed": False}
    s.job_handle = handle


def test_the_session_reads_what_the_bar_shows(session):
    open_job(session)
    session.world["bar"] = {"ok": True, "url": "https://127.0.0.1:4004/page/n399",
                            "shown": "127.0.0.1:4004/page/n399", "scheme_shown": False}
    session.check("waiting for the page")                     # the 15:20 stop, now passing


def test_the_session_refuses_a_redirect_and_keeps_no_address(session):
    open_job(session)
    session.world["bar"] = {"ok": True, "shown": "127.0.0.1:4004/page/n400", "scheme_shown": False}
    with pytest.raises(guard.GuardViolation, match="redirected:/page/n400"):
        session.check("waiting")
    session.world["bar"] = {"ok": True, "shown": "evil.com/x?token=secret", "scheme_shown": False}
    with pytest.raises(guard.GuardViolation) as err:
        session.check("waiting")
    assert "secret" not in str(err.value)


def test_a_bar_without_the_raw_text_falls_back_to_the_guessed_url_and_is_refused(session):
    open_job(session)
    session.world["bar"] = {"ok": True, "url": "https://127.0.0.1:4004/page/n399"}
    with pytest.raises(guard.GuardViolation, match="scheme_not_approved:https"):
        session.check("waiting")


def test_an_unreadable_bar_is_counted(session):
    open_job(session)
    session.world["bar"] = {"ok": False, "url": "", "reason": "no_edit_controls"}
    session.check("waiting")
    assert session.unreadable_addresses == 1


def test_a_window_opened_at_an_unapproved_page_is_refused(session):
    with pytest.raises(guard.GuardViolation, match="unapproved_path"):
        open_job(session, path="/page/other")
    with pytest.raises(guard.GuardViolation, match="not_proven_isolated"):
        session.opened("901", url="http://evil.com:4004/page/n399", profile_dir="x")
    # A proven window opened at an unapproved page is still the session's own: closed at the end.
    session.close()
    assert session.world["closed"] == ["900"]


def test_an_owner_window_is_never_taken_as_the_job_window(session):
    with pytest.raises(guard.GuardViolation, match="owner_window"):
        session.opened("111", url="http://127.0.0.1:4004/page/n399")


# ---- 2. closing the windows -----------------------------------------------------------------------
def test_normal_completion_closes_the_window(session):
    open_job(session)
    out = session.close_window("900")
    assert out["closed"] and out["why"] == "ok" and session.world["closed"] == ["900"]
    session.close()
    assert session.world["closed"] == ["900"]                 # closed once, not again at the end


def test_an_interruption_closes_the_window_too(session):
    open_job(session)
    session.watch.real_input("hook:mouse_move:owner", {"verdict": "owner"})
    with pytest.raises(guard.OwnerActive):
        session.check("waiting")
    session.close()
    assert session.world["closed"] == ["900"]
    assert session.cleanup_report[-1] == {"window": "job", "closed": True, "why": "ok"}


def test_a_failure_closes_the_window_too(session):
    open_job(session)
    session.world["bar"] = {"ok": True, "shown": "evil.com:4004/page/n399", "scheme_shown": False}
    with pytest.raises(guard.GuardViolation):
        session.check("waiting")
    session.interrupted("guard")
    session.close()
    assert session.world["closed"] == ["900"]


def test_cleanup_after_the_gate_stopped_sends_no_key_or_click(session, monkeypatch):
    from app.desktop.drivers import keyboard, mouse
    from app.runtime import input_gate

    def refuse(*a, **k):
        raise AssertionError("cleanup must not send a key or a click")

    for name in ("press_key", "send_text", "send_keys", "hotkey"):
        if hasattr(keyboard, name):
            monkeypatch.setattr(keyboard, name, refuse)
    for name in ("click", "double_click", "right_click", "move", "scroll", "drag", "hover"):
        if hasattr(mouse, name):
            monkeypatch.setattr(mouse, name, refuse)
    open_job(session)
    mark = input_gate.mark()
    input_gate.halt("hook:mouse_move:owner")
    session.close()
    assert session.world["closed"] == ["900"] and input_gate.ledger(mark) == []


def test_close_window_is_a_wm_close_not_input(monkeypatch):
    from app.browser import job_window

    sent = []

    class U:
        @staticmethod
        def PostMessageW(h, msg, w, l):  # noqa: N802
            sent.append((h, msg))
            return 1

    monkeypatch.setattr("ctypes.WinDLL", lambda name: U)
    from app.desktop.drivers import windows_uia as wd

    monkeypatch.setattr(wd, "list_windows", lambda max_windows=400: [])
    assert job_window.close_window("900", timeout_s=0.5)
    assert sent == [(900, 0x0010)]                            # WM_CLOSE to that window, nothing else


@pytest.mark.parametrize("change, why", [
    ({"pid": 5151}, "not_the_process_it_was_opened_by"),
    ({"started_after": 5.0}, "not_the_process_it_was_opened_by"),          # same pid, another process
    ({"image": r"C:\Users\x\evil\chrome.exe"}, "program_differs_or_unreadable"),
    ({"command_line": ""}, "command_line_unreadable"),
    ({"started": 0.0}, "process_unreadable"),
])
def test_a_window_whose_process_changed_is_left_untouched(session, change, why):
    open_job(session)
    now = own_process(session)
    if "started_after" in change:
        now["started"] = session.started + change.pop("started_after")
    now.update(change)
    session.world["procs"]["900"] = now
    out = session.close_window("900")
    assert out == {"window": "job", "closed": False, "left_untouched": True, "why": why}
    assert session.world["closed"] == []


def test_a_process_older_than_the_session_is_not_closed(session):
    with pytest.raises(guard.GuardViolation, match="not_proven_isolated:existing_process"):
        open_job(session, started_after=-60.0)                  # e.g. a test profile left running
    assert "900" not in session.windows
    record_as_before(session, started_after=-60.0)
    out = session.close_window("900")
    assert out["why"] == "process_older_than_the_session" and session.world["closed"] == []


def test_a_window_of_another_profile_is_not_closed(session, tmp_path):
    with pytest.raises(guard.GuardViolation, match="not_proven_isolated:other_profile"):
        open_job(session, profile=r"C:\Users\example\AppData\Local\Google\Chrome\User Data")
    record_as_before(session, profile=r"C:\Users\example\AppData\Local\Google\Chrome\User Data")
    out = session.close_window("900")
    assert out["why"] == "not_the_isolated_profile" and session.world["closed"] == []


def test_a_profile_outside_the_run_folder_is_not_closed(session, tmp_path_factory):
    from tests.integration import isolated_browser as iso

    elsewhere = str(tmp_path_factory.mktemp("elsewhere") / "profile")
    session.world["procs"]["900"] = own_process(session, profile=elsewhere)
    proof = iso.proof_of("900", session.world["procs"]["900"], profile=elsewhere,
                         exe=session.world["procs"]["900"]["image"], launched_at=session.started)
    with pytest.raises(guard.GuardViolation, match="not_proven_isolated:profile_not_inside_the_run_folder"):
        session.opened("900", url="http://127.0.0.1:4004/page/n399", profile_dir=elsewhere, proof=proof)
    assert session.close_window("900")["why"] == "not_opened_by_this_session"
    session.windows["900"] = {"at_open": dict(session.world["procs"]["900"]), "profile_dir": elsewhere,
                              "closed": False}
    out = session.close_window("900")
    assert out["why"] == "profile_not_inside_the_run_folder" and session.world["closed"] == []


def test_a_renderer_or_helper_process_is_not_the_window_owner(session):
    open_job(session)
    session.world["procs"]["900"]["command_line"] += " --type=renderer"
    session.windows["900"]["at_open"]["command_line"] = session.world["procs"]["900"]["command_line"]
    assert session.close_window("900")["why"] == "not_the_browser_main_process"


def test_an_owner_window_is_never_closed_even_if_asked(session):
    session.world["procs"]["111"] = own_process(session)
    out = session.close_window("111")
    assert out["why"] == "owner_window" and session.world["closed"] == []


def test_a_window_the_session_never_opened_is_not_closed(session):
    session.world["procs"]["777"] = own_process(session)
    assert session.close_window("777")["why"] == "not_opened_by_this_session"
    assert session.world["closed"] == []


def test_a_window_already_gone_counts_as_closed(session):
    open_job(session)
    session.world["procs"].pop("900")
    out = session.close_window("900")
    assert out == {"window": "job", "closed": True, "why": "already_gone"} and session.world["closed"] == []


def test_unproven_windows_are_reported_in_the_session_record(session):
    record_as_before(session, started_after=-60.0)
    session.close()
    assert session.cleanup_report == [{"window": "job", "closed": False, "left_untouched": True,
                                       "why": "process_older_than_the_session"}]
    assert "4242" not in json.dumps(session.cleanup_report)    # no pid, path or handle in the record


def test_a_window_that_appeared_after_its_open_timed_out_is_found_and_closed(session, monkeypatch):
    from app.desktop.drivers import windows_uia as wd

    from app.browser import job_window

    session.profiles.add(str(session.run_dir / "chrome_profile"))
    session.world["procs"]["901"] = own_process(session)
    # The launch that window came from, with its process identity (isolated_browser records it).
    monkeypatch.setattr(job_window, "LAUNCHES", [{"pid": 4242, "at": session.started,
                                                  "started": session.world["procs"]["901"]["started"],
                                                  "profile_dir": str(session.run_dir / "chrome_profile"),
                                                  "exe": session.world["procs"]["901"]["image"]}])
    monkeypatch.setattr(guard.Session, "_process_identity", staticmethod(lambda pid: {"exists": False}))
    monkeypatch.setattr(guard, "LATE_WINDOW_S", 0.0)
    session.world["procs"]["111"] = own_process(session)        # an owner window: never touched
    session.world["procs"]["555"] = own_process(session, profile=r"C:\Users\example\AppData\Local\Google\Chrome\User Data")
    monkeypatch.setattr(wd, "list_windows", lambda max_windows=400: [
        {"window_handle": "901"}, {"window_handle": "111"}, {"window_handle": "555"}])
    session.close()
    assert session.world["closed"] == ["901"]


def test_cleanup_never_raises_and_still_ends_the_session(session, monkeypatch):
    open_job(session)

    def boom(handle):
        raise OSError("gone wrong")

    monkeypatch.setattr(guard.Session, "_send_close", staticmethod(boom))
    session.mark_completed()                     # the runner's own word (2026-11-30 repair)
    session.close()
    assert session.cleanup_report[-1]["why"] == "error:OSError"
    data = json.loads((session.run_dir / "approvals.json").read_text(encoding="utf-8"))
    assert data["approvals"][-1]["state"] == "completed"


def test_the_profile_is_read_however_it_is_quoted():
    assert guard.profile_in('chrome.exe --user-data-dir=C:\\a\\b --x') == "C:\\a\\b"
    assert guard.profile_in('chrome.exe "--user-data-dir=C:\\a b\\c" --x') == "C:\\a b\\c"
    assert guard.profile_in('chrome.exe --user-data-dir="C:\\a b\\c" --x') == "C:\\a b\\c"
    assert guard.profile_in("chrome.exe --new-window") == ""


def test_this_process_reads_as_itself():
    # The real process helpers, on this test's own process only (nothing else is read).
    from app.bootstrap import procs

    import time

    pid = os.getpid()
    assert procs.image_path(pid).lower().endswith("python.exe")
    assert 0 < time.time() - procs.creation_time(pid) < 24 * 3600
    assert procs.creation_time(0) == 0.0 and procs.image_path(0) == ""
