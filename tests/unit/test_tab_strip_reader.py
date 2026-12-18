"""Tab strip reader: the selected visible tab must be identified from the window title.

Without this, a full UIA tab tree with every tab marked selected=False makes callers
treat the first tab as foreground, even when the user is visibly on Facebook.
"""

from __future__ import annotations

from app.browser import tab_strip_reader as tsr


def test_full_tree_marks_selected_tab_from_window_title(monkeypatch):
    monkeypatch.setattr("app.browser.windows_uia_bridge.elements_for_window",
                        lambda handle: {"available": True, "full_tree": True,
                                        "elements": [
                                            {"role": "tabitem", "name": "LINE Creators Market",
                                             "bounds": [0, 0, 100, 20]},
                                            {"role": "tabitem", "name": "(2) Facebook",
                                             "bounds": [101, 0, 220, 20]},
                                        ]})
    monkeypatch.setattr("app.desktop.drivers.windows_uia.window_info",
                        lambda hwnd: {"title": "(2) Facebook - Google Chrome"})

    r = tsr.read_tabs("123")
    assert r["available"] is True
    assert r["full"] is True
    assert r["tabs"][0]["selected"] is False
    assert r["tabs"][1]["selected"] is True
    assert r["tabs"][1]["probable_domain"] == "facebook.com"


def test_a_tab_the_browser_marked_is_still_the_one_in_front(monkeypatch):
    """Live, 2026-11-11: the browser adds its own notes to a tab's NAME (「- 音訊播放中」,
    「- 高記憶體用量 - 917 MB」) that the window's title does not carry. The playing tab in
    front read as 「not selected」, so the playback check never saw its mark and fell back
    to the slow look."""
    monkeypatch.setattr("app.browser.windows_uia_bridge.tab_items_for_window", lambda handle: {"elements": []})
    monkeypatch.setattr("app.browser.windows_uia_bridge.elements_for_window",
                        lambda handle: {"available": True, "full_tree": True, "elements": [
                            {"role": "tabitem", "name": "(19) Facebook - 高記憶體用量 - 917 MB",
                             "bounds": [0, 0, 100, 20]},
                            {"role": "tabitem", "name": "晨光鋼琴 Relaxing Piano Music - YouTube - 音訊播放中",
                             "bounds": [101, 0, 220, 20]}]})
    monkeypatch.setattr("app.desktop.drivers.windows_uia.window_info",
                        lambda hwnd: {"title": "晨光鋼琴 Relaxing Piano Music - YouTube - Google Chrome"})
    tabs = tsr.read_tabs("123")["tabs"]
    assert [t["selected"] for t in tabs] == [False, True]
    assert tsr.without_tab_notes("會員中心-591 - 閒置分頁 - 已釋出 244 MB") == "會員中心-591"
    assert tsr.without_tab_notes("周杰倫 - 稻香 - YouTube") == "周杰倫 - 稻香 - YouTube"   # a title's own dashes stay


def test_the_tabs_own_word_wins_over_the_title(monkeypatch):
    """A tab named 「Google」 is inside the title of every Google page's window: when the
    tabs say which one is selected, only that one is."""
    monkeypatch.setattr("app.browser.windows_uia_bridge.tab_items_for_window",
                        lambda handle: {"available": True, "full_tree": True, "elements": [
                            {"role": "tabitem", "name": "Google", "bounds": [0, 0, 100, 20], "selected": False},
                            {"role": "tabitem", "name": "Google 地圖", "bounds": [101, 0, 220, 20],
                             "selected": True}]})
    monkeypatch.setattr("app.desktop.drivers.windows_uia.window_info",
                        lambda hwnd: {"title": "Google 地圖 - Google Chrome"})
    assert [t["selected"] for t in tsr.read_tabs("123")["tabs"]] == [False, True]


def test_the_playback_check_reads_the_front_tabs_mark(monkeypatch):
    from app.browser import runtime_router as rr

    says_playing = rr._front_tab_says_playing.real         # the real reader, not the unit-test stand-in
    monkeypatch.setattr(rr, "_window_we_work_in", lambda: {"window_handle": "123"})
    tabs = [{"title": "某首歌 - YouTube - 音訊播放中", "selected": False},
            {"title": "Facebook", "selected": True}]
    monkeypatch.setattr(tsr, "read_tabs", lambda handle: {"tabs": tabs})
    assert says_playing() is False                         # another tab's music is not this tab's
    tabs[0]["selected"], tabs[1]["selected"] = True, False
    assert says_playing() is True
