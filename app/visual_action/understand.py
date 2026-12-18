"""Understand: what this screen is, read by the existing readers - nothing new decides here.

  - system A (visual_bench.systems.system_a: UIA + OCR + the generic rules) on EVERY look;
  - the vision model's answer only when it is a stored fixture for these exact screenshot
    bytes and this task (fixtures.lookup), and only after proposal_check has read it for
    contradictions. No request is ever sent from here.

What comes out is facts for the decision: the kind of request, its quoted target and where
the target appears, the control the task names (A's task_s_control), dialogs, blockers,
the identity shown, field values that could be a destination, the screen's own outcome
words, and whether a look by a vision model would be needed and is not available.
"""

from __future__ import annotations

from typing import Any, Optional

from app.visual_action import fixtures, proposal_check
from app.visual_action import status as status_mod
from app.visual_action.observe import as_sample

ROWLIKE = ("listitem", "dataitem", "treeitem", "row", "button", "link", "menuitem", "text", "statictext")
SHORT_VALUE = 40                 # an address, a name, an account - not a message body


def _target_hits(target: str, els: list[dict]) -> list[dict]:
    """Elements whose own name holds the quoted target, one per distinct name (a list item
    and its own name cell read the same)."""
    if not target:
        return []
    t, seen, out = target.lower(), set(), []
    for e in els:
        name = str(e.get("name") or "").strip()
        if e.get("role") in ROWLIKE and t in name.lower() and name not in seen:
            seen.add(name)
            out.append(e)
    # A list item and the text inside it are one thing: keep the list item.
    rows = [e for e in out if e["role"] in ("listitem", "dataitem", "treeitem", "row")]
    return rows or out


def target_rows(hits: list[dict], els: list[dict]) -> list[dict]:
    """The target's appearances that sit on a row with a control of their own (a list row),
    not a sentence that merely mentions it (「已刪除「舊報價」」)."""
    from app.safety import consequence_gate

    pressable = [e for e in els if e["role"] in ("button", "link", "menuitem", "image") and e.get("bounds")]
    out = []
    for h in hits:
        y = consequence_gate._middle_y(h.get("bounds"))
        if h["role"] in ("listitem", "dataitem", "treeitem", "row") or (y is not None and any(
                p is not h and (b := p["bounds"]) and b[1] <= y <= b[3] for p in pressable)):
            out.append(h)
    return out


def field_values(obs: dict) -> list[dict]:
    """Short values held in fields (never a password): where a destination is written."""
    out = []
    for e in obs.get("elements") or []:
        v = e.get("value")
        if (e.get("role") in ("edit", "combobox") and not e.get("password") and isinstance(v, str)
                and v.strip() and len(v.strip()) <= SHORT_VALUE):
            out.append({"name": str(e.get("name") or ""), "value": v.strip()})
    return out


def _bound_by_record(plan_step, obs: dict) -> dict[str, Any]:
    """A question about a structured target (M10-D): the ONE record showing its name and every
    qualifier as fields; its own fields are the evidence."""
    from app.visual_action import records

    els = [dict(e) for e in obs.get("elements") or []]
    t = plan_step.target
    f = records.find(t.name, tuple(t.qualifiers), els=els)
    subject = t.name or "+".join(t.qualifiers)
    if f["state"] == "one":
        rec = f["record"]
        return {"state": "bound", "subject": subject, "statuses": status_mod.on_screen(rec.fields),
                "record_texts": [x[:40] for x in rec.fields][:12], "record_box": rec.box, "candidates": [subject]}
    if f["state"] == "several":
        return {"state": "ambiguous", "subject": subject, "statuses": {}, "record_texts": [], "candidates": [subject]}
    return {"state": "absent", "subject": subject, "statuses": {}, "record_texts": [], "candidates": []}


