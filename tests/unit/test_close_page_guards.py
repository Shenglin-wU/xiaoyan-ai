from app.tools import browser as browser_tools
from app.tools import desktop as desktop_tools


def test_browser_press_key_handler_blocks_close_shortcuts(monkeypatch):
    called = {"runtime": False}

    def fake_execute(*_args, **_kwargs):
        called["runtime"] = True
        return {"success": True}

    monkeypatch.setattr(browser_tools.runtime_router, "execute", fake_execute)
    r = browser_tools._press_key({"key": "Ctrl+W"})
    assert r.success is False
    assert r.error_type == "close_page_shortcut_forbidden"
    assert called["runtime"] is False


def test_desktop_press_key_handler_blocks_close_shortcuts(monkeypatch):
    called = {"service": False}

    def fake_execute(*_args, **_kwargs):
        called["service"] = True
        return {"success": True}

    monkeypatch.setattr(desktop_tools.service, "execute", fake_execute)
    r = desktop_tools._press_key({"key": "Alt+F4"})
    assert r.success is False
    assert r.error_type == "close_page_shortcut_forbidden"
    assert called["service"] is False
