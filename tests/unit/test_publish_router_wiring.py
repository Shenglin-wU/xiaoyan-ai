"""Router-level wiring of the contextual-approval chain (任務-FB §三, §十五 A/C).

These drive the real router helpers against the (temp) DB so we prove the durable
state actually flows: a queued draft + "OK" no longer rewrites into a free-form
publish prompt. It falls through to the deterministic commit flow (open site → fill
editor → ask final confirmation), so the LLM loop does not improvise browser actions.
"""

from app.agent import (completion_gate, confirmation_resolver as cr, router,
                       task_state as tsm)
from app.db import database

_DRAFT = ("【新青安 2.0】房地產草稿內容，必須超過四十個字才會被視為已產生並顯示的草稿，"
          "這裡再多寫一些字確保長度足夠。")


def _seed_awaiting(conv: str, *, after_approval=True, platform="facebook"):
    ts = tsm.record_draft_pending(
        {"goal": "publish_facebook_post", "publish_after_approval": after_approval,
         "target_platform": platform},
        draft_body=_DRAFT, target_platform=platform, publish_after_approval=after_approval)
    database.save_task_state(conv, ts)
    return ts


def test_router_does_not_rewrite_ok_into_freeform_publish_loop():
    conv = "conv-approve"
    _seed_awaiting(conv)
    out = router._resolve_contextual_approval(conv, "OK")
    assert out is None
    # pending is NOT consumed here. _resolve_commit_flow consumes it only after it
    # starts the deterministic fill path.
    after = database.get_task_state(conv)
    assert after["pending_action"]["consumed"] is False


def test_router_draft_only_ok_is_content_reply():
    conv = "conv-draftonly"
    _seed_awaiting(conv, after_approval=False)
    out = router._resolve_contextual_approval(conv, "OK")
    assert out is not None and out[0] == "reply"
    # an honest, non-publishing acknowledgement
    assert "不會" in out[1] and "發" in out[1]


def test_router_hold_revokes():
    conv = "conv-hold"
    _seed_awaiting(conv)
    out = router._resolve_contextual_approval(conv, "先不要發")
    assert out is not None and out[0] == "reply"
    after = database.get_task_state(conv)
    assert after["pending_action"]["consumed"] is True
    assert after["publish_after_approval"] is False


def test_router_no_state_no_resolution():
    assert router._resolve_contextual_approval("conv-empty", "OK") is None


# --- §十五C: clipboard copy must NOT complete a publish task ---
def test_clipboard_does_not_complete_publish_task():
    actions = ["fill_editor", "publish", "verify_publication"]
    # Even with content filled + authorized, no verified publication → not done.
    ev = {"publish_authorized": True, "content_in_editor": True,
          "correct_editor_target": True, "publish_action_executed": False}
    gate = completion_gate.evaluate(actions, ev)
    assert gate["goal_completed"] is False
    assert gate["next_action"] in ("publish", "verify_or_recover")
    # Only a real verified publication completes it.
    ev2 = dict(ev, publish_action_executed=True, publication_verified=True,
               publication_evidence=["post_url"])
    assert completion_gate.evaluate(actions, ev2)["goal_completed"] is True


def test_record_draft_persisted_then_resolves_end_to_end():
    conv = "conv-e2e"
    # Simulate the draft-preview turn finishing: a PREVIEW understanding + a DONE
    # result with a substantial draft body.
    u = {"content_task_level": "preview_before_publish", "publish_after_approval": True,
         "target_platform": "facebook"}
    result = {"status": "已完成", "friendly_message": _DRAFT}
    ts = tsm.build({}, {"goal": "x", "publish_after_approval": True,
                        "target_platform": "facebook"}, conv)
    ts = router._record_draft_if_preview(ts, u, result)
    database.save_task_state(conv, ts)
    assert database.get_task_state(conv)["current_stage"] == "awaiting_draft_approval"
    # now the contextual OK resolves to publish
    assert cr.resolve("OK", database.get_task_state(conv))["kind"] == cr.AUTHORIZE_PUBLISH
