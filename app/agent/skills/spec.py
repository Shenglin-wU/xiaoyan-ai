"""SkillSpec and its value types (Phase 0 skeleton).

A SkillSpec is a pure, declarative description of one skill. It carries no
control flow itself — the registry stores it and the router reads it. The
executor is referenced by name (`Steps.handler`) or is the generic tool loop
(`Steps.kind == TOOL_LOOP`); wiring those executors happens in later phases.

Nothing here imports the agent loop, the tool registry, or the router, so this
module stays a leaf with no behavioural side effects (Phase 0 = zero behaviour
change).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

# Step kinds.
DETERMINISTIC = "deterministic"   # run a fixed, named handler
TOOL_LOOP = "tool_loop"           # hand off to the ONE generic loop.run_tool_loop


@dataclass(frozen=True)
class Preconditions:
    """Cheap, deterministic eligibility test for a skill.

    `custom(message, context) -> bool` is the escape hatch a skill author uses to
    express a structured precondition (e.g. "at least 2 pasted posts"). When no
    predicate is given the skill is always eligible (the semantic judgment then
    decides). Preconditions are how mutually-exclusive skills stop fighting: two
    skills whose preconditions can't both hold are never candidates together.
    """

    custom: Optional[Callable[[str, dict], bool]] = None

    def holds(self, message: str, context: Optional[dict] = None) -> bool:
        if self.custom is None:
            return True
        try:
            return bool(self.custom(message or "", context or {}))
        except Exception:  # noqa: BLE001 - a bad predicate must not crash selection
            return False


@dataclass(frozen=True)
class Inputs:
    """Declares one input a skill needs and where it comes from.

    `source` is informational in Phase 0 (e.g. "message" / "task_state" /
    "last_candidates"); `parser` names a helper the executor will use to extract
    the value. Wiring happens when a real skill is added.
    """

    name: str
    source: str = "message"
    parser: str = ""
    required: bool = True


@dataclass(frozen=True)
class Steps:
    """How a skill executes: a named deterministic handler, or the generic loop."""

    kind: str
    handler: str = ""                       # for DETERMINISTIC: the executor name
    tool_whitelist: tuple[str, ...] = ()    # for TOOL_LOOP: allowed registry tools

    @staticmethod
    def deterministic(handler: str) -> "Steps":
        return Steps(kind=DETERMINISTIC, handler=handler)

    @staticmethod
    def tool_loop(tool_whitelist: Optional[list[str]] = None) -> "Steps":
        return Steps(kind=TOOL_LOOP, tool_whitelist=tuple(tool_whitelist or ()))

    def is_valid(self) -> bool:
        if self.kind == DETERMINISTIC:
            return bool(self.handler)
        if self.kind == TOOL_LOOP:
            return True
        return False


@dataclass(frozen=True)
class Safety:
    """Skill-declared risk metadata.

    This is a DECLARATION only. The real allow / confirm / block verdict is made
    OUTSIDE the skill by `app.agent.safety` at tool-execution time. Nothing here
    grants permission.
    """

    risk: str = "low"                  # low / medium / high (declarative)
    external_side_effect: bool = False
    requires_confirmation: bool = False


@dataclass(frozen=True)
class SkillSpec:
    """The declarative manual for one skill."""

    name: str
    intent_description: str
    steps: Steps
    preconditions: Preconditions = field(default_factory=Preconditions)
    trigger_examples: dict[str, list[str]] = field(default_factory=dict)
    inputs: tuple[Inputs, ...] = ()
    required_tools: tuple[str, ...] = ()
    output_contract: str = ""
    safety: Safety = field(default_factory=Safety)
    priority_hint: int = 50
    enabled: bool = False              # unverified skills are never selected
    # Execution kind (see docs §三之一): "tool" = deterministic/tool calls, does
    # NOT seize the computer, can run in background; "operation" = tool_loop +
    # vision, seizes the foreground. Selection principle: prefer tool over
    # operation; operation/vision is the last resort. Declarative for now.
    kind: str = "tool"                 # "tool" | "operation"
    # Dispatch tier: 1 = pre-understanding (decided at the top, before the system
    # interceptors); 2 = post-understanding (needs the computed understanding /
    # provider, decided after _prepare_turn). The top dispatcher only considers
    # tier-1 skills so a tier-2 skill never leaks into the pre-understanding stage.
    tier: int = 1
    # Understanding hint reproduced on the envelope when this skill runs, so the
    # response/tone layer sees the same structured intent the old interceptor set.
    intent_key: str = ""
    requested_actions: tuple[str, ...] = ()
    # When True, the executor returns a FULLY FINISHED envelope (it saved its own
    # messages and already applied _with_conv). The dispatcher returns it as-is
    # instead of saving+wrapping again. Use when wrapping a legacy interceptor that
    # already did its own save/wrap (e.g. routine).
    executor_finishes: bool = False

    def is_eligible(self, message: str, context: Optional[dict] = None) -> bool:
        """A skill is a selection candidate only if enabled, structurally valid,
        and its preconditions hold for this message+context."""
        if not self.enabled:
            return False
        if not self.steps.is_valid():
            return False
        return self.preconditions.holds(message, context)

    def manual(self) -> dict[str, Any]:
        """The compact view the semantic judge reads to pick among candidates."""
        return {
            "name": self.name,
            "intent_description": self.intent_description,
            "trigger_examples": self.trigger_examples,
            "priority_hint": self.priority_hint,
        }
