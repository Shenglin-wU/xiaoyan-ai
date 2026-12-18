"""The publish flow said it would judge, and nothing judged.

Pressing publish on a real platform often raises a second dialog. The commit tool
recognised that and replied 「要依你的發布授權判斷是否繼續」 — and then no code made
that judgement: ``secondary_confirmation_decision`` existed and had no caller
outside its own tests.

Wiring it up exposed the more serious half. Nothing ever produced the two keys it
reads, so a naive call would have returned 「proceed」 for every second screen,
including one carrying a visibility selector — the single case the function exists
to catch. Not knowing what a screen asks is not the same as knowing it asks nothing.
"""
from __future__ import annotations

from app.browser import outcome_verification as ov
from app.safety import external_action_policy as eap

GATED = {"locally_gated": True}


def test_an_uninspected_screen_is_never_waved_through():
    assert eap.secondary_confirmation_decision(GATED, {})["may_proceed"] is False
    assert eap.secondary_confirmation_decision(GATED, {})["reason"] == \
        "secondary_screen_not_inspected"


def test_a_plain_are_you_sure_is_inside_what_was_authorized():
    verdict = eap.secondary_confirmation_decision(GATED, {"options_inspected": True})
    assert verdict["may_proceed"] is True


def test_a_new_choice_stops_it():
    for screen in ({"options_inspected": True, "visibility_choice_required": True},
                   {"options_inspected": True, "new_significant_options": ["誰可以看"]}):
        verdict = eap.secondary_confirmation_decision(GATED, screen)
        assert verdict["may_proceed"] is False
        assert verdict["reason"] == "secondary_screen_adds_significant_option"


def test_the_dialog_reader_reports_what_the_screen_asks():
    # The policy reads these; before this, no code anywhere wrote them.
    for key in ("options_inspected", "new_significant_options",
                "visibility_choice_required", "option_controls"):
        assert key in ov.DIALOGS_JS, key


def test_the_commit_tool_separates_the_two_outcomes(monkeypatch):
    from app.browser import runtime_router
    from app.tools import browser as browser_tools

    def fake(action, payload, timeout=0):
        return {"state": "secondary_confirmation_required", "secondary": SCREEN}

    monkeypatch.setattr(runtime_router, "execute", fake)

    global SCREEN
    SCREEN = {"options_inspected": True}
    inside = browser_tools._commit_action({"authorization_id": "a1"})
    assert inside.error_type == "secondary_confirmation_in_scope"

    SCREEN = {"options_inspected": True, "visibility_choice_required": True}
    asks = browser_tools._commit_action({"authorization_id": "a1"})
    assert asks.error_type == "secondary_confirmation_needs_user"
    assert "沒按" in asks.summary


def test_a_fabricated_authorization_id_decides_nothing():
    # safety.evaluate gates this handler on the LOCAL authorization; the id the model
    # supplies must not be read as one here either.
    source = (__import__("pathlib").Path("app/tools/browser.py")
              .read_text(encoding="utf-8"))
    start = source.index("def _commit_action")
    body = source[start:start + 2000]
    assert "secondary_confirmation_decision" in body
    assert 'authorization_id": payload' not in body


def test_the_loop_revokes_the_publish_when_the_screen_asks_something_new():
    from app.agent import cancellation, loop

    class Result:
        error_type = "secondary_confirmation_needs_user"
        executed = True
        verified = False
        success = False
        data: dict = {}
        verification_evidence: list = []

    ctx = {"publish": {"publish_authorized": True}}
    loop._track_publish(ctx, "conv-secondary", "browser_commit_action", Result())

    assert ctx["publish"]["publish_authorized"] is False
    assert loop._publish_authorized(ctx) is False
    assert cancellation.publish_revoked("conv-secondary") is True
