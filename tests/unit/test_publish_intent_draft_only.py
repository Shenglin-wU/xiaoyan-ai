"""賈維斯化 §六: "只產生草稿，不要發布" must be draft_only / preview, NOT cancel_publish."""

from __future__ import annotations

from app.agent import publish_intent as pi


def test_draft_only_not_cancel():
    r = pi.classify("我想在 FB 發文，主題先用最近房地產新聞，但只產生草稿，不要發布")
    assert r["level"] == pi.DRAFT_CONTENT
    assert r["intent"] == "draft_only"
    assert "publish" not in r["requested_actions"]
    assert "fill_editor" not in r["requested_actions"]
    assert "show_preview" in r["requested_actions"]
    auth = r["publish_authorization"]
    assert auth is None or auth.get("explicit") is not True


def test_plain_draft_request_is_draft():
    r = pi.classify("幫我寫一篇貼文草稿，不要發布")
    assert r["level"] == pi.DRAFT_CONTENT
    assert "publish" not in r["requested_actions"]


def test_cancel_only_for_pending_publish():
    # bare 先不要發 with a pending authorized publish -> cancel
    r = pi.classify("先不要發", has_pending_content=True)
    assert r["level"] == pi.CANCEL
    # bare 先不要發 with no draft cue -> cancel (mid-publish hold)
    r2 = pi.classify("先不要發")
    assert r2["level"] == pi.CANCEL


def test_explicit_publish_still_publishes():
    r = pi.classify("把這篇發出去")
    assert r["level"] == pi.PUBLISH and "publish" in r["requested_actions"]
