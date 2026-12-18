"""One element that vanishes mid-read no longer aborts the whole page read.

UIA answers a property of an element that has just gone with UIA_E_ELEMENTNOTAVAILABLE
(0x80040201, which Windows words 「事件無法啟動任何訂閱者」). _node read the name and the
enabled / focus flags unguarded (getattr's default only covers a missing attribute), so a
page still loading or writing an answer lost its whole read: 44 window reads in the dev
log fell back to Win32 child controls during the ChatGPT / Claude runs (2026-11-09).
"""

from __future__ import annotations

from types import SimpleNamespace

from app.browser import windows_uia_bridge as bridge


class _Gone(Exception):
    pass


class _Element:
    def __init__(self, name, gone=False):
        self._name, self._gone = name, gone
        self.CurrentControlType = 50000            # button
        self.CurrentBoundingRectangle = SimpleNamespace(left=0, top=0, right=10, bottom=10)
        self.CurrentIsOffscreen = False
        self.CurrentAutomationId = ""

    @property
    def CurrentName(self):
        if self._gone:
            raise _Gone("(-2147220991, '事件無法啟動任何訂閱者')")
        return self._name

    @property
    def CurrentIsEnabled(self):
        if self._gone:
            raise _Gone("gone")
        return True


class _Array:
    def __init__(self, items):
        self._items = items
        self.Length = len(items)

    def GetElement(self, i):
        return self._items[i]


def test_a_vanished_element_is_skipped_and_the_rest_is_read(monkeypatch):
    items = [_Element("搜尋"), _Element("", gone=True), _Element("傳送")]
    root = SimpleNamespace(FindAll=lambda scope, cond: _Array(items))
    iuia = SimpleNamespace(ElementFromHandle=lambda h: root, CreateTrueCondition=lambda: None)
    monkeypatch.setattr(bridge, "_uia", lambda: iuia)
    out = bridge._read_uia_tree("123")
    assert [e["name"] for e in out["elements"]] == ["搜尋", "傳送"]
    assert bridge._node(items[1], "uia:1") is None


def test_a_refused_page_read_is_asked_again(monkeypatch):
    calls = []

    def read(handle, max_elements=400):
        calls.append(1)
        if len(calls) == 1:
            raise _Gone("(-2147220991, '事件無法啟動任何訂閱者')")
        return {"available": True, "full_tree": True, "elements": [{"name": "傳送"}]}

    monkeypatch.setattr(bridge, "full_tree_available", lambda: True)
    monkeypatch.setattr(bridge, "_read_uia_document_tree", read)
    monkeypatch.setattr(bridge, "logger_warn", lambda msg: None)
    out = bridge.page_elements_for_window("123", settle_s=0)
    assert out["elements"] and len(calls) == 2
