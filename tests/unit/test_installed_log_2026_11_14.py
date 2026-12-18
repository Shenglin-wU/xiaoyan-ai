"""Installed log, 2026-11-14 (0.1.94): 「幫我播放音樂」 → 「換一首」 → 「原本那一首關閉」.

The owner: 「我要他關，他回覆我沒有播放，但實際上已經播放；他沒有幫我關。而且換一首，應該
原本的就要關閉」. The next song had opened in a new tab while the first went on playing in
another window of the browser (the owner had nine); the tab list and 「close that tab」 read
only the window 小言 worked in, so the first song's tab was 「not there」 and the reply said
it was gone - with 「更正：我其實沒有真的播出來」 appended to a reply that had only said what
was still playing.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from app.agent import completion_claim, executor
from app.agent.skills import youtube_play as yp
from app.browser import runtime_router as rr
from app.browser import tab_strip_reader, youtube_search
from app.browser import windows_uia_bridge as bridge

FIRST = "【無廣告】森林音樂廳裡的高級古典音樂 🌲 Luxury Classical • Timeless Elegance • 睡眠 BGM"
SECOND = "高山咖啡館的晨光鋼琴｜山景、咖啡香與慢節奏早晨 Relaxing Piano Music"


def _tab(title, n=0):
    return {"tab_ref": f"uia-tab:{n}", "title": title, "selected": False, "bounds": [0, 0, 200, 30],
            "protected": False}


@pytest.fixture
def windows(monkeypatch):
    """Two windows of the browser: 小言 works in "A"; the first song plays in "B"."""
    strips = {"A": [_tab(f"(1) {SECOND} - YouTube - 音訊播放中"), _tab("會員中心-591", 1)],
              "B": [_tab("會員中心-591"), _tab(f"(1) {FIRST} - YouTube - 音訊播放中", 1)]}
    pressed = []

    def read_tabs(handle):
        return {"available": True, "full": True, "tabs": [dict(t) for t in strips.get(handle, [])]}

    def close_tab_item(handle, title, **kw):
        pressed.append((handle, title))
        strips[handle] = [t for t in strips[handle] if t["title"] != title]
        return {"success": True}

    monkeypatch.setattr(tab_strip_reader, "read_tabs", read_tabs)
    monkeypatch.setattr(bridge, "close_tab_item", close_tab_item)
    monkeypatch.setattr(rr, "_other_browser_windows", lambda handle: [h for h in strips if h != handle])
    return SimpleNamespace(strips=strips, pressed=pressed)


def test_a_tab_in_another_window_of_the_browser_is_found_and_closed(windows):
    out = rr._close_named_tab("A", {"title": "森林音樂廳"})
    assert out["success"] and out["verified"] and "森林音樂廳" in out["closed"]
    assert windows.pressed == [("B", f"(1) {FIRST} - YouTube - 音訊播放中")]
    assert len(windows.strips["A"]) == 2                      # nothing of the window in use was touched


def test_the_window_in_use_comes_first(windows):
    windows.strips["B"].append(_tab("591 房屋交易", 2))
    out = rr._close_named_tab("A", {"title": "會員中心"})
    assert out["success"] and windows.pressed == [("A", "會員中心-591")]


def test_a_tab_that_is_nowhere_says_every_window_was_looked_in(windows):
    out = rr._close_named_tab("A", {"title": "不存在的頁面"})
    assert not out["success"] and out["error_type"] == "tab_not_found" and "每個視窗" in out["error_message"]


def test_the_same_name_in_two_other_windows_is_asked_about(windows):
    windows.strips["C"] = [_tab(f"{FIRST} - YouTube")]
    out = rr._close_named_tab("A", {"title": "森林音樂廳"})
    assert not out["success"] and out["error_type"] == "ambiguous_tab" and len(out["candidates"]) == 2
    assert not windows.pressed


def test_all_of_them_means_every_window(windows):
    out = rr._close_named_tab("A", {"title": "YouTube", "all": True})
    assert out["success"] and out["closed_count"] == 2 and out["verified"]
    assert {h for h, _t in windows.pressed} == {"A", "B"}


def test_the_tab_list_holds_every_window_of_the_browser(windows):
    out = rr._list_tabs("A")
    assert out["success"] and out["windows"] == 2 and len(out["tabs"]) == 4
    elsewhere = [t for t in out["tabs"] if t.get("in_another_window")]
    assert len(elsewhere) == 2 and any("森林音樂廳" in t["title"] for t in elsewhere)
    assert all(t["tab_ref"].startswith("w2-") for t in elsewhere)


# -- 「換一首」 ---------------------------------------------------------------------------

CANDS = [{"video_id": "v0", "title": FIRST, "length_seconds": 3600},
         {"video_id": "v1", "title": SECOND, "length_seconds": 3600}]


@pytest.fixture
def player(monkeypatch):
    calls = []
    how = {"opened_in": "new_tab", "close_ok": True}

    def run_tool(name, args, **kw):
        calls.append((name, dict(args)))
        if name == "browser_close_tab":
            return SimpleNamespace(success=how["close_ok"], verified=how["close_ok"], summary="已關掉分頁",
                                   error_type="" if how["close_ok"] else how.get("why", "close_not_verified"),
                                   error_message="", data={})
        return SimpleNamespace(success=True, verified=True, error_type="", summary="ok", error_message="",
                               data={"opened_in": how["opened_in"]})

    monkeypatch.setattr(executor, "run_tool", run_tool)
    monkeypatch.setattr(youtube_search, "fetch_results", lambda q, **k: list(CANDS))
    monkeypatch.setattr(youtube_search, "pick_best", lambda cands, **k: cands[0])
    monkeypatch.setattr(yp, "_pick_one_of_the_good", lambda cands, best, **k: cands[0]["video_id"])
    monkeypatch.setattr(yp, "_LAST_PLAY", {})
    yp._remember_play("orb", "音樂", CANDS, "v0", {"music_intent": True})
    return SimpleNamespace(calls=calls, how=how)


def test_the_next_song_in_a_new_tab_closes_the_song_it_replaces(player):
    reply = yp.next_song("orb")
    assert reply["status"] == "已完成" and yp.short_title(SECOND) in reply["friendly_message"]
    closes = [args for name, args in player.calls if name == "browser_close_tab"]
    assert closes == [{"title": "【無廣告】森林音樂廳裡的高級古典音樂 Luxury Classical"}]
    assert "原本那首的分頁我關掉了" in reply["friendly_message"]
    assert "跟我說「暫停」" not in reply["friendly_message"]
    assert [s["tool"] for s in reply["steps"]] == ["browser_navigate", "browser_close_tab"]


def test_a_song_that_replaced_the_old_one_in_its_own_tab_closes_nothing(player):
    player.how["opened_in"] = "current_tab"
    reply = yp.next_song("orb")
    assert not [1 for name, _a in player.calls if name == "browser_close_tab"]
    assert "分頁" not in reply["friendly_message"]


def test_a_tab_that_could_not_be_closed_is_said(player):
    player.how["close_ok"] = False
    reply = yp.next_song("orb")
    assert "沒關成" in reply["friendly_message"] and "關掉了" not in reply["friendly_message"]


def test_a_tab_that_is_already_gone_is_not_called_a_failure(player):
    """The owner closed it, or it was never there: nothing is still playing, so nothing
    is said about it (2026-11-15)."""
    player.how.update(close_ok=False, why="tab_not_found")
    reply = yp.next_song("orb")
    assert "沒關成" not in reply["friendly_message"] and "關掉了" not in reply["friendly_message"]


def test_the_words_never_fit_the_new_song_too():
    assert yp._close_the_song_replaced("工作音樂 精選", "工作音樂 精選 第二集") == (False, None)
    assert yp._tab_words(FIRST) == "【無廣告】森林音樂廳裡的高級古典音樂 Luxury Classical"


# -- what the reply said ------------------------------------------------------------------

def test_saying_what_is_still_playing_is_not_a_claim_of_having_played():
    said = ("BOSS，剛剛看了一下分頁清單，原本「森林音樂廳」的分頁已經不在了（可能換歌時已替換或關閉），"
            "目前只有正在播放的「高山咖啡館的晨光鋼琴」，沒有其他音樂在背景重疊播放囉！")
    assert not completion_claim.claims_playing(said)
    assert completion_claim.correct_unbacked_play(said, media_verified=False) == said
    assert not completion_claim.claims_playing("原本那首已經關掉了，現在還在播放的是高山咖啡館。")
    for claim in ("我現在就為您播放工作音樂。", "已經幫您切換過去並開始播放。", "已幫你播放周杰倫的歌。"):
        assert completion_claim.claims_playing(claim)


def test_the_play_correction_is_for_turns_about_playing():
    from app.agent import router

    assert not router._ASKS_TO_PLAY_RE.search("原本那一首關閉")
    for asked in ("幫我播放音樂", "我想聽歌", "放一首周杰倫", "打開YouTube看新聞"):
        assert router._ASKS_TO_PLAY_RE.search(asked)


def test_a_tool_call_made_by_a_fixed_route_is_in_the_log(monkeypatch, caplog):
    """The installed log held nothing of 「換一首」's page open: only the loop wrote a line
    per tool call."""
    from app.tools import results

    monkeypatch.setattr(executor, "_run_tool", lambda name, args, **how: results.ok("ok", {}, verified=True))
    with caplog.at_level(logging.INFO, logger="app.agent.executor"):
        executor.run_tool("browser_navigate", {"url": "https://example.com/private?q=secret"})
    line = "\n".join(r.getMessage() for r in caplog.records)
    assert "tool browser_navigate ok" in line and "(direct)" in line and "secret" not in line
