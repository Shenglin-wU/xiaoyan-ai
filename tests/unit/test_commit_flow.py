"""通用化 §一/§五: the generic pending-state machine — "OK" means different things at
different states, and never blindly authorizes a commit. Site-agnostic."""

from __future__ import annotations

from app.agent import commit_flow as cf


def test_ok_on_draft_preview_approves_draft_only():
    d = cf.interpret_reply(cf.DRAFT_PREVIEW, "OK")
    assert d["semantic"] == cf.DRAFT_CONFIRMED
    assert d["commit_authorized"] is False
    assert d["next_state"] == cf.DRAFT_APPROVED


def test_ok_on_editor_filled_still_needs_commit_confirmation():
    d = cf.interpret_reply(cf.EDITOR_FILLED, "可以")
    assert d["semantic"] == cf.CONTENT_CONFIRMED_NEEDS_COMMIT_CONFIRM
    assert d["commit_authorized"] is False
    assert d["next_state"] == cf.COMMIT_CONFIRMATION_REQUIRED


def test_ok_only_authorizes_at_commit_confirmation_required():
    d = cf.interpret_reply(cf.COMMIT_CONFIRMATION_REQUIRED, "確定送出")
    assert d["semantic"] == cf.COMMIT_NOW_AUTHORIZED
    assert d["commit_authorized"] is True
    assert d["next_state"] == cf.COMMIT_AUTHORIZED


def test_hold_and_negative_revoke_anywhere():
    for state in (cf.DRAFT_PREVIEW, cf.EDITOR_FILLED, cf.COMMIT_CONFIRMATION_REQUIRED):
        assert cf.interpret_reply(state, "先不要發")["semantic"] == cf.HELD
        assert cf.interpret_reply(state, "不對，改一下")["semantic"] == cf.HELD


def test_no_pending_state_is_not_resolved():
    assert cf.interpret_reply(cf.NONE, "OK")["semantic"] == cf.NOT_RESOLVED
    # a non-affirmative reply at a pending state is also not resolved (normal chat).
    assert cf.interpret_reply(cf.DRAFT_PREVIEW, "幫我查一下天氣")["semantic"] == cf.NOT_RESOLVED


def test_next_state_after_fill_requires_verification():
    assert cf.next_state_after_fill(verified=True) == cf.EDITOR_FILLED
    assert cf.next_state_after_fill(verified=False) == cf.DRAFT_APPROVED