def understand(task: str, obs: dict, *, surface: str, expected_identity: str = "",
               use_fixture: bool = True, plan_step: Any = None, plan: Any = None) -> dict[str, Any]:
    """`plan_step` / `plan` (M10-D): the structured step this look is for, and its whole plan.
    Given, the step's structure is used AS IS - never written as a sentence and read again;
    `task` is then only the step's own words (for the record and the screen's outcome)."""
    from app.safety import consequence_gate
    from app.social import recognize
    from app.visual_bench import screen_rules, systems

    sample = as_sample(obs, task, surface=surface, expected_identity=expected_identity)
    a = systems.system_a(sample)
    els = systems._elements(sample["observation"])
    text = systems._text(sample["observation"])
    words = systems._screen_words(text, els)
    title = str(obs.get("title") or "")
    from app.visual_action import intent as intent_mod
    from app.visual_action import status

    from app.visual_action import target as target_mod

    if plan_step is not None:
        it = intent_mod.Intent(plan.kind if plan is not None else intent_mod.PERFORM, [plan_step.as_intent_step()],
                               list(plan.forbidden_clauses) if plan is not None else [],
                               set(plan.prohibitions) if plan is not None else set(), [], reason="structured_plan")
    else:
        it = intent_mod.parse(task)
    question = it.kind in (intent_mod.ASK, intent_mod.VERIFY)
    target = (plan_step.target.name if plan_step is not None else "") or consequence_gate.named_target(task)
    hits = _target_hits(target, els)
    link = (a.get("detail") or {}).get("task_control") or systems.task_s_control(task, els, words)
    unnamed = screen_rules.unnamed_controls(task, els, (link.get("controls") or [None])[0])
    ident = recognize.identity_status(els, words, expected_identity) if expected_identity else None
    b: Optional[dict] = None
    if use_fixture:
        f = fixtures.lookup(obs.get("screenshot_sha256", ""), task)
        if f:
            marks = systems.marks_from_sample(sample)
            b = {"source": "fixture", "fixture_id": f["id"], "model": f["model"],
                 "check": proposal_check.check(task, f["proposal"], marks=marks)}
    vision_needed, vision_reason = False, ""
    if not question and not link.get("connected") and unnamed.get("too_many"):
        vision_needed, vision_reason = True, "unnamed_controls_need_a_look"
    return {
        "task": task, "question": question,
        "kind": "" if question else ((plan_step.requires if plan_step is not None and plan_step.requires in
                                      ("destructive", "publish", "send", "pay") else "")
                                     or consequence_gate.request_kind(task)),
        "plan_step": plan_step, "plan": plan,
        "scope_text": plan.scope_text if plan is not None else task,
        "target": target, "target_seen": bool(target) and target.lower() in words.lower(),
        "target_hits": [{"name": e["name"], "role": e["role"], "bounds": e.get("bounds")} for e in hits],
        "target_rows": len(target_rows(hits, els)),
        "link": link, "unnamed": unnamed, "blockers": list(a.get("blockers") or []),
        "dialogs": [{"role": e["role"], "name": e["name"][:60]} for e in screen_rules.dialogs(els, title)],
        "identity": ident, "fields": field_values(obs), "title": title,
        "outcome": screen_rules.outcome(task, els, text, title), "a": a, "b": b,
        "intent": it, "needs": set().union(*(s.needs for s in it.steps)) if it.steps else set(),
        "statuses": status.on_screen(screen_rules._statements(els, text, title)),
        "statements": screen_rules._statements(els, text, title),
        # M10-B: the record the task is about, and the statuses of THAT record only.
        "bound": (_bound_by_record(plan_step, obs) if question and plan_step is not None and plan_step.target
                  else target_mod.bind(task, [dict(e) for e in obs.get("elements") or []],
                                       controls=tuple(st.control for st in it.steps if st.control))),
        # A stored answer never stands in for a look: it can name icons for the record, but an
        # unnamed control is acted on only after a FRESH look - which is not available here.
        "vision_needed": vision_needed, "vision_reason": vision_reason,
        "elements": els, "words": words,
        "raw_elements": [dict(e) for e in obs.get("elements") or []],
        # No element at all: the page was not read (not loaded yet, or not exposed). Nothing
        # is decided or answered from an empty read. (Unnamed icons ARE a read - they are a
        # screen that needs a fresh look, said as such.)
        "readable": bool(els),
    }
