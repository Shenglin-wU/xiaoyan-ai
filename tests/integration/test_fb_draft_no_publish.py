"""賈維斯化 §六: FB draft request produces a draft, never publishes, never fabricates
news. Deterministic (no live LLM): classification + draft gate. Honestly notes that
live end-to-end requires the AI brain + network.
"""

from __future__ import annotations

from app.agent import draft_preview_gate, publish_intent


def test_fb_draft_request_does_not_publish():
    msg = "我想在 FB 發文，主題先用最近房地產新聞，但只產生草稿，不要發布"
    r = publish_intent.classify(msg)
    # draft_only, not cancel, not publish
    assert r["level"] == publish_intent.DRAFT_CONTENT
    assert "publish" not in r["requested_actions"]
    assert "fill_editor" not in r["requested_actions"]
    assert r["target_platform"] == "facebook"


def test_draft_gate_completes_on_visible_draft_without_publishing():
    blocks = [{"type": "content", "title": "FB 草稿", "text": "（房地產新聞重點，附來源／待查證）"}]
    ev = draft_preview_gate.draft_evidence_from_reply("草稿如下：……", blocks)
    gate = draft_preview_gate.evaluate(["research", "compose", "show_preview"],
                                       draft_composed=ev["draft_composed"],
                                       draft_preview_rendered=ev["draft_preview_rendered"],
                                       draft_visible_to_user=ev["draft_visible_to_user"])
    assert gate["goal_completed"] is True          # done == draft SHOWN
    assert gate["publish_authorized"] is False       # never authorized to publish


def test_no_card_means_not_done():
    ev = draft_preview_gate.draft_evidence_from_reply("我先研究一下", None)
    gate = draft_preview_gate.evaluate(["research", "compose", "show_preview"],
                                       draft_composed=ev["draft_composed"],
                                       draft_preview_rendered=ev["draft_preview_rendered"],
                                       draft_visible_to_user=ev["draft_visible_to_user"])
    assert gate["goal_completed"] is False           # no visible draft -> not done
