"""Draft-preview tests (開發指令 §十七-§二十): '先擬稿，我看過 OK 再發' must stop at a
SHOWN draft — never open Facebook, fill, or publish."""

from app.agent import completion_gate, draft_preview_gate, publish_intent, understanding


def test_review_then_publish_is_draft_not_publish():
    c = publish_intent.classify("我想在FB發文，關於最近房地產資訊，先幫我擬稿，我看過OK再發文")
    assert c["level"] == publish_intent.PREVIEW
    assert c["intent"] == "research_and_draft_for_review"
    # NOT authorized to publish, and never fills the editor
    assert c["publish_authorization"]["explicit"] is False
    assert "publish" not in c["requested_actions"]
    assert "fill_editor" not in c["requested_actions"]
    assert "show_preview" in c["requested_actions"]


def test_explicit_publish_still_authorizes():
    c = publish_intent.classify("把剛才那篇發出去")
    assert c["level"] == publish_intent.PUBLISH
    assert c["publish_authorization"]["explicit"] is True


def test_plain_draft_shows_preview():
    c = publish_intent.classify("幫我擬一篇 FB 草稿")
    assert c["level"] in (publish_intent.DRAFT_CONTENT, publish_intent.PREVIEW)
    assert "show_preview" in c["requested_actions"]
    assert "publish" not in c["requested_actions"]


def test_completion_gate_blocks_until_draft_visible():
    actions = ["research", "compose", "show_preview"]
    # composed but NOT rendered/visible → not complete, must render the preview
    g1 = completion_gate.evaluate(actions, {"research_done": True, "content_composed": True,
                                            "draft_composed": True})
    assert g1["goal_completed"] is False
    assert g1["next_action"] == "render_draft_preview"
    # composed AND rendered AND visible → complete (without publishing)
    g2 = completion_gate.evaluate(actions, {"research_done": True, "draft_composed": True,
                                            "draft_preview_rendered": True,
                                            "draft_visible_to_user": True})
    assert g2["goal_completed"] is True


def test_draft_gate_evidence_from_reply_needs_article_card():
    # a bare "文章已經填好了" with no card is NOT a visible draft
    ev = draft_preview_gate.draft_evidence_from_reply("文章已經填好了", [])
    assert ev["draft_visible_to_user"] is False
    # an article content card makes it visible
    blocks = [{"type": "content", "title": "房市觀察", "blocks": []}]
    ev2 = draft_preview_gate.draft_evidence_from_reply("這是草稿", blocks)
    assert ev2["draft_preview_rendered"] and ev2["draft_visible_to_user"]


def test_understanding_marks_draft_review_level():
    u = understanding.understand("先幫我擬稿，我看過OK再發文")
    assert u["content_task_level"] == publish_intent.PREVIEW
    auth = u.get("publish_authorization") or {}
    assert auth.get("explicit") is False
