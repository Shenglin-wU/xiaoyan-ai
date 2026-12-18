from app.browser import action_confidence_gate as gate


def _observation(**overrides):
    base = {
        "available": True,
        "perception_confidence": 0.9,
        "perception_decision": "ready",
        "perception_conflicts": [],
        "preferred_action_source": "uia",
        "source_scores": {"uia": 0.88, "vision": 0.7},
    }
    base.update(overrides)
    return base


def test_ready_matching_target_is_allowed():
    result = gate.evaluate(
        _observation(),
        {"ref": "u1", "perception_confidence": 0.86, "goal_match": 0.91},
        goal="submit", requested_source="uia")

    assert result["allowed"] is True


def test_retry_observation_blocks_coordinate_action():
    result = gate.evaluate(
        _observation(perception_confidence=0.41, perception_decision="retry"),
        {"ref": "u1", "perception_confidence": 0.9, "goal_match": 0.9},
        goal="submit", requested_source="uia")

    assert result == {"allowed": False, "reason": "perception_confidence_too_low",
                      "needs_new_snapshot": True}


def test_conflict_on_target_blocks_even_when_overall_ready():
    result = gate.evaluate(
        _observation(perception_conflicts=[{"refs": ["u1", "v1"]}]),
        {"ref": "u1", "perception_confidence": 0.9, "goal_match": 0.9},
        goal="submit", requested_source="uia")

    assert result["allowed"] is False
    assert result["reason"] == "target_perception_conflict"


def test_unrelated_conflict_does_not_block_reliable_target():
    result = gate.evaluate(
        _observation(perception_conflicts=[{"refs": ["u2", "v2"]}]),
        {"ref": "u1", "perception_confidence": 0.9, "goal_match": 0.9},
        goal="submit", requested_source="uia")

    assert result["allowed"] is True


def test_better_source_blocks_weaker_coordinate_route():
    result = gate.evaluate(
        _observation(preferred_action_source="uia",
                     source_scores={"uia": 0.9, "vision": 0.6}),
        {"ref": "v1", "perception_confidence": 0.9, "goal_match": 0.9},
        goal="submit", requested_source="vision")

    assert result["allowed"] is False
    assert result["reason"] == "better_perception_source_available"


def test_cautious_target_requires_strong_goal_evidence():
    result = gate.evaluate(
        _observation(perception_confidence=0.68, perception_decision="cautious"),
        {"ref": "u1", "perception_confidence": 0.8, "goal_match": 0.3},
        goal="submit", requested_source="uia")

    assert result["allowed"] is False
    assert result["reason"] == "cautious_goal_match_too_low"


def test_invisible_coordinate_target_is_blocked():
    result = gate.evaluate(
        _observation(),
        {"ref": "u1", "visible": False,
         "perception_confidence": 0.9, "goal_match": 0.9},
        goal="submit", requested_source="uia")

    assert result["allowed"] is False
    assert result["reason"] == "target_not_visible"


def test_disabled_coordinate_target_is_blocked():
    result = gate.evaluate(
        _observation(),
        {"ref": "u1", "enabled": False,
         "perception_confidence": 0.9, "goal_match": 0.9},
        goal="submit", requested_source="uia")

    assert result["allowed"] is False
    assert result["reason"] == "target_disabled"
