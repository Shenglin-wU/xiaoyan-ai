"""Unit tests cannot start a browser or move, raise or close a real window (2026-12-04).

While the work-window change was being tested, the P0f case D21 reached
browser.work_window -> job_window.open_window -> subprocess.Popen and ran the installed
Chrome's command line: a real YouTube window opened on the owner's screen. tests/conftest.py
now refuses, below every module, what that path and its neighbours could do. Each test here
calls a real entry point with NO stand-in of its own and checks that the refusal happened
and was recorded (a recorded refusal fails the test that caused it, at teardown; these tests
clear it once they have seen it).

Every path given here is made up (C:\\nowhere\\...) and every window handle is one no real
window has, so a broken guard fails these tests with FileNotFoundError or a no-op - it cannot
open anything either.
"""

from __future__ import annotations

import os
import subprocess
import sys
import webbrowser

import pytest

from tests.conftest import UnitTestRealDesktopRefused

FAKE_CHROME = r"C:\nowhere\Google\Chrome\Application\chrome.exe"
NO_WINDOW = "1"            # not a real top-level window handle


@pytest.fixture
def attempts(request):
    seen = request.node.real_desktop_attempts
    yield seen
    seen.clear()           # seen and checked by the test itself


def _refused(attempts: list, what: str) -> bool:
    return any(what in a for a in attempts)


# ── the path of the accident ──────────────────────────────────────────────────────
def test_the_work_window_path_of_the_accident_launches_nothing(attempts, monkeypatch):
    from app.agent import turn_context
    from app.browser import runtime_router as rr, task_binding, window_choice, work_window

    turn_context.set_owner_text("打開 YouTube")
    monkeypatch.setattr(window_choice, "decide", lambda: {"window": {"window_handle": "520"}, "how": "foreground",
                                                         "count": 1, "on_desktop": 1, "set_aside": {}})
    try:
        out = rr._uia_direct("open_url", {"url": "https://www.youtube.com/"})
    finally:
        turn_context.set_owner_text("")
        work_window.reset_for_tests()
        task_binding.reset_for_tests()
    assert not out["success"]
    assert attempts, "the guard recorded nothing: the launch path was not reached or not refused"


def test_job_window_with_a_wrong_stand_in_still_cannot_start_the_browser(attempts, monkeypatch):
    """A test whose stand-in hands a browser path to job_window (the first guard bypassed):
    the start itself is refused."""
    from app.browser import job_window

    monkeypatch.setattr(job_window, "_installed_browser",
                        lambda: {"browser": "chrome", "executable_path": FAKE_CHROME})
    monkeypatch.setattr(job_window, "_browser_windows", lambda process: set())
    with pytest.raises(UnitTestRealDesktopRefused):
        job_window.open_window(url="https://www.youtube.com/", pin=False)
    assert _refused(attempts, "launch_browser:chrome.exe")


def test_the_runtimes_own_launch_when_no_browser_is_open_is_refused(attempts, monkeypatch):
    from app.browser import runtime_router as rr, system_browser_discovery as disc, task_binding

    monkeypatch.setattr(rr, "_choose_window_for_new_task", lambda me: {"window": None})
    monkeypatch.setattr(disc, "discover_all", lambda: {
        "default_browser": "chrome", "installed": [{"browser": "chrome", "executable_path": FAKE_CHROME}]})
    try:
        out = rr._ensure_normal_window()
    finally:
        task_binding.reset_for_tests()
    assert not out["ok"] and "UnitTestRealDesktopRefused" in str(out.get("reason"))
    assert _refused(attempts, "launch_browser:chrome.exe")


@pytest.mark.parametrize("args", [
    [FAKE_CHROME, "--new-window", "https://www.youtube.com/"],
    f'"{FAKE_CHROME}" --new-window https://www.youtube.com/',
    [r"C:\nowhere\msedge.exe"],
])
def test_any_start_of_a_browser_program_is_refused(attempts, args):
    with pytest.raises(UnitTestRealDesktopRefused):
        subprocess.Popen(args)
    assert attempts


def test_other_programs_still_run(attempts):
    done = subprocess.run([sys.executable, "-c", "print(7)"], capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "7" and not attempts


def test_the_windows_shell_and_the_webbrowser_module_open_nothing(attempts):
    # Checked BEFORE calling: with the guard missing these two would open a real browser,
    # so this test fails here instead of calling them.
    assert getattr(os.startfile, "__module__", "") not in ("nt", "os")
    assert webbrowser.open.__module__ != "webbrowser"
    with pytest.raises(UnitTestRealDesktopRefused):
        os.startfile(r"C:\nowhere\page.html")
    with pytest.raises(UnitTestRealDesktopRefused):
        webbrowser.open("https://www.youtube.com/")
    assert _refused(attempts, "os_startfile") and _refused(attempts, "webbrowser_open")


# ── windows: no raise, maximize or close ──────────────────────────────────────────
@pytest.fixture
def stood_in(request):
    if sys.platform != "win32":
        pytest.skip("Windows only")
    return request.node.stood_in_user32_calls


def test_maximizing_a_window_reaches_only_the_stand_in(stood_in):
    from app.desktop.drivers import windows_uia

    out = windows_uia.maximize(NO_WINDOW)
    assert not out["maximized"]
    assert ("ShowWindow", windows_uia._hwnd_from_str(NO_WINDOW)) in stood_in or         any(name == "ShowWindow" for name, _ in stood_in)


def test_the_runtime_maximize_reaches_only_the_stand_in(stood_in, monkeypatch):
    from app.browser import runtime_router as rr

    monkeypatch.setattr(rr.uia.win, "window_state", lambda h: {"maximized": False})
    assert not rr._maximize_normal_window(NO_WINDOW).get("maximized")
    assert [n for n, _ in stood_in].count("ShowWindow") == 2          # restore, then maximize


def test_closing_a_window_through_a_private_user32_reaches_only_the_stand_in(stood_in):
    """job_window closes by WM_CLOSE through ctypes.WinDLL("user32") - not the shared one."""
    from app.browser import job_window

    job_window.close_window(NO_WINDOW, timeout_s=0.1)
    assert ("PostMessageW", int(NO_WINDOW)) in stood_in


def test_bringing_a_window_forward_reaches_only_the_stand_in(stood_in):
    from app.desktop.drivers import windows_uia

    windows_uia.focus(NO_WINDOW)
    acted = [n for n, _ in stood_in]
    assert not acted or set(acted) <= {"SetForegroundWindow", "ShowWindow", "BringWindowToTop", "SetActiveWindow"}


def test_every_acting_user32_call_is_a_stand_in_both_ways(stood_in):
    import ctypes

    from tests.conftest import _ACTING_USER32

    shared, private = ctypes.windll.user32, ctypes.WinDLL("user32", use_last_error=True)
    for name in _ACTING_USER32:
        assert getattr(getattr(shared, name), "stood_in", False), name
        assert getattr(getattr(private, name), "stood_in", False), name
    assert private.IsWindow(0) == 0                                      # reads still reach Windows
