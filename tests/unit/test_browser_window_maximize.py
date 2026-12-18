from __future__ import annotations

from app.browser import runtime_router as rr


def test_existing_backend_window_is_maximized(monkeypatch):
    monkeypatch.delenv("XIAOYAN_BROWSER_MAXIMIZE", raising=False)
    monkeypatch.setattr(rr.uia, "find_normal_browser_window", lambda: {
        "window_handle": "77", "browser": "chrome", "window_title": "Example",
    })
    calls = []
    monkeypatch.setattr(rr.uia, "maximize", lambda handle: calls.append(handle) or {
        "success": True,
        "maximized": True,
        "verified": True,
        "bounds": {"width": 1920, "height": 1080},
    })

    result = rr._ensure_normal_window()

    assert result["ok"] is True
    assert result["maximized"] is True
    assert result["window_bounds"]["width"] == 1920
    assert calls == ["77"]


def test_backend_maximize_can_be_explicitly_disabled(monkeypatch):
    monkeypatch.setenv("XIAOYAN_BROWSER_MAXIMIZE", "0")
    monkeypatch.setattr(
        rr.uia,
        "maximize",
        lambda handle: (_ for _ in ()).throw(AssertionError("maximize should be skipped")),
    )

    result = rr._maximize_normal_window("77")

    assert result == {"success": True, "maximized": False, "skipped": "disabled"}


def test_unverified_maximize_does_not_break_browser_discovery(monkeypatch):
    monkeypatch.delenv("XIAOYAN_BROWSER_MAXIMIZE", raising=False)
    monkeypatch.setattr(rr.uia, "find_normal_browser_window", lambda: {
        "window_handle": "88", "browser": "chrome", "window_title": "Example",
    })
    monkeypatch.setattr(rr.uia, "maximize", lambda handle: {
        "success": False, "maximized": False, "error": "window_rejected",
    })

    result = rr._ensure_normal_window()

    assert result["ok"] is True
    assert result["handle"] == "88"
    assert result["maximized"] is False


def test_an_already_maximized_window_is_not_touched(monkeypatch):
    """Every browser action went through restore -> maximize: Chrome shrank and grew
    again and again while one page opened (2026-11-02)."""
    monkeypatch.delenv("XIAOYAN_BROWSER_MAXIMIZE", raising=False)
    monkeypatch.setattr(rr, "_window_state", lambda h: {"ok": True, "maximized": True,
                                                         "bounds": {"width": 1920}})
    monkeypatch.setattr(rr.uia, "maximize",
                        lambda handle: (_ for _ in ()).throw(AssertionError("must not restore/maximize")))
    result = rr._maximize_normal_window("91")
    assert result["maximized"] is True and result.get("already") is True


def test_a_window_is_maximized_once_and_the_owners_size_is_kept_after(monkeypatch):
    monkeypatch.delenv("XIAOYAN_BROWSER_MAXIMIZE", raising=False)
    monkeypatch.setattr(rr, "_MAXIMIZED_ONCE", set())
    monkeypatch.setattr(rr, "_window_state", lambda h: {"ok": True, "maximized": False})
    calls = []
    monkeypatch.setattr(rr.uia, "maximize", lambda handle: calls.append(handle) or {"maximized": True})
    rr._maximize_normal_window("92")
    second = rr._maximize_normal_window("92")         # the owner made it smaller since
    assert calls == ["92"] and second["skipped"] == "owner_size_kept"
