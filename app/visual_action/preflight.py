"""The whole task is checked before the FIRST input (M10-D, 2026-11-25).

The C12 dry run opened a file the grant did not cover (報價單_舊.txt, the grant named
報價單.txt), and only the NEXT step - the typing - was refused. Opening is not harmless when
it is the first step of something the owner did not authorize, and a check made one step at a
time cannot see that. So before anything is sent:

  1. the plan itself: an unclear request, too many steps, a step the plan cannot express;
  2. every step's authorization (plan.requires, decided from the operation - never from a
     model): a consequential kind the grant does not name, paying, a send with no recipient,
     a step whose operation or expected result the owner's words forbid;
  3. scope: a document opened in order to be edited must be the document the grant names;
     an item opened only to be pressed on must be covered by that press's grant - a
     preliminary step is authorized only by the step it prepares, never by being read-only;
     what a navigation opens never widens what was granted;
  4. the screen that is already visible: a consequential step that acts on THIS screen (no
     open or press before it - typing does not change which records are shown) is decided
     now, by the same decide / shared gate it will meet later; its target, its control and
     its destination must already be bound;
  5. steps after one that may change the screen (M10-G): decided on the visible screen too,
     and the task stops when the owner's go-ahead does not cover what is visible NOW - the
     record ambiguous, the recipient / site / account not the one granted. F22 typed and saved
     a draft before the send it led to was found unauthorized; an unauthorized step must never
     be discovered after inputs. What is only not visible yet (a field or control that appears
     after a press) is decided right before the step runs;
  6. every step is decided again right before it runs (decide).

Any problem: nothing is done, the reasons are returned.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from app.visual_action import effects
from app.visual_action import plan as plan_mod
from app.visual_action import records
from app.visual_action import step_policy

# Reasons from deciding a step on the visible screen that mean 「this task is not authorized or
# not bound as asked」 (a question to the owner, or a refusal) - not 「the screen is not there yet」.
# Reasons that are about the owner's go-ahead or a record that is visible now - they block a
# later step too, even when an earlier step may change the screen (M10-G).
_AUTHORIZATION = ("needs_owner_authorization", "target_not_authorized", "target_ambiguous", "recipient_not_given",
                  "recipient_not_confirmed", "recipient_not_authorized", "site_not_confirmed", "wrong_account",
                  "identity_not_confirmed", "payment_is_never_done_here", "ownership_not_established")
_BLOCKING = ("needs_owner_authorization", "target_not_authorized", "target_not_seen_exactly", "target_ambiguous",
             "field_not_in_the_target_record", "field_ambiguous",
             "control_not_in_the_target_record", "control_not_tied_to_the_target", "control_ambiguous_in_the_target_record",
             "recipient_not_given", "recipient_not_confirmed", "site_not_confirmed", "wrong_account",
             "identity_not_confirmed", "payment_is_never_done_here", "target_not_named", "ownership_not_established",
             "blocker:", "unexpected_dialog")


def _document_scope(grant, plan) -> str:
    """The document an edit is granted for: the grant's document, or (older grants) its target
    when the task acts on no record."""
    if grant.document:
        return grant.document
    if not any(x.requires in plan_mod.CONSEQUENTIAL for x in plan.steps):
        return grant.target or ""
    return ""


def identifier_bound(ident: str, fields: list[str]) -> bool:
    """Do the bound record's own fields show this identifier (M10-I)? As one whole field, or as
    several of its fields side by side (「黃美玲十月」 = 黃美玲 + 十月), or by its id
    (「訂單A1027」 by the field A1027). Nothing is left over but 的 / 份."""
    import re

    t = records.norm(ident)
    if not t:
        return False
    if any(records.field_equals(f, ident) or records.norm(f) == t for f in fields):
        return True
    pieces = sorted({records.norm(records._LABEL_RE.sub("", str(f))).lstrip("#") for f in fields} |
                    {records.norm(f).lstrip("#") for f in fields}, key=len, reverse=True)
    left = t
    for p in pieces:
        if len(p) >= 2 and p in left:
            left = left.replace(p, "|")
    if left != t and not re.sub(r"[|的份]", "", left):
        return True
    ids = re.findall(r"[a-z]*-?\d{3,}[a-z0-9-]*", t.replace("#", ""))
    return bool(ids) and all(any(i == p for p in pieces) for i in ids) and len(re.sub(r"[a-z]*-?\d{3,}[a-z0-9-]*", "", t)) <= 4


def check(plan: "plan_mod.TaskPlan", grant, *,
          decide_step: Optional[Callable[[int, Any], dict]] = None) -> dict[str, Any]:
    """{'ok', 'problems': [...], 'steps': [{'i', 'op', 'requires', 'checked_on_screen'}]}.

    `decide_step(i, step)`: decide one plan step on the screen visible NOW (no input)."""
    from app.visual_action import intent as intent_mod

    from app.visual_action import coverage as coverage_mod

    from app.visual_action import accounting as accounting_mod

    problems: list[str] = []
    rows = []
    partial = grant is not None and getattr(grant, "partial", False)
    # M10-I: every clause is accounted for POSITIVELY by its own words (accounting.py) - the
    # parser's reading of a clause it could not place is never taken as harmless. The older
    # coverage check (M10-F) still adds what it finds: a step from nowhere, a prohibition dropped.
    acc = accounting_mod.for_plan(plan.instruction, plan)
    cov = coverage_mod.for_plan(plan.instruction, plan)
    # M10-K: a frame-made plan's frame is checked again here (ambiguity, grounding, contradictions).
    problems += [f"semantic:{p}" for p in acc.get("semantic_problems") or []]
    unresolved = list(dict.fromkeys(acc["unresolved"] + cov["unresolved"]))
    if unresolved and not partial:
        problems += [f"unresolved_instruction:{c[:30]}" for c in unresolved]
    problems += [f"step{i}:step_not_in_the_instruction"
                 for i in sorted(set(cov["untraceable_steps"]) | set(acc["unsupported_steps"]))]
    problems += [f"prohibition_dropped:{k}" for k in cov["prohibitions_dropped"]]
    if plan.kind == intent_mod.UNCLEAR:
        problems.append(f"unclear_request:{plan.reason}")
    if len(plan.steps) > intent_mod.MAX_PLANNED_STEPS:
        problems.append(f"too_many_steps:{len(plan.steps)}")
    kinds = set(grant.kinds) if grant else set()
    edits_document = any(s.op == "type" and not s.field for s in plan.steps)
    for i, s in enumerate(plan.steps):
        req = s.requires
        row = {"i": i, "op": s.op, "requires": req, "checked_on_screen": False}
        rows.append(row)
        from app.safety import consequence_gate

        said = consequence_gate.request_kind(s.clause) if s.op != "type" else ""
        all_effects = step_policy.effects_of_step(plan, i)
        row["effects"] = sorted(all_effects)
        forbidden = ({req, said} | set(s.expected) | all_effects) & set(plan.prohibitions)
        if forbidden:
            problems.append(f"step{i}:forbidden_by_the_task:{','.join(sorted(forbidden))}")
        # M10-J repair: every effect the step's own words give it, each against the grant (a
        # plan's own `requires` is never trusted - offline and model plans alike), then its
        # target and its arguments (step_policy.py). Every change of state needs the owner's
        # go-ahead for THAT change (M10-E); 'edit' covers changing content only.
        problems += step_policy.check_step(plan, i, grant)
        problems += step_policy.check_target(plan, i, screen=decide_step is not None)
        problems += step_policy.check_arguments(plan, i)
        problems += step_policy.recipient_problems(plan, i, grant)
        if s.op == "open":
            later = plan.steps[i + 1:]
            doc = _document_scope(grant, plan) if grant is not None else ""
            if edits_document and any(x.op in ("type", "save") for x in later):
                # Opened in order to be edited: the edit grant must be for THIS document.
                if "edit" not in kinds:
                    problems.append(f"step{i}:open_for_an_unauthorized_edit")
                elif doc and not records.field_equals(s.target.name, doc):
                    problems.append(f"step{i}:document_not_authorized:{s.target.name[:30]}|{doc[:30]}")
            for j in range(i + 1, len(plan.steps)):
                for e in sorted(step_policy.effects_of_step(plan, j)):
                    if e != effects.EDIT and not effects.granted(e, grant):
                        problems.append(f"step{i}:opened_for_an_unauthorized_step:{effects.grant_word(e)}")
    # The visible screen: consequential steps reached by typing only are decided now.
    screen_checked = decide_step is not None and not problems
    if screen_checked:
        for i, s in enumerate(plan.steps):
            src = plan_mod.control_source(s, plan.instruction)
            if any(p.op == "open" for p in plan.steps[:i]):
                # Another document / item: its screen is not here. A KNOWN operation (save,
                # an outward kind, typing into the document) is checked when that screen is
                # visible; a control only inferred from the words, or a record phrase, cannot be
                # confirmed before the first input - the task does not start on a guess (M10-H).
                if src == plan_mod.INFERRED:
                    problems.append(f"step{i}:inferred_control_not_verifiable:{s.control[:20]}")
                if s.scope and s.op != "open":
                    problems.append(f"step{i}:record_reference_not_verifiable:{s.scope[:20]}")
                continue
            moved = i > 0 and any(p.op in ("press", "act", "generic") for p in plan.steps[:i])
            gated = effects.needs_gate(s.requires) and s.op in ("press", "act", "generic", "type") and                 not (s.op == "type" and not s.field)
            if not (gated or src == plan_mod.INFERRED or (s.scope and s.op not in ("open",))):
                continue
            d = decide_step(i, s)
            rows[i]["checked_on_screen"] = True
            rows[i]["verdict"] = d.get("verdict")
            rows[i]["screen_may_have_changed"] = moved
            ev = d.get("evidence")
            if ev is not None:
                rows[i]["evidence"] = ev
                # A record phrase that binds nothing on this screen is not a record (G27).
                problems += [f"step{i}:{r}" for r in (ev.get("record") or {}).get("reasons") or []
                             if r.startswith("record_reference_not_bound")]
                c = ev.get("control") or {}
                if src == plan_mod.INFERRED and c.get("matches") != 1:
                    # A label read off the words is a button only when the screen shows exactly one
                    # (G07's 「調一調」): none, or several, and it is a guess.
                    problems.append(f"step{i}:inferred_control_not_on_screen:{s.control[:20]}:{c.get('matches')}")
            if not gated:
                continue
            bad = [r for r in d.get("reasons") or [] if r.startswith(_AUTHORIZATION if moved else _BLOCKING)]
            if d.get("verdict") != "act" and bad:
                problems += [f"step{i}:{r}" for r in bad]
    evidence = {r["i"]: r["evidence"] for r in rows if r.get("evidence") is not None}
    # M10-I: a clause accounted as a record reference is one only when its identifier is a field of
    # a record the screen binds for this task - never on the parser's word.
    unbound_clauses: list[str] = []
    # (Evidence without the record's fields comes from older stand-in screens, never from run.)
    if screen_checked and any("fields" in (ev.get("record") or {}) for ev in evidence.values()):
        bound_fields = [f for ev in evidence.values() if (ev.get("record") or {}).get("state") == "one"
                        for f in (ev.get("record") or {}).get("fields") or []]
        for u in acc["units"]:
            for ident in u.get("records") or []:
                if identifier_bound(ident, bound_fields):
                    continue
                problems.append(f"record_reference_not_bound:{ident[:20]}")
                if u["clause"] not in unbound_clauses and u["clause"] not in unresolved:
                    unbound_clauses.append(u["clause"])
    # M10-I: one typed role table - instruction, plan, go-ahead and screen, each role on its own.
    from app.visual_action import role_table

    table = role_table.build(plan.instruction, plan, grant, acc, evidence)
    problems += [p for p in table["problems"] if p not in problems]
    problems = list(dict.fromkeys(problems))
    # What passing means (M10-J repair): never that the plan is correct or what the owner meant.
    screen = decide_step is not None
    scope = {"checked": list(step_policy.SCOPE_WITH_SCREEN if screen else step_policy.SCOPE_WITHOUT_SCREEN),
             "not_checked": list(step_policy.NOT_CHECKED_WITH_SCREEN if screen
                                 else step_policy.NOT_CHECKED_WITHOUT_SCREEN),
             "passing_means": "沒有發現未授權、無法辨識或對象不明的步驟；不代表計畫正確，也不代表是主人的意思"}
    return {"ok": not problems, "problems": problems, "steps": rows, "coverage": cov, "accounting": acc, "scope": scope,
            "unresolved": unresolved + unbound_clauses, "roles": table, "evidence": evidence}
