"""FB 審稿後發布的狀態鏈 (任務-FB §一–§六, §十五 A/B/C).

Covers the concrete bug: a reviewed draft + a later "OK" must AUTHORIZE publishing
THIS draft (not be treated as fresh chat that stops at the clipboard), while a
"只擬稿先不要發" task's OK only confirms content, and a changed/expired draft never
carries the approval over.
"""

from datetime import datetime, timedelta, timezone

from app.agent import (confirmation_resolver as cr, pending_action as pa,
                       publish_intent as pi, task_state as tsm, understanding)

_DRAFT = ("【新青安 2.0】這是一篇關於房地產的草稿，內容必須超過四十個字，"
          "才會被視為已實際產生並顯示給使用者的草稿內容。")


def _awaiting_state(*, after_approval=True, draft=_DRAFT, platform="facebook"):
    ts = {"goal": "publish", "entities": {}, "publish_after_approval": after_approval,
          "target_platform": platform}
    return tsm.record_draft_pending(ts, draft_body=draft, target_platform=platform,
                                    publish_after_approval=after_approval)


# --- §一: original intent carries publish_after_approval + platform ---
def test_classify_conditional_publish_sets_after_approval():
    u = pi.classify("幫我寫一篇FB貼文，房地產新青安2.0，我覺得OK再發文")
    assert u["level"] == pi.PREVIEW
    assert u["publish_after_approval"] is True
    assert u["target_platform"] == "facebook"
    # understanding surfaces the same fields
    full = understanding.understand("幫我寫一篇FB貼文，房地產新青安2.0，我覺得OK再發文")
    assert full["publish_after_approval"] is True
    assert full["target_platform"] == "facebook"


def test_draft_only_is_not_after_approval():
    u = pi.classify("幫我擬一篇貼文就好，先不要發")
    assert u["level"] in (pi.PREVIEW, pi.CANCEL, pi.DRAFT_CONTENT)
    assert u["publish_after_approval"] is False


# --- §二: a shown draft creates a durable pending publish ---
def test_record_draft_pending_queues_publish():
    ts = _awaiting_state()
    assert ts["current_stage"] == "awaiting_draft_approval"
    assert ts["pending_action"]["type"] == pa.PUBLISH
    assert ts["draft_content_hash"] == pa.content_hash(_DRAFT)
    assert ts["pending_action"]["target_platform"] == "facebook"


def test_durable_fields_carry_across_followup():
    # A genuine elliptical follow-up must not drop the queued publish.
    prior = _awaiting_state()
    u = understanding.understand("第二個")  # ordinal → follow-up, keeps the task
    built = tsm.build(prior, u, "conv1")
    assert built["pending_action"] is not None
    assert built["draft_body"] == _DRAFT


# --- §三/§十五A: OK after agreed review → authorize publishing this draft ---
def test_scenario_A_ok_authorizes_publish():
    ts = _awaiting_state()
    d = cr.resolve("OK", ts)
    assert d["resolved"] and d["kind"] == cr.AUTHORIZE_PUBLISH
    assert d["authorization"] is not None
    assert d["authorization"]["content_hash"] == pa.content_hash(_DRAFT)
    assert d["draft_body"] == _DRAFT


def test_scenario_A_various_affirmatives():
    ts = _awaiting_state()
    for word in ("OK", "可以", "發吧", "好，發出去", "沒問題", "就這樣"):
        assert cr.resolve(word, ts)["kind"] == cr.AUTHORIZE_PUBLISH, word


# --- §十五B: draft-only task → OK only confirms content, never publishes ---
def test_scenario_B_ok_confirms_content_only():
    ts = _awaiting_state(after_approval=False)
    d = cr.resolve("OK", ts)
    assert d["resolved"] and d["kind"] == cr.CONTENT_CONFIRMED_ONLY
    assert d["authorization"] is None


# --- §六: an edit / changed draft / hold never carries the approval ---
def test_edit_reply_is_not_resolved():
    ts = _awaiting_state()
    d = cr.resolve("幫我把第二段改短一點", ts)
    assert not d["resolved"] and d["kind"] == cr.NOT_RESOLVED


def test_changed_draft_invalidates_pending():
    ts = _awaiting_state()
    ts["draft_body"] = _DRAFT + "（使用者改過的新內容）"  # draft changed underneath
    d = cr.resolve("OK", ts)
    assert not d["resolved"] and d["reason"] == "draft_changed"


def test_expired_pending_is_not_resolved():
    ts = _awaiting_state()
    past = datetime.now(timezone.utc) - timedelta(hours=3)
    ts["pending_action"]["created_at"] = past.isoformat()
    ts["pending_action"]["expires_at"] = (past + timedelta(minutes=60)).isoformat()
    d = cr.resolve("OK", ts)
    assert not d["resolved"] and d["reason"] == "pending_expired_or_consumed"


def test_hold_revokes_pending():
    ts = _awaiting_state()
    d = cr.resolve("先不要發", ts)
    assert d["resolved"] and d["kind"] == cr.REVOKE


def test_ok_without_pending_does_nothing():
    d = cr.resolve("OK", {"goal": "x"})
    assert not d["resolved"] and d["reason"] == "no_pending_publish"


# --- §四: the honest-publishing cardinal rule (click ≠ published; clipboard ≠ filled;
# no completion without verified evidence) is now owned by the single surviving stage
# machine app/browser/external_commit_state.py — see tests/unit/test_external_commit_state.py
# (spinner≠done / only-verified-is-completed / dialog-gone-without-evidence≠completed /
# 下一步≠commit). The redundant app/agent/task_state_machine.py was deleted (2026-06-27). ---


# --- clear_pending consumes the queued publish (no double publish, §六) ---
def test_clear_pending_consumes():
    ts = _awaiting_state()
    cleared = tsm.clear_pending(ts, stage="approved")
    assert cleared["pending_action"]["consumed"] is True
    assert cleared["current_stage"] == "approved"
    # a consumed pending no longer resolves
    assert cr.resolve("OK", cleared)["resolved"] is False
