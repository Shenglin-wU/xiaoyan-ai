"""foreground_guard — 小言's bundled browser must not STEAL the user's foreground.

Locks the testable decision/wiring (the real Win32 focus change is the real-machine
check): capture the user's foreground handle before launch, restore it after, default
background mode ON, and NEVER raise (a focus hiccup must not break the browser launch).
"""

from __future__ import annotations

import pytest

from app.browser import foreground_guard as fg


def test_background_enabled_default_on(monkeypatch):
    monkeypatch.delenv("XIAOYAN_BROWSER_BACKGROUND", raising=False)
    assert fg.background_enabled() is True


@pytest.mark.parametrize("val,enabled", [
    ("0", False), ("false", False), ("no", False), ("off", False),
    ("1", True), ("true", True), ("yes", True), ("", True),
])
def test_background_enabled_env_override(monkeypatch, val, enabled):
    monkeypatch.setenv("XIAOYAN_BROWSER_BACKGROUND", val)
    assert fg.background_enabled() is enabled


def test_capture_foreground_returns_handle():
    assert fg.capture_foreground(get_fg=lambda: {"window_handle": "12345"}) == "12345"


def test_capture_foreground_none_when_absent_or_zero():
    assert fg.capture_foreground(get_fg=lambda: None) is None
    assert fg.capture_foreground(get_fg=lambda: {}) is None
    assert fg.capture_foreground(get_fg=lambda: {"window_handle": "0"}) is None


def test_capture_foreground_swallows_errors():
    def _boom():
        raise RuntimeError("win32 boom")
    assert fg.capture_foreground(get_fg=_boom) is None      # never raises -> never breaks launch


def test_restore_foreground_calls_focus_with_handle():
    seen = {}
    ok = fg.restore_foreground("999", focus=lambda h: seen.setdefault("h", h) or True)
    assert ok is True and seen["h"] == "999"


def test_restore_foreground_noop_without_handle():
    called = {"n": 0}
    fg.restore_foreground(None, focus=lambda h: called.__setitem__("n", called["n"] + 1) or True)
    assert called["n"] == 0                                 # nothing captured -> nothing restored


def test_restore_foreground_swallows_errors():
    def _boom(_h):
        raise RuntimeError("win32 boom")
    assert fg.restore_foreground("1", focus=_boom) is False  # never raises
