"""What must be done before an irreversible step (M10-I, 2026-11-26).

M10-H's H18 「把林佳慧的履歷寄給面試官許文彬，主旨寫應徵資料」 pressed 寄出 first, because the
sentence says the send first, and typed the subject into a message that had already gone. The
order of a sentence is not the order of the work.

For each irreversible step (an outward act: send / publish / delete / approve / upload / book /
pay) every step that PREPARES the same record - typing into it, saving it, changing it - must
come first and be confirmed:

  - a preparation the sentence puts after the irreversible step WITHOUT saying it comes after
    (no 然後 / 接著 / 再 / 之後 / 最後 / …後 between them) is moved before it - the sentence gave
    no order, the dependency gives one;
  - a preparation the sentence explicitly puts after it (「寄出後再改主旨」) is a contradiction:
    the task stops and asks;
  - where the clauses cannot be placed in the sentence, the order cannot be established: ask.

Before an irreversible step runs, every preparation of its record must be confirmed
(`ready`); after it, no preparation of that record runs (`after_irreversible`).
"""

from __future__ import annotations

import re
from typing import Any

from app.visual_action import plan as plan_mod
from app.visual_action import records

IRREVERSIBLE = plan_mod.CONSEQUENTIAL
_AFTER_RE = re.compile(r"然後|接著|之後|再來|接下來|最後|隨後|完成後|[^前]後|再")


def irreversible(step) -> bool:
    return step.requires in IRREVERSIBLE


def prepares(step) -> bool:
    """Does this step prepare the record's CONTENT (typing into it, saving it) - so it must come
    before the record goes out? A state change of its own (結案, 封存) is an act in the order said."""
    from app.visual_action import status

    if step.op in ("type", "save"):
        return True
    return step.op in ("press", "act", "generic") and bool(set(step.expected) & {status.SAVED, status.DRAFT_SAVED})


def _record_key(step) -> str:
    return records.norm(step.target.name or step.scope or "")


def same_record(a, b) -> bool:
    ka, kb = _record_key(a), _record_key(b)
    return not ka or not kb or ka == kb or ka in kb or kb in ka


def _explicitly_after(instruction: str, first, later) -> Any:
    """True when the sentence says `later` comes after `first`; None when it cannot tell."""
    text = str(instruction or "")
    a, b = text.find(str(first.clause or "")), text.find(str(later.clause or ""))
    if not first.clause or not later.clause or a < 0 or b < 0:
        return None
    if b < a:
        return False
    between = text[a + len(first.clause):b] + str(later.clause)[:3]
    return bool(_AFTER_RE.search(between)) or bool(re.search(r"後$", str(first.clause).strip()))


def order(plan) -> tuple[Any, dict]:
    """(the plan in dependency order, {'moves': [(from, to)], 'problems': [...], 'reordered'})."""
    steps = list(plan.steps)
    problems: list[str] = []
    placed: list[int] = []
    moved: set[int] = set()
    for i, s in enumerate(steps):
        if i in moved:
            continue
        if irreversible(s):
            for j in range(i + 1, len(steps)):
                t = steps[j]
                if j in moved or irreversible(t) or not prepares(t) or not same_record(s, t):
                    continue
                said_after = _explicitly_after(plan.instruction, s, t)
                if said_after is None:
                    problems.append(f"step{j}:dependency_order_unclear:{(t.field or t.control or t.op)[:20]}")
                elif said_after:
                    problems.append(f"step{j}:dependency_order_conflict:{(t.field or t.control or t.op)[:20]}"
                                    f"_after_{(s.control or s.requires)[:10]}")
                else:
                    placed.append(j)                   # the preparation goes first
                    moved.add(j)
        placed.append(i)
    reordered = placed != list(range(len(steps)))
    info = {"reordered": reordered, "order": placed, "problems": problems,
            "moves": [(j, placed.index(j)) for j in moved]}
    if not reordered:
        return plan, info
    new = plan_mod.TaskPlan(plan.kind, [steps[k] for k in placed], plan.prohibitions, plan.instruction, plan.origin,
                            plan.forbidden_clauses, plan.reason)
    return new, info


def ready(i: int, plan, confirmed: set[int]) -> list[str]:
    """Before step i runs: an irreversible step needs every preparation of its record before
    it confirmed; a preparation never runs after its record went out."""
    s = plan.steps[i]
    out = []
    if irreversible(s):
        for j in range(i):
            t = plan.steps[j]
            if prepares(t) and same_record(s, t) and j not in confirmed:
                out.append(f"dependency_not_met:step{j}")
    elif prepares(s):
        for j in range(i):
            t = plan.steps[j]
            if irreversible(t) and same_record(s, t) and j in confirmed:
                out.append(f"modification_after_irreversible:step{j}")
    return out
