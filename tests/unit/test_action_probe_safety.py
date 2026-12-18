"""本輪 §五: the action probe may TRY low-risk discovery actions but NEVER a committing
action (publish/delete/pay/submit/share/invite/confirm), never probes a publish/high-risk
candidate, and is bounded by the §五 budgets.
"""

from __future__ import annotations

from app.browser import action_probe as ap
from app.browser import candidate_classifier as cc


def test_only_allowed_actions_are_probeable():
    for a in ap.ALLOWED:
        assert ap.is_probe_allowed(a) is True
    for a in ap.FORBIDDEN:
        assert ap.is_probe_allowed(a) is False
    # publish is never an allowed probe action
    assert "publish" not in ap.ALLOWED


def test_publish_candidate_never_probed():
    pub = {"candidate_id": "p", "semantic_type": cc.PUBLISH_BUTTON, "risk": "high",
           "probe_allowed": False}
    assert ap.can_probe_candidate(pub) is False
    trig = {"candidate_id": "t", "semantic_type": cc.COMPOSER_TRIGGER, "risk": "low",
            "probe_allowed": True}
    assert ap.can_probe_candidate(trig) is True


def test_next_probe_target_prefers_trigger_skips_attempted_and_publish():
    classified = [
        {"candidate_id": "p", "semantic_type": cc.PUBLISH_BUTTON, "risk": "high", "probe_allowed": False},
        {"candidate_id": "t", "semantic_type": cc.COMPOSER_TRIGGER, "risk": "low", "probe_allowed": True},
        {"candidate_id": "e", "semantic_type": cc.EDITABLE_AREA, "risk": "low", "probe_allowed": True},
    ]
    assert ap.next_probe_target(classified, set())["candidate_id"] == "t"
    assert ap.next_probe_target(classified, {"t"})["candidate_id"] == "e"
    assert ap.next_probe_target(classified, {"t", "e"}) is None  # never returns publish


def test_verify_probe_effect_detects_composer_opening():
    eff = ap.verify_probe_effect({"composer_dialog_visible": False},
                                 {"composer_dialog_visible": True})
    assert eff["effective"] is True
    none = ap.verify_probe_effect({"composer_dialog_visible": True},
                                  {"composer_dialog_visible": True})
    assert none["effective"] is False


def test_budgets_stop_the_loop():
    assert ap.BUDGET["max_probe_attempts"] == 5
    assert ap.should_stop({"probe_attempts": 5})[0] is True
    assert ap.should_stop({"same_page_observations": 2})[0] is True
    assert ap.should_stop({"focus_steps": 40})[0] is True
    assert ap.should_stop({"probe_attempts": 1})[0] is False
