"""The owner tested by voice on 2026-11-05 afternoon; each test is one thing the log showed.

Calendar: 「明天晚上七點提醒我」 booked 「提醒事項」, then the answer booked a second one.
Voice: a 23-character sentence said fast was dropped as background noise; 「去客戶家」
was heard 「電腦去五大個家」. Facebook: one post opened three Facebook tabs, the post
with no topic was answered 「內容還沒完整放進發文框」, 「幫我補最近AI的新聞」 came back
as a news list, 「停止發布」 was not a stop, 「繼續關掉」 / 「幫我關掉吧」 asked the same
question three times. News: every headline in the orb showed as its address.
"""

from __future__ import annotations

import pytest

from app.agent import confirmation_resolver as cr
from app.agent import interrupt_intent, loop, router_news
from app.voice import transcript_filter


# ── calendar / reminders ────────────────────────────────────────────────────────
@pytest.mark.parametrize("task", ["", "提醒事項", "提醒", "事情"])
def test_a_reminder_with_nothing_to_remind_of_asks_first(task):
    from app.agent import executor

    res = executor.run_tool("reminder_create", {"task": task, "when": "明天晚上七點"})
    assert not res.success and res.error_type == "missing_task"


def test_a_visit_is_a_calendar_event():
    from app.tools import registry

    registry.ensure_loaded()
    cal = registry.get("calendar_add_event").description
    rem = registry.get("reminder_create").description
    assert "拜訪客戶" in cal and "記錄行程" in cal
    assert "calendar_add_event" in rem


# ── voice ───────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("said", ["我明天晚上七點要去客戶家你七點的時候跟我講一聲",
                                  "明天 晚上 七點 要去 客戶家 你 到時候 跟我 講一聲 好嗎"])
def test_a_long_sentence_said_fast_is_not_noise(said):
    assert not transcript_filter.looks_like_noise(said)


def test_noise_heard_as_single_characters_still_is():
    assert transcript_filter.looks_like_noise("嗯 啊 那 個 好 的 對 喔 是 嗯 啊 這 樣 我 你 的 了 吧 呢 哦")


def test_the_ear_is_told_what_xiaoyan_just_asked(monkeypatch):
    from app.orb import cloud_stt

    cloud_stt.note_reply("BOSS，請問明天晚上七點要提醒您做什麼事呢？")
    assert "明天晚上七點要提醒您做什麼事" in cloud_stt._prompt("小言")
    monkeypatch.setitem(cloud_stt._LAST_REPLY, "at", 0.0)
    assert "小言剛剛對使用者說" not in cloud_stt._prompt("小言")


# ── Facebook post ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("reply", ["繼續關掉", "幫我關掉吧", "快點", "繼續吧"])
def test_the_actions_own_verb_after_a_go_ahead_is_a_yes(reply):
    assert cr.reply_kind(reply, "關掉瀏覽器分頁：Facebook") == cr.YES


@pytest.mark.parametrize("reply", ["幫我上傳", "幫我寫一封信"])
def test_another_verb_is_still_not_a_yes(reply):
    assert cr.reply_kind(reply, "關掉瀏覽器分頁：Facebook") != cr.YES


@pytest.mark.parametrize("said", ["停止發布", "取消發布", "停止發文", "停止發布，FB頁面關掉"])
def test_stopping_the_post_is_a_stop(said):
    c = interrupt_intent.classify(said)
    assert c["is_interrupt"] and c["reason"] == "cancel_publish"


def test_a_post_with_no_topic_keeps_the_question():
    assert loop._asks_what_to_post("BOSS，這篇想發什麼內容呢？", [])
    assert not loop._asks_what_to_post("BOSS，這篇想發什麼內容呢？", ["已經打好的一段很長的貼文內容"])
    assert not loop._asks_what_to_post("已經放進發文框了。", [])


@pytest.mark.parametrize("said, more", [("幫我補最近AI的新聞", True), ("把AI新聞加上去", True),
                                        ("幫我查今天的科技新聞", False)])
def test_adding_news_to_a_post_is_not_a_news_list(said, more):
    assert router_news.asks_for_more_than_a_list(said) is more


def test_a_tab_xiaoyan_opened_for_the_site_is_reused(monkeypatch):
    from app.browser import existing_browser_executor as ex
    from app.browser import runtime_router as rr

    ex.note_opened("https://www.facebook.com", "Facebook")
    monkeypatch.setattr(rr, "_front_tab_address", lambda h: "https://www.facebook.com/")
    monkeypatch.setattr(rr.uia, "verify_foreground", lambda h: {"window_title": "Facebook"})
    out = rr._reuse_our_front_tab("h", "https://www.facebook.com")
    assert out and out["reused_tab"]
    navigated = []
    monkeypatch.setattr(rr.uia, "open_url", lambda h, u, same_tab=False: navigated.append((u, same_tab))
                        or {"success": True, "window_title": "Facebook"})
    out = rr._reuse_our_front_tab("h", "https://www.facebook.com/me")
    assert out and navigated == [("https://www.facebook.com/me", True)]


