"""A new tab is verified by what its address bar shows (installed log, 2026-10-15).

Every browser_open_new_tab since 2026-09 was recorded 「opened, not verified」 with an
empty address: new_tab proved the load by a title change and reported navigated_to /
window_title, while the tool read actual_url / title. Measured live after the first
fix: the front tab showed the owner's ChatGPT page while the new tab sat empty - that
must not be called verified either.
"""

from __future__ import annotations

import pytest

from app.browser import runtime_router as rr
from app.browser import windows_uia_bridge as bridge


@pytest.fixture
def browser(monkeypatch):
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "123"})
    monkeypatch.setattr(rr.uia, "new_tab", lambda handle, url="": {
        "success": True, "navigated_to": url, "window_title": "Example Domain - Google Chrome",
        "foreground": True})
    return monkeypatch


def _open(url):
    return rr._uia_direct("open_url_new_tab", {"url": url})


def test_the_address_bar_shows_the_site_asked_for(browser):
    browser.setattr(bridge, "address_bar_url", lambda h: {"url": "https://example.com/"})
    out = _open("https://example.com/")
    assert out["success"] and out["actual_url"] == "https://example.com/"
    assert out["title"] == "Example Domain - Google Chrome"


def test_a_redirect_to_www_still_matches(browser):
    browser.setattr(bridge, "address_bar_url", lambda h: {"url": "https://www.youtube.com/"})
    assert _open("https://youtube.com/")["actual_url"] == "https://www.youtube.com/"


def test_another_site_in_front_is_opened_not_verified(browser):
    browser.setattr(bridge, "address_bar_url",
                    lambda h: {"url": "https://chatgpt.com/c/6ab0d7cc"})
    out = _open("https://example.com/")
    assert out["success"] is True, "a tab did open; a redirect reads the same way"
    assert out["actual_url"] == "" and out["landed_on"].startswith("https://chatgpt.com")


def test_an_unreadable_address_bar_falls_back_to_the_proven_load(browser):
    def boom(h):
        raise RuntimeError("uia")

    browser.setattr(bridge, "address_bar_url", boom)
    out = _open("https://example.com/")
    # the asked-for URL is never reported as what the address bar shows
    assert out["actual_url"] == "" and out["loaded_by_title"] is True


def test_the_tool_reports_it(monkeypatch):
    from app.tools import browser as tools

    monkeypatch.setattr(tools.runtime_router, "execute", lambda action, payload, timeout=0: {
        "success": True, "actual_url": "", "landed_on": "https://chatgpt.com/c/x", "title": "t"})
    r = tools._open_new_tab({"url": "https://example.com/"})
    assert r.success and not r.verified
    assert "chatgpt.com" in r.summary and "還沒確認" in r.summary
    monkeypatch.setattr(tools.runtime_router, "execute", lambda action, payload, timeout=0: {
        "success": True, "actual_url": "https://example.com/", "title": "Example"})
    r = tools._open_new_tab({"url": "https://example.com/"})
    assert r.verified and "address_bar_matches" in r.verification_evidence
