"""A tab 小言 opened is closed by its own identity after its title changed, in a Chrome
window of the test's own with local pages (XIAOYAN_LIVE_WEB=1). The owner's tabs are not
touched."""
from __future__ import annotations

import os
import time

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1",
                                reason="drives the real Chrome; run with XIAOYAN_LIVE_WEB=1")

PAGES = {"/a": "<!doctype html><title>Song A</title><h1>A</h1>",
         "/b": "<!doctype html><title>Song B (next)</title><h1>B</h1>",
         "/c": "<!doctype html><title>Song B (next)</title><h1>C, same title</h1>"}


def test_a_tab_is_closed_by_identity_after_its_title_changed():
    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    from app.browser import runtime_router as rr
    from app.browser import tab_strip_reader
    from tests.integration import own_chrome

    with own_chrome.serve(PAGES) as base, own_chrome.own_window() as window:
        opened = rr.execute("open_url_new_tab", {"url": base + "/a"}, timeout=30)
        assert opened.get("success") and opened.get("tab_id"), opened
        tab_id = opened["tab_id"]
        assert rr.execute("open_url", {"url": base + "/b", "same_tab": True}, timeout=30).get("success")
        other = rr.execute("open_url_new_tab", {"url": base + "/c"}, timeout=30)   # same title, another tab
        assert other.get("tab_id") and other["tab_id"] != tab_id
        time.sleep(1.0)
        titles = [t["title"] for t in tab_strip_reader.read_tabs(window)["tabs"]]
        assert titles.count("Song B (next)") == 2                  # by title this would be 「which one?」
        got = rr._close_named_tab(window, {"tab_id": tab_id})
        assert got["success"] and got["verified"], got
        left = tab_strip_reader.read_tabs(window)["tabs"]
        assert [t["tab_id"] for t in left if t["tab_id"] == tab_id] == []
        assert any(t["tab_id"] == other["tab_id"] for t in left)   # the other one is still there
