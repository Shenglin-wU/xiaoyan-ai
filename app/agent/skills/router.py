"""Skill Router (Phase 0 skeleton) — pick the ONE skill for a message.

This replaces the router's fixed-priority interceptor waterfall with a single
decision: filter by cheap deterministic preconditions, then make ONE semantic
judgment among the survivors. Two skills whose preconditions can't both hold are
never compared, so the historical "intent fight" disappears by construction.

Offline-safe, mirroring `intent_judgment`: with no judge (no provider/key) the
router only auto-selects when exactly one candidate is eligible; any genuine
ambiguity falls back to the general tool loop rather than guessing. A low-
confidence judgment also falls back. Nothing here ever fabricates a choice.

Phase 0: this module is NOT called by `app/agent/router.py`. It is pure and
fully unit-testable on its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from app.agent.skills import registry as skill_registry
from app.agent.skills.spec import SkillSpec
from app.logging_setup import get_logger

logger = get_logger("app.agent.skills.router")

# Sentinel meaning "no specific skill — use the general tool loop". The router
# never returns this as a skill name; callers read `fallback_to_general`.
GENERAL = "general_computer_task"

# Below this the semantic judgment is treated as not-confident -> fall back.
_MIN_CONFIDENCE = 0.6

# A judge takes the message + candidate manuals and returns a pick, or None when
# unavailable. Shape: {"name": <candidate name>, "confidence": 0..1}.
Judge = Callable[[str, list[dict]], Optional[dict]]


@dataclass(frozen=True)
class Selection:
    """The router's decision for one message."""

    skill_name: Optional[str]      # chosen skill, or None when falling back
    fallback_to_general: bool      # True -> caller runs the general tool loop
    reason: str                    # why this decision (for tracing/tests)
    confidence: float = 0.0
    eligible: tuple[str, ...] = () # names that passed preconditions (diagnostics)

    @property
    def is_skill(self) -> bool:
        return self.skill_name is not None and not self.fallback_to_general


def _fallback(reason: str, eligible: list[SkillSpec], confidence: float = 0.0) -> Selection:
    return Selection(skill_name=None, fallback_to_general=True, reason=reason,
                     confidence=confidence, eligible=tuple(s.name for s in eligible))


def select(message: str, context: Optional[dict] = None,
           *, candidates: Optional[list[SkillSpec]] = None,
           judge: Optional[Judge] = None) -> Selection:
    """Choose the skill for `message`, or fall back to the general tool loop.

    Steps:
      1. Precondition filter -> eligible candidates.
      2. 0 eligible        -> fall back to general.
      3. exactly 1 eligible -> select it (preconditions already disambiguated).
      4. >1 eligible:
           - no judge        -> fall back (never guess; offline-safe).
           - judge picks one with confidence >= threshold -> select it.
           - else            -> fall back.
    """
    ctx = context or {}
    eligible = skill_registry.eligible_skills(message, ctx, candidates=candidates)

    if not eligible:
        return _fallback("no_eligible_skill", eligible)

    if len(eligible) == 1:
        only = eligible[0]
        return Selection(skill_name=only.name, fallback_to_general=False,
                         reason="single_eligible", confidence=1.0,
                         eligible=(only.name,))

    # More than one eligible: a real disambiguation is required.
    if judge is None:
        return _fallback("ambiguous_no_judge", eligible)

    try:
        verdict = judge(message or "", [s.manual() for s in eligible])
    except Exception as e:  # noqa: BLE001 - a judge failure must not crash routing
        logger.info("skill judge failed: %s", e)
        return _fallback("judge_error", eligible)

    if not verdict or not verdict.get("name"):
        return _fallback("judge_unavailable", eligible)

    name = str(verdict.get("name"))
    by_name = {s.name: s for s in eligible}
    if name == GENERAL or name not in by_name:
        return _fallback("judge_chose_general", eligible,
                         confidence=float(verdict.get("confidence") or 0.0))

    confidence = float(verdict.get("confidence") or 0.0)
    if confidence < _MIN_CONFIDENCE:
        return _fallback("low_confidence", eligible, confidence=confidence)

    return Selection(skill_name=name, fallback_to_general=False,
                     reason="judge_selected", confidence=confidence,
                     eligible=tuple(s.name for s in eligible))
