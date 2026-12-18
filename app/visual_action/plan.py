"""A task as a structured plan (M10-D, 2026-11-25).

Up to M10-C a plan proposed by a model was written back as a sentence and read again by the
offline parser - whatever the sentence could not say (a person AND a document, a recipient)
was lost. A plan is now a structure, and the same structure is what every check reads:

    TaskPlan   kind (perform / ask_result / verify_result / unclear / none), steps,
               prohibitions (kinds and statuses the owner's words forbid), the instruction,
               and where the structure came from (offline / model)
    PlanStep   op (open / type / press / act / save / ask / verify / generic)
               target      the record / file named, and its qualifiers (other fields of the
                           SAME record: a person, a month, a number)
               control     a button's exact label        text       the exact words to enter
               field       where they go ("" = the document)   location   end / replace
               destination a recipient or a site the instruction names
               expected    the statuses that show the step done
               requires    the authorization the step needs (decided HERE, from the operation -
                           never taken from a model): open / edit / publish / send / destructive
                           / approve / upload / book / pay, or "" for an input that changes
                           nothing beyond itself (typing into a form field, a plain press)

Nothing here authorizes anything: `requires` says what the owner's grant must cover, the
preflight (preflight.py) checks the whole plan before the first input, and decide / the shared
gate check each step on the screen right before it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from app.visual_action import intent as intent_mod
from app.visual_action import status

# The authorization each kind of outcome needs (status words -> grant kinds).
_KIND_OF_STATUS = {status.PUBLISHED: "publish", status.SENT: "send", status.DELETED: "destructive",
                   status.PAID: "pay", status.APPROVED: "approve", status.UPLOADED: "upload",
                   status.BOOKED: "book", status.SUBMITTED: "publish"}
CONSEQUENTIAL = frozenset({"publish", "send", "destructive", "pay", "approve", "upload", "book"})
_SEVERITY = ("pay", "destructive", "send", "publish", "upload", "approve", "book")


@dataclass
class Target:
    name: str = ""
    qualifiers: tuple = ()

    def __bool__(self) -> bool:
        return bool(self.name or self.qualifiers)

    def as_dict(self) -> dict:
        return {"name": self.name, "qualifiers": list(self.qualifiers)}


@dataclass
class PlanStep:
    op: str
    target: Target = field(default_factory=Target)
    control: str = ""
    text: str = ""
    field: str = ""
    location: str = ""
    destination: str = ""
    expected: frozenset = frozenset()
    requires: str = ""
    clause: str = ""                       # the instruction's words for this step - shown, never re-read
    scope: str = ""                        # the instruction's words describing the record (unquoted)
    # M10-K: a step the execution layer PLANNED from the request's own words (opening the record
    # a request acts on), not one the owner said - only ever an open; checks know it is derived.
    derived: str = ""

    def as_intent_step(self) -> "intent_mod.Step":
        return intent_mod.Step(self.op, self.clause, control=self.control, target=self.target.name,
                               field=self.field, text=self.text, needs=set(self.expected))

    def as_dict(self) -> dict:
        return {"op": self.op, "clause": self.clause, "target": self.target.name, "scope": self.scope,
                "qualifiers": list(self.target.qualifiers), "control": self.control, "text": self.text,
                "field": self.field, "location": self.location, "destination": self.destination,
                "needs": sorted(self.expected), "requires": self.requires, "derived": self.derived}


@dataclass
class TaskPlan:
    kind: str
    steps: list
    prohibitions: frozenset
    instruction: str
    origin: str = "offline"
    forbidden_clauses: tuple = ()
    reason: str = ""
    # M10-K: a plan made by the execution layer from a semantic frame carries the frame and the
    # screen labels it was planned with. Checks never trust them: they re-check the frame against
    # the instruction and re-plan it to see the steps are what the frame says (accounting.for_plan).
    frame: Any = None
    labels: tuple = ()

    @property
    def scope_text(self) -> str:
        """The instruction without the clauses that forbid: what the task acts on is named
        here (「林雅函那封先別寄」 names a record NOT to touch)."""
        t = self.instruction
        for c in self.forbidden_clauses:
            t = t.replace(c, " ")
        return t

    def as_intent(self) -> "intent_mod.Intent":
        it = intent_mod.Intent(self.kind, [s.as_intent_step() for s in self.steps], list(self.forbidden_clauses),
                               set(self.prohibitions), [], reason=self.reason)
        return it

    def as_dict(self) -> dict:
        return {"kind": self.kind, "origin": self.origin, "steps": [s.as_dict() for s in self.steps],
                "forbidden": list(self.forbidden_clauses), "forbidden_kinds": sorted(self.prohibitions),
                "reason": self.reason}


def effects_of(op: str, *, control: str = "", expected=(), field_: str = "", documents: bool = False,
               clause: str = "") -> set:
    """EVERY effect a step's own words give it (M10-J repair): the kinds its expected statuses
    name, the kind its clause asks for (an act), the kind or effect of its control's own name.
    A step that names two outward kinds needs both granted - the most serious alone was checked
    before, so 「發佈並寄出」 under a send grant was never asked about publishing."""
    from app.visual_action import action_gate
    from app.visual_action import effects

    if op == "open":
        return {"open"}
    if op == "type":
        return {"edit" if not field_ else effects.of_typing(field_)}
    if op in ("ask", "verify"):
        return {effects.READ}
    # The statuses that would show a step done are ALTERNATIVES (a submission shows as submitted or
    # as approved): the most serious of them is the step's kind - not every one of them.
    by_status = [_KIND_OF_STATUS[s] for s in expected if s in _KIND_OF_STATUS]
    kinds = {next(k for k in _SEVERITY if k in by_status)} if by_status else set()
    if op in ("act", "generic") and clause:
        from app.safety import consequence_gate

        k = consequence_gate.request_kind(clause)
        if k:
            kinds.add(k)
        k = _KIND_OF_OPERATION_WORD.get(status.operation_of(clause), "")
        if k and (op == "generic" or not control):
            kinds.add(k)
    if control:
        k = action_gate.kind_of_step("", {"control": control, "action": "click", "role": "button"})
        if k:
            kinds.add(k)
        # A button's own name may name two acts (「發佈並寄出」): each needs its own grant.
        kinds |= {_KIND_OF_OPERATION_WORD[o] for o in status.operations_in(control) if o in _KIND_OF_OPERATION_WORD}
    if kinds:
        return kinds
    if op == "save":
        return {effects.EDIT}
    if op in ("press", "act", "generic"):
        if control:
            return {effects.of_press(control)}
        if clause and status.operation_of(clause) in ("save", "draft"):
            return {effects.EDIT}
        if op == "press" or not clause or intent_mod._vague_action(clause):
            return {effects.UNKNOWN}           # nothing named, or only a vague verb: asked about, never guessed
        # An act the owner's words name: a change of state only when the words name a state change
        # the system knows (「…封存」). M10-K: any other verb (「…結掉」) is unknown and asked about -
        # it used to be a 'change', the class an explicit change go-ahead covers, so a payment said
        # in words no list knew could pass as one.
        return {effects.CHANGE} if effects.known_change(clause) else {effects.UNKNOWN}
    return {""}


# The outward operations the status reader knows by their verb, as grant kinds.
_KIND_OF_OPERATION_WORD = {"delete": "destructive", "pay": "pay", "send": "send", "publish": "publish",
                           "submit": "publish", "apply": "publish", "upload": "upload", "approve": "approve",
                           "book": "book"}


def requires_of(op: str, *, control: str = "", expected=(), field_: str = "", documents: bool = False,
                clause: str = "") -> str:
    """The most serious authorization a step needs, from what it DOES (effects.py): an outward
    kind, 'edit' for changing content (typing, saving), 'change' for any other change of state,
    'unknown' for an act nothing identifies, 'read' / 'navigate' for looking and moving, 'open'
    for opening a named item. Decided HERE from the step's own words - never from a model."""
    from app.visual_action import effects

    out = ""
    for e in effects_of(op, control=control, expected=expected, field_=field_, documents=documents, clause=clause):
        out = effects.stricter(out, e)
    return out


