"""From what is wanted to the steps on a screen (M10-K, 2026-11-28).

The semantic layer (semantic.py) says WHAT the owner wants; this module decides HOW a screen gets it
done, by fixed rules and the screen's own evidence - never by a model's guess:

  record    a request about a named record is done on that record: the plan opens it first
            (a step the owner never needs to say). The open step is marked `derived`, so every
            check knows it was planned from the record's own words, not asked for - and it can
            never carry anything but opening.
  edits     a type step for each change, with its field, its exact words and where they go.
  actions   the action's control is a label the screen shows: used only when EXACTLY ONE visible
            label names that action. None, or several, and the step keeps the owner's words with
            no control - it is decided on the screen right before it runs (decide), and a label
            nobody can see is never invented.
  sending   the recipient the owner named rides on the send step (the screen's recipient field
            is checked against the go-ahead there).
  saving    only when the owner asked for it. A save the screen may need but nobody asked for is
            not added: whether the result shows saved is the completion check's question.
  questions one ask / verify step with the record, field and value.

What every step needs from the owner's go-ahead (`requires`) is decided by plan.requires_of from the
step's own words and control - the same function for every plan, offline or model-made.
"""

from __future__ import annotations

from typing import Any

from app.visual_action import intent as intent_mod
from app.visual_action import plan as plan_mod
from app.visual_action import semantic as S
from app.visual_action import status

DERIVED_OPEN = "open_record"
_PROHIBITION_KINDS = {"publish": {"publish", status.PUBLISHED}, "send": {"send", status.SENT},
                      "delete": {"destructive", status.DELETED}, "pay": {"pay", status.PAID},
                      "submit": {status.SUBMITTED}, "upload": {status.UPLOADED}, "edit": {"edit"}}


def control_for(action: str, labels: tuple) -> tuple[str, int]:
    """(label, how many visible labels name this action). A label is used only when it is the one."""
    found = [str(lab) for lab in labels if str(lab).strip() and S.action_of_words(str(lab)) == action]
    if action == "save":
        found = [lab for lab in found if S.action_of_words(lab) == "save"]
    return (found[0] if len(found) == 1 else ""), len(found)


def _target(record: "S.Record") -> "plan_mod.Target":
    if record.noun:
        return plan_mod.Target(record.noun, tuple(record.identifiers))
    ids = list(record.identifiers)
    return plan_mod.Target(ids[0], tuple(ids[1:])) if ids else plan_mod.Target()


def prohibitions_of(frame: "S.Frame", task: str) -> frozenset:
    kinds: set = set(intent_mod.parse(task).forbidden_kinds)
    for p in frame.prohibitions:
        kinds |= _PROHIBITION_KINDS.get(p, set())
    return frozenset(kinds)


