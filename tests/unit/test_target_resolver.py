"""通用 Web Agent §一: target resolver classifies web_app / local_app / pure_chat and,
for a web app, which site to open FIRST. Site-agnostic data catalog; FB / 實價登錄 /
Gmail are just entries."""

from __future__ import annotations

from app.agent import target_resolver as tr


def test_facebook_draft_is_web_app_but_does_not_open():
    # 通用 Web Agent §一: a draft is web_app but action_stage=draft_preview_only, so it
    # must NOT open the site.
    r = tr.resolve("我想在FB發文 幫我打一份稿 關於台灣端午節")
    assert r["target_type"] == tr.WEB_APP
    assert r["platform"] == "facebook"
    assert r["action_stage"] == tr.DRAFT_PREVIEW_ONLY
    assert r["open_target_first"] is False
    assert r["draft_needed"] is True
    assert r["publish_authorized"] is False


def test_conditional_ok_then_publish_records_pending_action():
    r = tr.resolve("我想在FB發文 關於端午節 給我草稿 我說OK再發")
    assert r["action_stage"] == tr.DRAFT_PREVIEW_ONLY
    assert r["open_target_first"] is False
    assert r["pending_after_approval_action"] == "fill_then_confirm_commit"


def test_fill_and_publish_open_the_site():
    fill = tr.resolve("幫我放進 FB 發文框")
    assert fill["action_stage"] == tr.FILL_EDITOR_ONLY and fill["open_target_first"] is True
    pub = tr.resolve("幫我把這篇發佈到 FB")
    assert pub["action_stage"] == tr.PUBLISH_REQUEST and pub["open_target_first"] is True


def test_real_price_query_is_web_app_open_first():
    r = tr.resolve("幫我查實價登錄 桃園市楊梅區中正路附近大樓的實價")
    assert r["target_type"] == tr.WEB_APP
    assert r["target_site"] == "real_price"
    assert r["task_type"] == "real_price_query"
    assert r["action_stage"] == tr.WEB_QUERY
    assert "lvr.land.moi.gov.tw" in r["target_url"]
    assert r["open_target_first"] is True


def test_youtube_and_gmail_resolve():
    assert tr.resolve("幫我播放 YouTube 音樂")["target_site"] == "youtube"
    assert tr.resolve("用 Gmail 寄信給老闆")["target_site"] == "gmail"


def test_platform_name_is_context_not_an_implicit_external_action():
    advice = tr.resolve("FB 已經做了，還有哪些免費又高觸及的推廣平台？")
    opened = tr.resolve("幫我打開 FB")

    assert advice["target_site"] == "facebook"
    assert advice["task_type"] == "general"
    assert opened["task_type"] == "browser_operation"


def test_591_listing_submit_is_web_app_open_first():
    r = tr.resolve("幫我到 591 上架物件，送出前先確認")
    assert r["target_type"] == tr.WEB_APP
    assert r["target_site"] == "591"
    assert r["platform"] == "591"
    assert r["task_type"] == "listing_submit"
    assert r["action_stage"] == tr.WEB_QUERY
    assert r["open_target_first"] is True


def test_local_app_not_web():
    r = tr.resolve("幫我打開記事本")
    assert r["target_type"] == tr.LOCAL_APP
    assert r["open_target_first"] is False


def test_pure_chat():
    r = tr.resolve("你好，你能做什麼？")
    assert r["target_type"] == tr.PURE_CHAT
    assert r["open_target_first"] is False


def test_unknown_site_with_web_cue_is_still_web_app():
    r = tr.resolve("幫我在某個網站填一份報名表單")
    assert r["target_type"] == tr.WEB_APP
    assert r["task_type"] == "form_fill"
