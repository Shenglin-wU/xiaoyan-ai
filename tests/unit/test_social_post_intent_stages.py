"""本輪 §二: a social-post DRAFT request ("我想在FB發文 幫我打一份稿關於台灣端午節")
is draft_preview, publish_authorized=false — never auto-publish.
"""

from __future__ import annotations

from app.agent import publish_intent as pi


def test_fb_draft_request_is_draft_preview_not_publish():
    r = pi.classify("我想在FB發文 幫我打一份稿 關於台灣端午節")
    assert r["level"] == pi.DRAFT_CONTENT
    assert r["intent"] == "social_post_draft"
    assert r["target_platform"] == "facebook"
    assert r["action_stage"] == "draft_preview"
    assert r["publish_authorized"] is False
    assert "publish" not in r["requested_actions"]
    assert "fill_editor" not in r["requested_actions"]


def test_draft_cues_recognised():
    for txt in ("幫我打一份稿", "打份稿", "幫我打稿", "擬一份貼文"):
        r = pi.classify(f"FB {txt} 講端午節")
        assert r["level"] == pi.DRAFT_CONTENT, txt
        assert r["publish_authorized"] is False, txt


def test_explicit_publish_authorized_and_staged():
    r = pi.classify("把這篇發佈到FB")
    assert r["level"] == pi.PUBLISH
    assert r["action_stage"] == "confirm_publish"
    assert r["publish_authorized"] is True
    assert "publish" in r["requested_actions"]


def test_fill_editor_stage():
    r = pi.classify("幫我放進 FB 發文框")
    assert r["level"] == pi.FILL_EDITOR
    assert r["action_stage"] == "fill_editor"
    assert r["publish_authorized"] is False
    assert "publish" not in r["requested_actions"]


def test_conditional_publish_is_not_authorized():
    r = pi.classify("先幫我擬一份FB貼文，我看過OK再發")
    assert r["publish_authorized"] is False
    assert r["action_stage"] in ("draft_preview", "research")
