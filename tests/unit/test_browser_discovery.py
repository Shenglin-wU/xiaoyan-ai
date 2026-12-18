"""Normal-browser discovery / session / connector tests (開發指令 §二/§三/§五).

Pure-logic coverage: the bundled test Chromium is excluded, the user's default /
running browser is preferred, and the connection plan never launches a second
Chromium for a normal browser."""

from app.browser import (browser_session_manager as bsm,
                         system_browser_discovery as disc,
                         user_profile_connector as upc)


_SPEC = {"exe": "chrome.exe", "paths": [], "profile": r"%LocalAppData%\NoSuchXY",
         "process": "chrome.exe", "channel": "chrome"}


def test_discover_excludes_test_browser_and_marks_running_default():
    windows = [
        {"process_name": "chrome.exe", "title": "某網站 - Chrome for Testing", "window_handle": "1"},
        {"process_name": "chrome.exe", "title": "YouTube - Google Chrome", "window_handle": "2"},
    ]
    r = disc.discover("chrome", _SPEC, "ChromeHTML", windows)
    assert r["is_default"] is True
    assert r["is_running"] is True
    assert r["window_title"] == "YouTube - Google Chrome"   # the test window is skipped
    assert r["window_handle"] == "2"


def test_discover_not_running_when_only_test_window():
    windows = [{"process_name": "chrome.exe", "title": "x - Chromium", "window_handle": "9"}]
    r = disc.discover("chrome", _SPEC, "MSEdgeHTML", windows)
    assert r["is_running"] is False and r["is_default"] is False


def _disc(running=None, installed=None, default="chrome"):
    return {"default_browser": default, "running": running or [], "installed": installed or []}


def test_session_prefers_existing_window():
    d = _disc(running=[{"browser": "chrome", "channel": "chrome", "window_handle": "7"}])
    s = bsm.choose(d)
    assert s["mode"] == bsm.EXISTING_WINDOW and s["window_handle"] == "7"


def test_session_launches_installed_when_none_open():
    d = _disc(running=[], installed=[{"browser": "edge", "channel": "msedge",
                                      "executable_path": "msedge.exe", "profile_path": "P"}],
              default="edge")
    s = bsm.choose(d)
    assert s["mode"] == bsm.INSTALLED_BROWSER and s["channel"] == "msedge"


def test_session_isolated_only_as_last_resort_or_explicit():
    assert bsm.choose(_disc())["mode"] == bsm.ISOLATED_BROWSER          # nothing found
    d = _disc(running=[{"browser": "chrome"}])
    assert bsm.choose(d, want_isolated=True)["mode"] == bsm.ISOLATED_BROWSER


def test_connection_plan_existing_window_is_uia_visible():
    s = {"mode": bsm.EXISTING_WINDOW, "browser": "chrome", "window_handle": "7"}
    p = upc.connection_plan(s, debug_port=59999)   # nothing debuggable on this port
    assert p["strategy"] == "uia_visible"
    assert p["primary"] == "windows_uia_keyboard_mouse"
    assert p["dom_available"] is False             # CDP only if a debug port exists


def test_connection_plan_installed_launches_system_channel_real_profile():
    s = {"mode": bsm.INSTALLED_BROWSER, "browser": "chrome", "channel": "chrome",
         "profile_path": r"C:\Users\u\AppData\Local\Google\Chrome\User Data"}
    p = upc.connection_plan(s)
    assert p["strategy"] == "launch_system_channel"
    assert p["channel"] == "chrome"
    assert "User Data" in p["profile_path"]        # the user's REAL profile
    assert "--start-maximized" in p["args"]
    assert any("remote-debugging-port" in a for a in p["args"])


def test_connection_plan_isolated_is_bundled_only_when_chosen():
    p = upc.connection_plan({"mode": bsm.ISOLATED_BROWSER})
    assert p["strategy"] == "bundled_chromium"
