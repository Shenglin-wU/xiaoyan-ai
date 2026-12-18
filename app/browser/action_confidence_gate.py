"""Confidence gate for coordinate-based browser actions.

Observation and action must not be separate safety worlds.  A target may have a
screen point while the fused DOM/UIA/Vision evidence still says that the page is
uncertain, the goal does not match, or two sources disagree about the target.
This module is the single pure decision point used before UIA/Vision clicks.
"""

from __future__ import annotations

from typing import Any


READY_CONFIDENCE = 0.72
CAUTIOUS_TARGET_CONFIDENCE = 0.72
MIN_TARGET_CONFIDENCE = 0.58
MIN_GOAL_MATCH = 0.25
CAUTIOUS_GOAL_MATCH = 0.45


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


def _target_refs(target: dict) -> set[str]:
    return {str(value) for value in (
        target.get("ref"), target.get("id"), target.get("candidate_id"),
    ) if value not in (None, "")}


def evaluate(observation: dict, target: dict, *, goal: str = "",
             requested_source: str = "", chosen_from_read: bool = False) -> dict[str, Any]:
    """Return an explicit allow/block decision for one observed target.

    This gate is intentionally conservative only for coordinate-based actions.
    Descriptor-resolved DOM actions retain their own uniqueness and stale-ref
    checks.  A blocked decision always asks for a fresh observation rather than
    guessing a coordinate.
    """
    if not observation or not observation.get("available", True):
        return _blocked("perception_unavailable")
    if target.get("visible", True) is False:
        return _blocked("target_not_visible")
    if target.get("enabled", True) is False:
        return _blocked("target_disabled")

    refs = _target_refs(target)
    for conflict in observation.get("perception_conflicts") or []:
        conflict_refs = {str(value) for value in (conflict.get("refs") or [])}
        if not refs or refs & conflict_refs:
            return _blocked("target_perception_conflict")

    if chosen_from_read:
        # A control of the page's own accessibility tree - named, with its own box, held
        # to the read the model saw - that the model named by its ref. How sure the page
        # as a whole was understood, and whether the button's name shares words with the
        # goal (「下一步」 does not with 「建立粉絲專頁」), say nothing about THIS control:
        # Facebook's 「建立粉絲專頁」 form was refused three times, a fresh read in between,
        # and the job stopped there (installed log, 2026-11-15 14:11).
        return {"allowed": True, "reason": "chosen_from_read", "needs_new_snapshot": False,
                "perception_confidence": _number(observation.get("perception_confidence")),
                "target_confidence": _number(target.get("perception_confidence", target.get("confidence"))),
                "goal_match": _number(target.get("goal_match"))}

    overall = _number(observation.get("perception_confidence"))
    decision = str(observation.get("perception_decision") or "retry")
    target_confidence = _number(
        target.get("perception_confidence", target.get("confidence", target.get("score"))))
    goal_match = _number(target.get("goal_match", target.get("score")))

    preferred = str(observation.get("preferred_action_source") or "")
    source_scores = observation.get("source_scores") or {}
    if requested_source and preferred and requested_source != preferred:
        requested_score = _number(source_scores.get(requested_source))
        preferred_score = _number(source_scores.get(preferred))
        if preferred_score - requested_score >= 0.15:
            return _blocked("better_perception_source_available")

    if decision == "retry" or overall < 0.5:
        return _blocked("perception_confidence_too_low")
    if target_confidence and target_confidence < MIN_TARGET_CONFIDENCE:
        return _blocked("target_confidence_too_low")
    if goal.strip() and goal_match < MIN_GOAL_MATCH:
        return _blocked("target_does_not_match_goal")
    if decision == "cautious":
        if target_confidence < CAUTIOUS_TARGET_CONFIDENCE:
            return _blocked("cautious_target_not_corroborated")
        if goal.strip() and goal_match < CAUTIOUS_GOAL_MATCH:
            return _blocked("cautious_goal_match_too_low")
    elif overall < READY_CONFIDENCE:
        return _blocked("perception_not_ready")

    return {
        "allowed": True,
        "reason": "perception_ready",
        "needs_new_snapshot": False,
        "perception_confidence": overall,
        "target_confidence": target_confidence,
        "goal_match": goal_match,
    }


def _blocked(reason: str) -> dict[str, Any]:
    return {"allowed": False, "reason": reason, "needs_new_snapshot": True}
