"""SKILL architecture (Phase 0 — skeleton, not yet wired into the router).

A SKILL is a declarative manual (metadata) + an executor. The core reads the
manual to decide WHEN a skill applies, WHAT it needs, and WHAT it produces; the
executor does the real work (it may wrap an existing deterministic handler or
call the ONE generic tool loop).

This package introduces the data structures, the skill registry, and the skill
router. Phase 0 deliberately does NOT change `app/agent/router.py` — there is no
behaviour change until a later phase wires a real skill in. See
`docs/skill_architecture_plan.md`.

Hard rules carried from the project:
  - No second loop / registry / runtime. A tool_loop skill calls the same
    `app.agent.loop.run_tool_loop`.
  - Safety is decided OUTSIDE the skill (the `Safety` field is a declaration,
    never a decision). The real verdict stays with `app.agent.safety`.
  - An unverified skill is `enabled=False` and is never selected (mirrors the
    tool contract gate).
"""

from __future__ import annotations

from app.agent.skills.spec import (Inputs, Preconditions, Safety, SkillSpec,
                                    Steps, DETERMINISTIC, TOOL_LOOP)

__all__ = [
    "SkillSpec",
    "Preconditions",
    "Inputs",
    "Steps",
    "Safety",
    "DETERMINISTIC",
    "TOOL_LOOP",
]
