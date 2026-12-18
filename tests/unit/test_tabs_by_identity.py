"""Tabs found by their own identity, not their title (2026-11-15). Closing a tab failed 5
times in 9 on the installed copy: YouTube's next video renamed the tab 小言 had to close
(「not found」), and two tabs of one title were 「which one?」. A tab's UIA RuntimeId was
measured to stay the same through a new page and title and while another tab is selected."""
from __future__ import annotations

import pytest

from app.agent import safety
from app.agent.skills import youtube_play
from app.browser import runtime_router as rr
from app.tools import browser as browser_tools


class Strip:
    """A browser window's tab strip that the bridge can press."""

    def __init__(self, tabs):
        self.tabs = [dict(t) for t in tabs]

    def read_tabs(self, handle):
        return {"available": True, "full": True, "tabs": [dict(t) for t in self.tabs]}

    def close_tab_item(self, handle, title, *, band_bottom=None, first_of_same=False, tab_id=""):
        before = len(self.tabs)
        if tab_id:
            self.tabs = [t for t in self.tabs if t.get("tab_id") != tab_id]
        else:
            named = [t for t in self.tabs if t["title"] == title]
            if len(named) > 1 and not first_of_same:
                return {"success": False, "error": "ambiguous_tab"}
            if named:
                self.tabs.remove(named[0])
        return {"success": len(self.tabs) < before}


@pytest.fixture
def strip(monkeypatch):
    from app.browser import tab_strip_reader
    from app.browser import windows_uia_bridge as bridge

    s = Strip([{"title": "YouTube", "tab_id": "42,1,1", "selected": False},
               {"title": "YouTube", "tab_id": "42,1,2", "selected": False},
               {"title": "Gmail", "tab_id": "42,1,3", "selected": True}])
    monkeypatch.setattr(tab_strip_reader, "read_tabs", s.read_tabs)
    monkeypatch.setattr(bridge, "close_tab_item", s.close_tab_item)
    monkeypatch.setattr(rr, "_other_browser_windows", lambda handle: [])
    monkeypatch.setattr(rr.time, "sleep", lambda s: None)
    rr._OPENED_TABS.clear()
    yield s
    rr._OPENED_TABS.clear()


def test_a_tab_is_closed_by_its_identity_whatever_it_is_called_now(strip):
    rr._OPENED_TABS["42,1,2"] = {"window": "7", "url": "https://youtube.com/watch?v=a", "at": 0}
    strip.tabs[1]["title"] = "Next song - YouTube"            # YouTube moved on
    got = rr._close_named_tab("7", {"tab_id": "42,1,2"})
    assert got["success"] and got["verified"] and got["by"] == "tab_identity"
    assert [t["tab_id"] for t in strip.tabs] == ["42,1,1", "42,1,3"]
    assert "42,1,2" not in rr._OPENED_TABS


def test_of_two_tabs_with_one_title_the_one_xiaoyan_opened_is_closed(strip):
    rr._OPENED_TABS["42,1,1"] = {"window": "7", "url": "", "at": 0}
    got = rr._close_named_tab("7", {"title": "YouTube"})
    assert got["success"] and [t["tab_id"] for t in strip.tabs] == ["42,1,2", "42,1,3"]


def test_two_tabs_of_one_title_nobody_opened_are_still_asked_about(strip):
    got = rr._close_named_tab("7", {"title": "YouTube"})
    assert not got["success"] and got["error_type"] == "ambiguous_tab"


def test_a_tab_already_gone_is_said_so(strip):
    got = rr._close_named_tab("7", {"tab_id": "42,9,9"})
    assert not got["success"] and got["error_type"] == "tab_not_found" and got["already_gone"]


def test_the_close_tool_carries_the_identity_and_closing_is_not_asked():
    assert browser_tools._map_close_tab({"tab_id": "42,1,2"})["tab_id"] == "42,1,2"
    assert "tab_id" not in browser_tools._map_close_tab({"tab": "YouTube"})
    assert not safety.evaluate("browser_close_tab", {"tab_id": "42,1,2"}).get("requires_confirmation")


def test_the_song_replaced_is_closed_by_its_tab(monkeypatch):
    called = []

    class Res:
        success, verified, error_type, summary, error_message = True, True, "", "", ""

    monkeypatch.setattr("app.agent.executor.run_tool",
                        lambda name, args, confirmed=False: (called.append((name, args)), Res())[1])
    closed, step = youtube_play._close_the_song_replaced("舊的歌 - YouTube", "新的歌", old_tab="42,1,2",
                                                         new_tab="42,1,5")
    assert closed and called == [("browser_close_tab", {"tab_id": "42,1,2"})]
    called.clear()
    closed, step = youtube_play._close_the_song_replaced("舊的歌", "新的歌", old_tab="42,1,5", new_tab="42,1,5")
    assert called == [] or called[0][1].get("title")         # the same tab is never closed by id
