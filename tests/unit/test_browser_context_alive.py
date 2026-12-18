"""BrowserWorker._context_alive — detect a CLOSED browser (not just a None context).

The bug: when the user closes the bundled/background browser window, the context object is
non-None but dead; a None-only check kept using it and every op failed (使用者回報：關掉後台
瀏覽器就卡住). These lock the liveness probe so `_ensure_ready` relaunches instead of failing.
No real Playwright — fake context objects model connected / disconnected / closed-and-raising.
"""

from __future__ import annotations

from app.browser.worker import BrowserWorker


def _worker():
    return BrowserWorker.__new__(BrowserWorker)   # bare instance, no Playwright start


class _Browser:
    def __init__(self, connected):
        self._c = connected

    def is_connected(self):
        return self._c


class _Ctx:
    def __init__(self, *, browser=None, pages_raises=False):
        self.browser = browser
        self._pages_raises = pages_raises

    @property
    def pages(self):
        if self._pages_raises:
            raise RuntimeError("Target page, context or browser has been closed")
        return []


def test_none_context_is_not_alive():
    w = _worker()
    w._context = None
    assert w._context_alive() is False


def test_connected_browser_is_alive():
    w = _worker()
    w._context = _Ctx(browser=_Browser(connected=True))
    assert w._context_alive() is True


def test_disconnected_browser_is_dead():
    """The user closed the window → browser.is_connected() is False → not alive."""
    w = _worker()
    w._context = _Ctx(browser=_Browser(connected=False))
    assert w._context_alive() is False


def test_closed_context_that_raises_is_dead():
    w = _worker()
    w._context = _Ctx(browser=None, pages_raises=True)
    assert w._context_alive() is False


def test_no_browser_handle_but_pages_ok_is_alive():
    w = _worker()
    w._context = _Ctx(browser=None, pages_raises=False)
    assert w._context_alive() is True


def test_browser_connected_but_context_closed_is_dead():
    """A browser can stay connected while the context itself is dead (CDP/new_context) —
    pages probe must still catch it, not pass on is_connected() alone."""
    w = _worker()
    w._context = _Ctx(browser=_Browser(connected=True), pages_raises=True)
    assert w._context_alive() is False