def from_intent(task: str, it: "intent_mod.Intent") -> TaskPlan:
    """The offline reading as a structured plan. A request the small grammar names no
    operation for, but whose words name an outward operation the status reader knows
    (「…幫我核准」), becomes one `act` step - read by the vocabulary that already exists."""
    documents = any(s.op == "type" and not s.field for s in it.steps)
    steps = []
    for s in it.steps:
        req = requires_of(s.op, control=s.control, expected=s.needs, field_=s.field, documents=documents,
                          clause=s.clause)
        loc = ("end" if not s.field else "replace") if s.op == "type" else ""
        steps.append(PlanStep(s.op, Target(s.target), control=s.control, text=s.text, field=s.field,
                              location=loc, expected=frozenset(s.needs), requires=req, clause=s.clause,
                              scope=getattr(s, "scope", "")))
    kind = it.kind
    if kind == intent_mod.NONE:
        op = status.operation_of(task)
        needed = status.needed_for(task) - {status.COMPLETED} - {x for x in status.needed_for(task)
                                                                   if str(x).startswith("completed:")}
        req = requires_of("act", expected=needed)
        if req in CONSEQUENTIAL and op:
            # The words besides the operation describe the record (「幫我核准「黃志明」十二月的
            # 加班單」): its quoted name and the rest as the record phrase (M10-F).
            sk, quotes = intent_mod._skeleton(task)
            scope = intent_mod._record_words_of_act(sk, req, quotes)
            steps = [PlanStep("act", Target(quotes[0] if quotes else ""), expected=frozenset(needed), requires=req,
                              clause=task, scope=scope)]
            kind = intent_mod.PERFORM
    return TaskPlan(kind, steps, frozenset(it.forbidden_kinds), task, "offline", tuple(it.forbidden), it.reason)


