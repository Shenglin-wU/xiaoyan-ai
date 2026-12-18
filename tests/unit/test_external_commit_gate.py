"""通用化 §七: the generic External Commit Gate enforces fill → confirm → commit for
EVERY high-risk action (publish/send/submit/delete/pay/…), not just Facebook. A plain
affirmative never reaches allow_commit on its own; a low-risk action (search) needs no
second confirmation."""

from __future__ import annotations

from app.agent import commit_flow as cf
from app.agent import external_commit_gate as gate
from app.browser import site_profiles as sp


def test_publish_not_filled_asks_to_fill_first():
    g = gate.evaluate(action_type="publish", content_filled=False,
                      pending_state=cf.DRAFT_APPROVED, profile=sp.FACEBOOK)
    assert g["next_action"] == gate.FILL
    assert g["allow_commit"] is False


def test_publish_filled_but_unconfirmed_requests_confirmation():
    g = gate.evaluate(action_type="publish", content_filled=True,
                      pending_state=cf.EDITOR_FILLED, profile=sp.FACEBOOK)
    assert g["next_action"] == gate.REQUEST_CONFIRMATION
    assert g["allow_commit"] is False
    assert "Facebook" in g["confirmation_question"]


def test_commit_allowed_only_after_explicit_authorization():
    g = gate.evaluate(action_type="publish", content_filled=True,
                      pending_state=cf.COMMIT_AUTHORIZED, commit_authorized=True,
                      profile=sp.FACEBOOK)
    assert g["next_action"] == gate.COMMIT
    assert g["allow_commit"] is True


def test_low_risk_search_needs_no_confirmation():
    g = gate.evaluate(action_type="search", content_filled=True,
                      pending_state=cf.EDITOR_FILLED, profile=sp.GOOGLE_SEARCH)
    assert g["allow_commit"] is True
    assert g["next_action"] == gate.DONE_LOW_RISK


def test_gmail_send_uses_its_own_wording():
    g = gate.evaluate(action_type="send", content_filled=True,
                      pending_state=cf.EDITOR_FILLED, profile=sp.GMAIL)
    assert g["next_action"] == gate.REQUEST_CONFIRMATION
    assert "傳送" in g["confirmation_question"]


def test_591_listing_submit_requires_confirmation():
    g = gate.evaluate(action_type="submit", content_filled=True,
                      pending_state=cf.EDITOR_FILLED, profile=sp.FIVE_NINE_ONE)
    assert g["next_action"] == gate.REQUEST_CONFIRMATION
    assert g["allow_commit"] is False
    assert "591" in g["confirmation_question"]


def test_delete_acts_without_a_fill_step():
    # a destructive action on an existing target still requires confirmation but no fill.
    g = gate.evaluate(action_type="delete", content_filled=False,
                      pending_state=cf.NONE, profile=sp.GENERIC)
    assert g["next_action"] == gate.REQUEST_CONFIRMATION
    assert g["allow_commit"] is False