def test_a_site_xiaoyan_did_not_open_or_is_not_in_front_gets_a_new_tab(monkeypatch):
    from app.browser import existing_browser_executor as ex
    from app.browser import runtime_router as rr

    monkeypatch.setattr(ex, "_OPENED_BY_US", {})
    monkeypatch.setattr(rr, "_front_tab_address", lambda h: "https://www.facebook.com/")
    assert rr._reuse_our_front_tab("h", "https://www.facebook.com") is None   # the owner's own tab
    ex.note_opened("https://www.facebook.com", "Facebook")
    monkeypatch.setattr(rr, "_front_tab_address", lambda h: "https://www.youtube.com/")
    assert rr._reuse_our_front_tab("h", "https://www.facebook.com") is None   # another site in front
    # The owner's own tab of the same site, beside the one 小言 opened (review, 2026-11-07).
    monkeypatch.setattr(rr, "_front_tab_address", lambda h: "https://www.facebook.com/messages/t/1")
    monkeypatch.setattr(rr.uia, "verify_foreground", lambda h: {"window_title": "Messenger | Facebook"})
    assert rr._reuse_our_front_tab("h", "https://www.facebook.com") is None


def test_sites_under_one_country_ending_are_not_one_site():
    from app.browser import existing_browser_executor as ex

    ex.note_opened("https://news.ltn.com.tw/news/1", "新聞")
    assert not ex.same_site("https://www.cathaybk.com.tw", "https://www.591.com.tw")
    assert not ex.opened_lately("https://www.591.com.tw")
    assert ex.same_site("https://sale.591.com.tw/x", "https://www.591.com.tw")


# ── news in the orb ─────────────────────────────────────────────────────────────
def test_a_news_headline_is_the_link():
    from app.orb.app import blocks_to_lines

    blocks = [{"type": "news_list", "items": [
        {"headline": "台灣主權AI答學測「正確率不到6成」吳誠文：訓練語料受限", "url": "https://news.google.com/a",
         "source": "Yahoo新聞"}]}]
    _lines, chips = blocks_to_lines(blocks)
    label, url = chips[0]
    assert "台灣主權AI答學測「正確率不到6成」吳誠文：訓練語料受限" in label and "Yahoo新聞" in label
    assert url == "https://news.google.com/a" and "news.google" not in label


# ── second half of the session: Threads, closing tabs, recording ────────────────
def test_a_post_said_to_be_out_before_the_press_is_never_shown_or_kept():
    from app.agent import completion_claim as cc

    false_claim = "BOSS，文章已經成功在 Threads 發布上線了！"
    assert cc.claims_published(false_claim)
    assert cc.shown_before_unchecked_claims("我找到發布按鈕了。" + false_claim) == "我找到發布按鈕了。"
    assert "還沒有發出去" in cc.correct_unbacked_publish(false_claim, publication_verified=False)
    assert cc.correct_unbacked_publish(false_claim, publication_verified=True) == false_claim
    for honest in ("內容已經填好，說一聲發布我就送出。", "還沒發布，內容在發文框", "已經準備好可以發布了"):
        assert not cc.claims_published(honest)


def test_early_speech_never_says_a_post_went_out():
    check = loop._early_speech_check([{"tool": "browser_find_primary_commit_action", "success": True}],
                                     {"requested_actions": ["research"]}, "")
    assert check is not None and not check("文章已經成功在 Threads 發布上線了！")


@pytest.mark.parametrize("tab", ["Facebook", "付款頁面", "YouTube"])
def test_closing_a_tab_is_not_asked(tab):
    from app.agent import safety

    v = safety.evaluate("browser_close_tab", {"tab": tab, "all": True})
    assert v["risk"] == "low" and not v["requires_confirmation"]


def test_stop_stops_a_background_recording(monkeypatch):
    from app.agent import executor, interrupt_controller
    from app.tools import screen_air
    from app.tools.results import ToolResult

    calls = []
    monkeypatch.setattr(screen_air, "recording", lambda: True)
    monkeypatch.setattr(executor, "run_tool", lambda name, args, **k: calls.append((name, args)) or ToolResult(
        success=True, executed=True, verified=True, summary="已停止錄影：x.mp4"))
    out = interrupt_controller.handle("c_rec", "停")
    assert calls == [("screen_record", {"action": "stop"})] and "已停止錄影" in out["reply"]