def offline(task: str) -> TaskPlan:
    return from_intent(task, intent_mod.parse(task))


def as_plan(task: str, given: Any) -> TaskPlan:
    """Whatever an interpreter returned (a TaskPlan, or an older Intent) as a TaskPlan, with the
    owner's own prohibitions always kept."""
    plan = given if isinstance(given, TaskPlan) else from_intent(task, given)
    local = intent_mod.parse(task)
    plan.prohibitions = frozenset(plan.prohibitions) | frozenset(local.forbidden_kinds)
    plan.forbidden_clauses = tuple(dict.fromkeys(list(plan.forbidden_clauses) + list(local.forbidden)))
    return plan


# Where a step's control label comes from (M10-H). Only the first two are things the owner said
# exactly or operations the system knows; an INFERRED label (「調一調」 read off 「幫忙調一調」,
# 「照老樣子」) is a guess at a button until the screen shows exactly one control of that name.
NAMED, KNOWN, INFERRED = "named", "known", "inferred"


def control_source(step: "PlanStep", instruction: str) -> str:
    """'' (no control) / named (the owner quoted it) / known (an operation the system knows:
    save, draft, an outward kind) / inferred (anything else read from the words)."""
    c = str(step.control or "").strip()
    if not c:
        return ""
    _, quotes = intent_mod._skeleton(instruction)
    if any(c == q.strip() for q in quotes):
        return NAMED
    from app.visual_action import action_gate

    if status.operation_of(c) or action_gate.kind_of_step("", {"control": c, "action": "click", "role": "button"}):
        return KNOWN
    return INFERRED


def step_named(plan: TaskPlan, i: int) -> Optional[PlanStep]:
    return plan.steps[i] if 0 <= i < len(plan.steps) else None
