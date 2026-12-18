"""「我叫他打開網頁 他一次開兩個分頁?」: the new tab was looked for 0.45 s after
Ctrl+T, and a slower Chrome got a second Ctrl+T."""
from __future__ import annotations

from app.browser import existing_browser_executor as ex


def test_a_slow_new_tab_is_waited_for_not_opened_twice(monkeypatch):
    pressed, clock = [], {"t": 0.0}
    monkeypatch.setattr(ex.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    monkeypatch.setattr(ex.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(ex.keyboard, "press_key", pressed.append)
    # Chrome shows the new tab 0.9 s after Ctrl+T.
    monkeypatch.setattr(ex, "verify_foreground", lambda h: {
        "foreground": True,
        "window_title": "新分頁 - Google Chrome" if clock["t"] >= 0.9 else "YouTube - Google Chrome"})
    out = ex._open_new_tab_verified("1", "YouTube - Google Chrome")
    assert out["ok"] and pressed == ["Ctrl+T"]


def test_no_new_tab_at_all_tries_once_more(monkeypatch):
    pressed, clock = [], {"t": 0.0}
    monkeypatch.setattr(ex.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    monkeypatch.setattr(ex.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(ex.keyboard, "press_key", pressed.append)
    monkeypatch.setattr(ex, "verify_foreground",
                        lambda h: {"foreground": True, "window_title": "YouTube - Google Chrome"})
    out = ex._open_new_tab_verified("1", "YouTube - Google Chrome")
    assert not out["ok"] and pressed == ["Ctrl+T", "Ctrl+T"]


def test_the_browser_is_brought_back_before_typing(monkeypatch):
    focused = []
    monkeypatch.setattr(ex, "verify_foreground", lambda h: {"foreground": False})
    monkeypatch.setattr(ex, "focus", lambda h: focused.append(h) or {"foreground": True})
    assert ex._browser_still_in_front("7") and focused == ["7"]
