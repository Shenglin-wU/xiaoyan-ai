"""A tab bar drawn by the web page is not a browser tab (2026-12-05, offline).

The fill-only Facebook live run stopped with work_tab_changed and left its own work window
open: 「9 tabs, 1 ours」. The window had ONE browser tab. The other eight were the tab bar of
the account's profile page (role="tab": 貼文 / 關於 / 朋友 / 相片…), which UIA reports with the
same control type as the browser's tabs - and `tab_items_for_window` searched the whole window
by type. One of them is always selected, so the work tab read as 「changed」 the moment the
profile page loaded. The run that ended on the Pages list (no tab bar) closed its window.

Here a made-up UIA tree stands in for Chrome: nothing on this computer is read.
"""

from __future__ import annotations

import pytest

from app.browser import task_binding, windows_uia_bridge as bridge, work_window


class _Found:
    def __init__(self, items):
        self._items = list(items)
        self.Length = len(self._items)

    def GetElement(self, i):
        return self._items[i]


class _Tab:
    def __init__(self, rid, name, selected):
        self.rid, self.CurrentName, self.selected = rid, name, selected

    def GetRuntimeId(self):
        return self.rid

    def GetCurrentPropertyValue(self, _prop):
        return self.selected


class _Doc:
    def __init__(self, tabs, broken=False):
        self.tabs, self.broken = tabs, broken

    def FindAll(self, _scope, _cond):
        if self.broken:
            raise OSError("element not available")
        return _Found(self.tabs)


class _Root:
    def __init__(self, tabs, docs):
        self.tabs, self.docs = tabs, docs

    def FindAll(self, _scope, cond):
        return _Found(self.docs if cond == "document" else self.tabs)


class _Uia:
    def __init__(self, root):
        self.root = root

    def ElementFromHandle(self, _h):
        return self.root

    def CreatePropertyCondition(self, _prop, value):
        return "document" if value == bridge._DOCUMENT_CT else "tab"


BROWSER_TAB = _Tab((42, 1, 7), "我的個人檔案 | Facebook", True)
PAGE_TABS = [_Tab((42, 9, i), name, i == 0)
             for i, name in enumerate(("貼文", "關於", "朋友", "相片", "影片", "打卡", "Reels", "更多"))]


def _install(monkeypatch, root):
    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_uia", lambda: _Uia(root))
    monkeypatch.setattr(bridge, "_node", lambda el, ref: {"ref": ref, "name": el.CurrentName, "role": "tab"})


@pytest.fixture(autouse=True)
def _clean():
    work_window.reset_for_tests()
    task_binding.reset_for_tests()
    yield
    work_window.reset_for_tests()
    task_binding.reset_for_tests()


def test_a_tab_bar_inside_the_page_is_left_out_of_the_browser_tabs(monkeypatch):
    _install(monkeypatch, _Root([BROWSER_TAB] + PAGE_TABS, [_Doc(PAGE_TABS)]))
    got = bridge.tab_items_for_window("100")
    assert [e["tab_id"] for e in got["elements"]] == ["42,1,7"]
    assert got["page_tabs_left_out"] == 8 and got["page_tabs_known"] is True


def test_when_the_page_cannot_be_read_every_tab_still_counts(monkeypatch):
    """The cautious side: an unknown tab is never taken as the task's."""
    _install(monkeypatch, _Root([BROWSER_TAB] + PAGE_TABS, [_Doc(PAGE_TABS, broken=True)]))
    got = bridge.tab_items_for_window("100")
    assert len(got["elements"]) == 9 and got["page_tabs_known"] is False


def _work_window_on(monkeypatch, root, *, tabs_ours=("42,1,7",)):
    _install(monkeypatch, root)
    work_window._WINDOWS["task"] = {"handle": "100", "tabs": list(tabs_ours), "url": "https://www.facebook.com/me",
                                    "site": "facebook.com", "how": work_window.OPENED_BY_TASK}
    monkeypatch.setattr("app.agent.cancellation.active_cancelled", lambda: False)


def test_the_profile_page_tab_bar_does_not_make_the_work_tab_read_as_changed(monkeypatch):
    _work_window_on(monkeypatch, _Root([BROWSER_TAB] + PAGE_TABS, [_Doc(PAGE_TABS)]))
    assert work_window.problem_now("task", "100") == ""


def test_a_real_browser_tab_that_is_not_the_tasks_still_stops_it(monkeypatch):
    """The guard is not loosened: another BROWSER tab in front of the work window stops the task."""
    foreign = _Tab((42, 1, 8), "某個分頁", True)
    mine = _Tab((42, 1, 7), "我的個人檔案 | Facebook", False)
    _work_window_on(monkeypatch, _Root([mine, foreign] + PAGE_TABS, [_Doc(PAGE_TABS)]))
    assert work_window.problem_now("task", "100") == "work_tab_changed"


def test_page_unreadable_still_stops_as_before(monkeypatch):
    _work_window_on(monkeypatch, _Root([BROWSER_TAB] + PAGE_TABS, [_Doc(PAGE_TABS, broken=True)]))
    assert work_window.problem_now("task", "100") == "work_tab_changed"


def test_the_window_holding_only_its_own_browser_tab_is_closed_at_the_end(monkeypatch):
    _work_window_on(monkeypatch, _Root([BROWSER_TAB] + PAGE_TABS, [_Doc(PAGE_TABS)]))
    closed: list = []
    monkeypatch.setattr("app.browser.job_window.close_window", lambda h, **k: closed.append(h) or True)
    monkeypatch.setattr(task_binding, "unbind", lambda key: None)
    got = work_window.close_for_task("task")
    assert got["closed"] is True and (got["tabs"], got["ours"]) == (1, 1) and closed == ["100"]


def test_a_window_with_a_foreign_browser_tab_is_still_left_open(monkeypatch):
    foreign = _Tab((42, 1, 8), "某個分頁", False)
    _work_window_on(monkeypatch, _Root([BROWSER_TAB, foreign] + PAGE_TABS, [_Doc(PAGE_TABS)]))
    monkeypatch.setattr("app.browser.job_window.close_window", lambda h, **k: pytest.fail("closed a window not all ours"))
    monkeypatch.setattr(task_binding, "unbind", lambda key: None)
    got = work_window.close_for_task("task")
    assert {k: got[k] for k in ("closed", "reason", "tabs", "ours", "ours_noted", "unnamed", "page_tabs_left_out")} == {
        "closed": False, "reason": "holds_a_tab_not_ours", "tabs": 2, "ours": 1, "ours_noted": 1,
        "unnamed": 0, "page_tabs_left_out": 8}
