"""Generic external-commit state machine tests (work-package G, §9).

A click that merely changes the DOM must NOT be read as 'published'; 下一步/繼續
is an intermediate step, not the commit; a spinner is publishing; only verified
evidence is `completed`.
"""

from app.browser import external_commit_state as ecs


def test_no_content_is_draft_ready():
    s = ecs.classify_stage({})
    assert s["stage"] == ecs.DRAFT_READY
    assert s["next_action"] == "fill_editor"
    assert s["verified"] is False


def test_content_in_editor_seeks_commit():
    s = ecs.classify_stage({"content_present": True, "editor_detected": True})
    assert s["stage"] == ecs.EDITOR_FILLED
    assert s["next_action"] == "find_commit_action"


def test_primary_commit_button_ready():
    s = ecs.classify_stage({"content_present": True, "editor_detected": True,
                            "commit_candidates": [{"name": "發布", "confidence": 0.95,
                                                   "visible": True, "enabled": True}]})
    assert s["stage"] == ecs.COMMIT_CANDIDATE_FOUND
    assert s["next_action"] == "commit_action"


def test_intermediate_step_is_not_commit():
    # 下一步 must NOT be treated as the final publish.
    s = ecs.classify_stage({"content_present": True, "editor_detected": True,
                            "intermediate_actions": [{"name": "下一步"}]})
    assert s["stage"] == ecs.INTERMEDIATE_STEP
    assert s["next_action"] == "continue_intermediate_step"
    assert s["verified"] is False


def test_secondary_confirmation_stage():
    s = ecs.classify_stage({"secondary_confirmation": True,
                            "commit_candidates": [{"name": "發布", "confidence": 0.9,
                                                   "visible": True, "enabled": True}]})
    assert s["stage"] == ecs.SECONDARY_CONFIRMATION
    assert s["next_action"] == "handle_secondary_confirmation"


def test_spinner_is_submitting_not_done():
    s = ecs.classify_stage({"submitting": True})
    assert s["stage"] == ecs.SUBMITTING
    assert s["verified"] is False


def test_only_verified_evidence_is_completed():
    s = ecs.classify_stage({"publication": {"verified": True, "evidence": ["post_url"]}})
    assert s["stage"] == ecs.COMPLETED
    assert s["verified"] is True


def test_dialog_disappeared_without_evidence_is_not_completed():
    # editor cleared alone (one weak signal) is not verified → not completed.
    pub = {"verified": False, "evidence": ["editor_cleared"]}
    s = ecs.classify_stage({"publication": pub, "content_present": True,
                            "editor_detected": True})
    assert s["stage"] != ecs.COMPLETED


def test_repeated_candidate_switches_strategy():
    s = ecs.classify_stage({"attempts_on_candidate": 2,
                            "commit_candidates": [{"name": "發布", "confidence": 0.9,
                                                   "visible": True, "enabled": True}]})
    assert s["stage"] == ecs.SWITCH_STRATEGY


def test_login_lost_is_terminal_keep_content():
    s = ecs.classify_stage({"error": "login_required"})
    assert s["stage"] == ecs.TERMINAL_FAILURE
    assert s["next_action"] == "report_failure_keep_content"


def test_build_status_shape():
    st = ecs.build_commit_status("facebook", {
        "editor_detected": True, "content_present": True,
        "commit_candidates": [{"name": "發布", "confidence": 0.9, "visible": True,
                               "enabled": True}]}, authorization_valid=True)
    assert st["platform"] == "facebook"
    assert st["current_stage"] == ecs.COMMIT_CANDIDATE_FOUND
    assert st["authorization_valid"] is True
    assert "next_action" in st
