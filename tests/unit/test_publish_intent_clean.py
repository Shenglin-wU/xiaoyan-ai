from app.agent import publish_intent as pi


def test_fb_fathers_day_draft_then_ok_is_preview_not_publish():
    r = pi.classify("幫我在FB發文 關於父親節 先打草稿給我看 我說OK再幫我發文")

    assert r["level"] == pi.PREVIEW
    assert r["target_platform"] == "facebook"
    assert r["publish_after_approval"] is True
    assert "show_preview" in r["requested_actions"]
    assert "publish" not in r["requested_actions"]


def test_real_estate_latest_news_draft_for_fb_requires_research_preview():
    r = pi.classify("幫我找最近房地產新聞，整理成 FB 貼文草稿，先給我看，OK 再發")

    assert r["level"] == pi.PREVIEW
    assert r["target_platform"] == "facebook"
    assert r["publish_after_approval"] is True
    assert r["requested_actions"] == ["research", "compose", "show_preview"]


def test_pending_ok_authorizes_same_draft_publish():
    r = pi.classify("OK", has_pending_content=True)

    assert r["level"] == pi.PUBLISH
    assert r["publish_authorization"]["explicit"] is True
    assert r["requested_actions"] == ["fill_editor", "publish", "verify_publication"]


def test_draft_with_do_not_publish_is_draft_not_cancel():
    r = pi.classify("幫我打一份端午節貼文草稿，先不要發")

    assert r["level"] == pi.DRAFT_CONTENT
    assert "publish" not in r["requested_actions"]


def test_publish_command_without_preview_is_explicit_publish():
    r = pi.classify("把這篇貼文發到 FB")

    assert r["level"] == pi.PUBLISH
    assert r["target_platform"] == "facebook"
    assert r["publish_authorized"] is True


def test_legacy_mojibake_tokens_do_not_trigger_publish_flow():
    for text in ("蝡", "皞", "銝", "霈", "?澆"):
        r = pi.classify(text)
        assert r["level"] is None
