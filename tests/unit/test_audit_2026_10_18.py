"""Advertised sentences that did not work, measured live on 2026-10-18."""

from __future__ import annotations


def test_a_table_in_a_reply_becomes_one_line_per_row():
    from app.agent import response_formatter as rf

    text = "班次：\n\n| 車次 | 桃園發車 | 台中抵達 |\n| :--- | :---: | :---: |\n| 0502 | 06:49 | 07:27 |"
    out = rf.format_reply(text)
    assert "|" not in out["display_text"]
    assert any(b.get("type") == "list" and b["items"] == ["0502：桃園發車 06:49、台中抵達 07:27"]
               for b in out["content_blocks"])


def test_a_question_about_what_a_page_shows_is_read_not_just_opened():
    from app.agent import understanding as u

    assert u.understand("打開 Google 地圖看從桃園火車站開車到台北101要多久", {}).get("answer_on_screen") is False
    assert u.understand("打開Google地圖看最新路況", {}).get("answer_on_screen") is True


def test_a_dated_or_duplicate_file_search_goes_to_the_dated_tools():
    from app.agent import local_file_intent as lfi
    from app.agent.skills import file_browse

    assert not lfi.parse("找一下我上週下載的報價單").matched
    assert not lfi.parse("找出圖片資料夾裡重複的照片").matched
    assert not file_browse._eligible("找一下我上週下載的報價單")


def test_booking_a_report_or_recalling_is_not_a_live_lookup():
    from app.agent import freshness

    assert freshness.classify("每天早上七點跟我報桃園天氣")["tier"] == "C"
    assert freshness.classify("我剛剛問過你哪個城市的天氣？")["tier"] == "C"
    assert freshness.classify("明天桃園天氣如何")["tier"] == "A"


def test_a_news_follow_up_steps_aside_for_a_named_file():
    from app.agent import router_news

    assert router_news.asks_for_more_than_a_list("把文件資料夾的社區中秋晚會通知.docx 摘要成三個重點")
    assert not router_news.asks_for_more_than_a_list("我只要標題和摘要")


def test_a_browser_bubble_is_not_the_browser_window():
    from app.browser import system_browser_discovery as d

    assert d.is_main_window({"title": "新分頁 - Google Chrome"})
    assert not d.is_main_window({"title": "近期下載記錄"})
    assert d._is_test_window({"title": "近期下載記錄", "process_name": "chrome.exe"})


def test_telling_the_owner_they_can_play_it_is_not_a_claim_of_playing():
    from app.agent import completion_claim as c

    assert not c.claims_playing("歌曲已經存好，您可以直接開啟播放聆聽！")
    assert c.claims_playing("已經幫你播放周杰倫的晴天了。")