def plan(frame: "S.Frame", task: str, labels: tuple = ()) -> "plan_mod.TaskPlan":
    """A TaskPlan for one frame. Nothing here authorizes anything; preflight and decide judge it."""
    local = intent_mod.parse(task)
    pro = prohibitions_of(frame, task)
    forbidden = tuple(local.forbidden)
    kind = {S.PERFORM: intent_mod.PERFORM, S.ASK: intent_mod.ASK, S.VERIFY: intent_mod.VERIFY,
            S.UNCLEAR: intent_mod.UNCLEAR}.get(frame.kind, intent_mod.UNCLEAR)
    if kind == intent_mod.UNCLEAR:
        reason = "; ".join(frame.ambiguities) or "semantic_unclear"
        return _with(plan_mod.TaskPlan(kind, [], pro, task, _origin(frame), forbidden, f"unclear:{reason}"), frame, labels)
    target = _target(frame.record)
    steps: list = []
    if kind in (intent_mod.ASK, intent_mod.VERIFY):
        q = next((r for r in frame.requests if r.type == S.QUESTION), S.Request(S.QUESTION))
        expected = {S._STATUS_OF_OUTCOME[q.status]} if q.status in S._STATUS_OF_OUTCOME else set()
        op = "ask" if kind == intent_mod.ASK else "verify"
        steps.append(plan_mod.PlanStep(op, target, text=q.value, field=q.field, expected=frozenset(expected),
                                       requires=plan_mod.requires_of(op), clause=" ".join(frame.record.words())[:40]))
        return _with(plan_mod.TaskPlan(kind, steps, pro, task, _origin(frame), forbidden, "semantic_plan"), frame, labels)
    acts = [r for r in frame.requests if r.type in (S.EDIT, S.ACTION)]
    documents = any(r.type == S.EDIT and not r.field for r in acts)
    if target:
        st = plan_mod.PlanStep("open", target, requires=plan_mod.requires_of("open"),
                               clause=" ".join(frame.record.words())[:40])
        st.derived = DERIVED_OPEN
        steps.append(st)
    for r in acts:
        if r.type == S.EDIT:
            loc = r.location or ("end" if not r.field else "replace")
            steps.append(plan_mod.PlanStep("type", plan_mod.Target(), text=r.value, field=r.field, location=loc,
                                           requires=plan_mod.requires_of("type", field_=r.field, documents=documents),
                                           clause=f"{r.field}{r.value}"[:40]))
            continue
        name = r.action or S.OTHER
        expected = frozenset(S.statuses_of_action(name))
        words = r.words
        if name in ("save", "save_draft"):
            ctl, _ = control_for(name, labels)
            op = "save"
        else:
            ctl, _ = control_for(name, labels) if name != S.OTHER else ("", 0)
            op = "press" if ctl else "act"
        step_target = target if op != "save" else plan_mod.Target()
        req = plan_mod.requires_of(op, control=ctl, expected=expected, documents=documents, clause=words)
        steps.append(plan_mod.PlanStep(op, step_target, control=ctl, destination=r.recipient,
                                       expected=expected, requires=req, clause=words[:40]))
    return _with(plan_mod.TaskPlan(kind, steps, pro, task, _origin(frame), forbidden, "semantic_plan"), frame, labels)


def _origin(frame: "S.Frame") -> str:
    return "model" if frame.origin == "model" else f"semantic_{frame.origin or 'frame'}"


def _with(tp: "plan_mod.TaskPlan", frame: "S.Frame", labels: tuple) -> "plan_mod.TaskPlan":
    tp.frame = frame
    tp.labels = tuple(str(x) for x in labels)
    return tp


def _step_view(s: "plan_mod.PlanStep") -> tuple:
    return (s.op, s.target.name, tuple(s.target.qualifiers), s.control, s.text, s.field, s.location, s.destination,
            tuple(sorted(s.expected)), s.requires, s.derived)


def unplanned_steps(tp: "plan_mod.TaskPlan") -> list[int]:
    """The steps of `tp` that planning its own frame again does not give (the order may differ:
    dependencies.order may move a step). Every step of a frame-made plan must be one of them -
    a step added, changed or widened after planning is never taken on the frame's word."""
    frame = getattr(tp, "frame", None)
    if frame is None:
        return []
    again = [_step_view(s) for s in plan(frame, tp.instruction, tuple(getattr(tp, "labels", ()) or ())).steps]
    out = []
    for i, s in enumerate(tp.steps):
        v = _step_view(s)
        if v in again:
            again.remove(v)
        else:
            out.append(i)
    return out


def as_gui_view(tp: "plan_mod.TaskPlan") -> dict[str, Any]:
    """The plan in the older GUI format (for comparing with an M10-J gold plan)."""
    out = []
    for s in tp.steps:
        out.append({"op": s.op, "target": s.target.name, "qualifiers": list(s.target.qualifiers), "control": s.control,
                    "text": s.text, "field": s.field, "location": s.location, "recipient": s.destination})
    pro = sorted(k for k, kinds in _PROHIBITION_KINDS.items() if kinds & set(tp.prohibitions))
    return {"kind": tp.kind, "steps": out, "prohibitions": pro}
