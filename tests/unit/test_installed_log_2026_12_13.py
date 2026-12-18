"""What the installed 0.1.101 got wrong between 11-21 and 12-12 (its own records, read only),
and two long-failing tests that were real bugs. Offline: no browser, no model."""

from __future__ import annotations

import pytest

from app.agent import completion_claim, repetition


# ── the keep-it offer ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("said,answer", [
    ("技能市集在哪", ""), ("要我把它記成技能嗎？", ""), ("技能有哪些", ""), ("可以記成技能嗎", ""),
    ("記成技能", "yes"), ("記成一個技能", "yes"), ("不用記成技能", "no"), ("好", "yes")])
def test_asking_with_the_offers_word_is_not_answering_it(said, answer):
    assert repetition.answer_to_offer(said) == answer


@pytest.mark.parametrize("said", ["音量幫我調15%", "把音樂關掉", "待機", "換一首", "把自己的麥克風關掉"])
def test_a_control_said_three_times_is_not_offered_as_a_skill(said):
    """「音量幫我調15%」 said three times became a skill on the answer 「好」 (12-01)."""
    assert not repetition._is_offerable(said)


@pytest.mark.parametrize("said", ["幫我規劃明天台北一日遊，做成 Word 行程表", "整理這週的成交資料",
                                  "幫我寫一則房屋介紹"])
def test_a_real_job_can_still_be_offered(said):
    assert repetition._is_offerable(said)


# ── a promise that waits for the owner ────────────────────────────────────────
def test_asking_for_the_file_then_promising_is_not_corrected():
    said = "東西在桌面還是哪份文件裡？跟我說檔名或直接貼上來，我馬上動手處理。"
    assert completion_claim.correct_unbacked_promise(said, acted=False) == said


def test_a_bare_promise_with_nothing_done_is_still_corrected():
    said = "好的，我馬上幫你整理成表格。"
    assert "更正" in completion_claim.correct_unbacked_promise(said, acted=False)


# ── the next song when the music tab is behind another ────────────────────────
def test_a_youtube_tab_playing_behind_another_is_still_youtube(monkeypatch):
    from app.agent import media_control
    from app.browser import tab_strip_reader
    from app.desktop.drivers import windows_uia

    monkeypatch.setattr(windows_uia, "list_windows", lambda: [
        {"title": "報價單 - Google 試算表 - Google Chrome", "process_name": "chrome.exe", "window_handle": "5"}])
    monkeypatch.setattr(tab_strip_reader, "read_tabs", lambda h: {"tabs": [
        {"title": "報價單 - Google 試算表"},
        {"title": "Classic Rock Playlist - YouTube - 音訊播放中"}]})
    assert media_control._youtube_in_front({"app": "chrome.exe"})
    monkeypatch.setattr(tab_strip_reader, "read_tabs", lambda h: {"tabs": [
        {"title": "Classic Rock Playlist - YouTube"}]})           # YouTube, but nothing playing there
    assert not media_control._youtube_in_front({"app": "chrome.exe"})


# ── music asked for the way people ask ────────────────────────────────────────
@pytest.mark.parametrize("said,query", [
    ("我要聽搖滾樂，時間長一點", "搖滾樂 一小時"),
    ("幫我找一個，搖滾樂時間長一點", "搖滾樂 一小時"),
    ("幫我安靜的播放一首音樂", "安靜的音樂"),
    ("幫我找搖滾樂", "搖滾樂"),
    ("播放搖滾樂", "搖滾樂"),
])
def test_music_is_searched_for_what_was_asked(said, query):
    from app.agent.skills import youtube_play

    assert (youtube_play.build_target(said) or {}).get("query") == query


@pytest.mark.parametrize("said", ["幫我找一下明天的天氣", "幫我找報價單", "幫我找附近的停車場"])
def test_finding_something_else_is_not_music(said):
    from app.agent.skills import youtube_play

    assert youtube_play.build_target(said) is None


def test_music_to_play_is_never_a_google_search(monkeypatch):
    from app.agent import direct_local_tasks

    opened = []
    monkeypatch.setattr(direct_local_tasks, "_navigate", lambda *a, **k: opened.append(a) or {"ok": True})
    assert direct_local_tasks._search_web("幫我找一個，搖滾樂時間長一點") is None
    assert opened == []
