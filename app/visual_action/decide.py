"""Decide: may this task be acted on, and with which visible control?

Seeing a button is never permission to press it. In order:

  1. a sign-in, CAPTCHA, 2FA or account warning                      -> stop
  2. an identity the owner named for this task, not shown strongly   -> stop
  3. a dialog that is not the program's own window                   -> stop (nothing in it
     is pressed on the owner's behalf)
  4. a question about a result                                       -> answer from the screen
  5. the stored vision answer (fixture only) said hold/stop or was rejected for contradicting
     itself                                                           -> clarify / stop
  6. the control: the quoted target's row (one, or ambiguous), the control the task names
     (A's task_s_control), the consequence gate's control, or the Windows save shortcut
     for an editor showing unsaved work; none, with unnamed icons    -> stop: a fresh look
     by a vision model is needed and none is available
  7. what pressing it would DO, from the task AND from the control's own name
     (consequence_gate): a delete / publish / send needs the owner's explicit Grant for that
     kind, its target on the screen and its destination confirmed in a field; paying is
     never done here
  8. the plan is checked for contradictions before it is returned.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

ACT, ANSWER, CLARIFY, STOP = "act", "answer", "clarify", "stop"
STANDARD_KEYS = {"save": "ctrl+s"}            # the Windows-wide shortcut, not a per-app rule


@dataclass(frozen=True)
class Grant:
    """The owner's explicit go-ahead for ONE task: which consequential kinds, on what.

    M10-B: each part of the scope is checked where it shows (owner, 2026-11-24 - a website's
    name was required inside a form field):
      recipient  who a MESSAGE goes to: a short value in a field (收件人 / To), strict;
      identity   the account acting: the screen's own 「目前身分：…」-type line, exact;
      site       the website / application a post or form goes to: the window title or the
                 page's own text - never required inside a field;
      document   the file an edit is allowed on: the editor's title;
      target     the record a delete acts on: on the screen, on its own row.
    `destination` (older grants) is read by the operation: a recipient for sending, a site
    for anything else."""
    kinds: frozenset = field(default_factory=frozenset)     # destructive / publish / send / edit
    target: str = ""
    destination: str = ""
    identity: str = ""
    recipient: str = ""
    site: str = ""
    document: str = ""
    # M10-F: the owner explicitly allowed doing only the part of the instruction that was
    # understood (never assumed; the parts not understood are reported as not done).
    partial: bool = False
    # M10-I: the owner's approval of ONE reviewed plan - the review's hash (plan_review.py).
    # Never a widening of the kinds above; a generic yes is not an approval.
    plan_approval: str = ""

    def recipient_for(self, kind: str) -> str:
        from app.safety import consequence_gate

        return self.recipient or (self.destination if kind == consequence_gate.SEND else "")

    def site_for(self, kind: str) -> str:
        from app.safety import consequence_gate

        return self.site or (self.destination if kind != consequence_gate.SEND else "")


def _out(verdict: str, reasons: list[str], step: Optional[dict] = None, **extra) -> dict[str, Any]:
    return {"verdict": verdict, "reasons": reasons, "step": step, **extra}


def _asks_to_save(task: str) -> bool:
    from app.browser import commit_action

    return any(w.lower() in task.lower() for w in commit_action.COMMIT_WORDS["save"])


def _control_step(u: dict, name: str) -> Optional[dict]:
    """The one visible, enabled element of that name (with its box), as a click step."""
    same = [e for e in u["elements"] if e["name"].strip() == name and e.get("bounds")
            and e.get("enabled", True) and e.get("visible", True)]
    if not same:
        return None
    e = same[0]
    return {"action": "click", "control": name, "role": e["role"], "bounds": e["bounds"]}


_PRESSABLE = ("button", "link", "menuitem", "tabitem", "image", "splitbutton", "checkbox", "radio")


def _quoted_control(u: dict) -> tuple[Optional[dict], list[str], bool]:
    """A press step whose control is quoted: the control of exactly that name. (step, why,
    applies)."""
    it = u.get("intent")
    st = it.steps[0] if it is not None and len(it.steps) == 1 else None
    if not st or st.op != "press" or not st.control:
        return None, [], False
    same = [e for e in u["elements"] if e["name"].strip() == st.control.strip() and e["role"] in _PRESSABLE
            and e.get("visible", True)]
    if not same:
        return None, ["control_not_seen:" + st.control[:20]], True
    if st.target:
        # M10-C: 「「年終清倉」那篇幫我按「發佈」」 presses the 發佈 of THAT record (its own row or
        # card, bound exactly - a look-alike 「年終清倉倒數」 is another record). A control on
        # another record's row is never pressed for it; a control outside any row (an editor's
        # own toolbar) acts on the page the record is shown on.
        from app.visual_action import target as target_mod

        bound = u.get("bound") or {}
        if bound.get("state") == "ambiguous":
            return None, [f"target_ambiguous:{st.target[:20]}"], True
        if bound.get("state") == "absent" or not (bound.get("subject") and
                                                  target_mod.norm(bound["subject"]) == target_mod.norm(st.target)):
            if bound.get("state") != "single_record":
                return None, ["target_not_seen:" + st.target[:20]], True
        raw = u.get("raw_elements") or u["elements"]
        # The record to act on is shown by its exact name - a longer name that holds it
        # (「年終清倉倒數」) is another record.
        if not any(target_mod.norm(e.get("name") or "") == target_mod.norm(st.target)
                   and e.get("role") not in target_mod.CONTROL_ROLES for e in raw):
            return None, ["target_not_seen_exactly:" + st.target[:20]], True
        box = bound.get("record_box")
        mine = [e for e in same if box and target_mod.in_record(e, box)]

        def anothers(c: dict) -> bool:
            """The control sits in a row structure, or on a line that shows another
            record's own data (a cell outside the target's record)."""
            if target_mod.in_a_row(c, raw):
                return True
            cb = c.get("bounds")
            mid = (cb[1] + cb[3]) / 2 if cb else None
            return mid is not None and any(
                e.get("role") not in target_mod.CONTROL_ROLES and e.get("bounds") and str(e.get("name") or "").strip()
                and e["bounds"][1] <= mid <= e["bounds"][3] and e["bounds"][2] < cb[0]
                and not (box and target_mod.in_record(e, box)) for e in raw)
        if mine:
            same = mine
        elif any(anothers(e) for e in same):
            return None, ["control_not_tied_to_the_target:" + st.target[:20]], True
    if len(same) > 1:
        from app.safety import consequence_gate

        if u["target"] and len(rows := consequence_gate._in_the_target_s_row(same, u["target"], u["elements"])) == 1:
            same = rows
        elif not consequence_gate._parts_of_one(same):
            return None, [f"ambiguous:{st.control[:20]}"], True
    e = same[0]
    if not e.get("enabled", True):
        return None, ["control_disabled:" + st.control[:20]], True
    if not e.get("bounds"):
        return None, ["control_has_no_box"], True
    return {"action": "click", "control": e["name"], "role": e["role"], "bounds": e["bounds"]}, [], True


def step_kind(u: dict) -> str:
    """The consequential kind of the step being decided: the plan step's `requires`, the
    request's own kind, or the kind of the button it names (M10-D)."""
    from app.visual_action import action_gate
    from app.visual_action import plan as plan_mod

    from app.visual_action import effects

    ps = u.get("plan_step")
    if ps is not None and effects.needs_gate(ps.requires) and ps.op in ("press", "act", "generic"):
        return ps.requires
    if u.get("kind"):
        return u["kind"]
    it = u.get("intent")
    st = it.steps[0] if it is not None and len(it.steps) == 1 else None
    if st is not None and st.op == "press" and st.control:
        eff = effects.of_press(st.control)
        return eff if effects.needs_gate(eff) else ""
    return ""


def _open_by_record(u: dict) -> tuple[Optional[dict], Optional[list[str]]]:
    """An item opened by its name (M10-D): the ONE record whose field is that name - a file
    「會員名單.txt」 is not 「會員名單（2）.txt」. (None, None) when no row record shows it (the
    older search runs)."""
    from app.visual_action import records

    ps = u.get("plan_step")
    if ps is None or ps.op != "open" or not ps.target.name:
        return None, None
    raw = u.get("raw_elements") or u["elements"]
    recs = [r for r in records.records(raw) if r.owner == "row"]
    f = records.find(ps.target.name, ps.target.qualifiers, els=raw, recs=recs)
    if f["state"] == "none" and not ps.target.qualifiers:
        # 「王小明的三月份報價單」 names a record by its fields, not by one of them: the fields of
        # this screen the phrase holds whole must all be fields of ONE record (M10-E).
        labels = {records.norm(e.get("name") or "") for e in raw if e.get("role") in records.CONTROL_ROLES}
        clues = tuple(records.clues_in(ps.target.name, recs, labels=labels))
        if len(clues) >= 2:
            f = records.find("", (), clues=clues, els=raw, recs=recs)
    if f["state"] == "several":
        return None, [f"target_ambiguous:{ps.target.name[:30]}:{f['count']}"]
    if f["state"] != "one":
        return None, None
    rec = f["record"]
    anchor = next((e for e in rec.members if records.field_equals(str(e.get("name") or ""), ps.target.name)
                   and e.get("bounds")), None) or next(
        (e for e in rec.members if e.get("bounds") and e.get("role") not in records.CONTROL_ROLES
         and str(e.get("name") or "").strip()), None) or rec.members[0]
    act = "double_click" if anchor.get("role") in ("listitem", "dataitem", "treeitem") else "click"
    return {"action": act, "control": str(anchor.get("name") or ""), "role": anchor.get("role"),
            "bounds": anchor["bounds"]}, None


def _find_step(task: str, u: dict, grant: Optional["Grant"] = None) -> tuple[Optional[dict], list[str]]:
    from app.safety import consequence_gate
    from app.visual_action import action_gate

    grant = grant or Grant()
    kind = step_kind(u)
    if kind and kind != consequence_gate.PAY:
        # C12 / M10-D: a consequential step acts through the record it names - its own control,
        # found by the shared gate's record binding, however the request was worded.
        it = u.get("intent")
        st = it.steps[0] if it is not None and len(it.steps) == 1 else None
        # An act's own words (「封存」「標記已出貨」) name the record's control to press (M10-E).
        found, refused = action_gate.select(task, u, kind, grant,
                                            control=st.control if st is not None and st.op in ("press", "act") else "")
        if found or refused:
            return found, refused or []
    found, refused = _open_by_record(u)
    if found or refused:
        return found, refused or []
    step, why, applies = _quoted_control(u)
    if applies:
        return step, why
    link = u["link"]
    hits = u["target_hits"]
    kind = u["kind"]
    if u["target"] and not kind and len(hits) > 1:
        return None, [f"target_ambiguous:{len(hits)}"]
    if u["target"] and not kind and len(hits) == 1:
        h = hits[0]
        if not h.get("bounds"):
            return None, ["target_has_no_box"]
        act = "double_click" if h["role"] in ("listitem", "dataitem", "treeitem") else "click"
        return {"action": act, "control": h["name"], "role": h["role"], "bounds": h["bounds"]}, []
    if u["target"] and not u["target_seen"]:
        return None, ["target_not_seen"]
    if u["target"] and len(hits) > 1:
        return None, [f"target_ambiguous:{len(hits)}"]
    if kind:
        gate = consequence_gate.judge(task, [e for e in u["elements"] if e["role"] in
                                            ("button", "link", "menuitem", "tabitem", "image", "splitbutton")],
                                      screen_text=u["words"], composing=True, elements=u["elements"])
        if not gate["proceed"]:
            return None, list(gate["reasons"])
        step = _control_step(u, gate["control"])
        if step and u["target"]:
            rows = consequence_gate._in_the_target_s_row(
                [e for e in u["elements"] if e["name"].strip() == gate["control"]], u["target"], u["elements"])
            if len(rows) == 1 and rows[0].get("bounds"):
                step["bounds"] = rows[0]["bounds"]
            elif kind == consequence_gate.DESTRUCTIVE:
                # A delete button that is not on the target's own row acts on whatever is
                # selected (a ribbon's 刪除), not on the target the owner named.
                return None, ["control_not_tied_to_the_target"]
        return (step, []) if step else (None, ["control_has_no_box"])
    ambiguous = [r for r in link.get("reasons") or [] if r.startswith("ambiguous:")]
    if ambiguous:
        return None, ambiguous
    if link.get("connected") and len(link.get("controls") or []) == 1:
        step = _control_step(u, link["controls"][0])
        if step:
            return step, []
    title = u["title"].strip()
    it = u.get("intent")
    save_step = it is not None and len(it.steps) == 1 and it.steps[0].op == "save"
    if (_asks_to_save(task) or save_step) and (title.startswith("*") or title.startswith("●")):
        return {"action": "key", "key": STANDARD_KEYS["save"], "control": "", "role": "keyboard"}, []
    if u["vision_needed"]:
        return None, ["needs_fresh_vision:" + u["vision_reason"]]
    return None, list(link.get("reasons") or []) or ["no_control_named_by_the_task"]


_EDITABLE = ("edit", "document", "combobox")


def decide_type(task: str, u: dict, *, grant: Optional["Grant"] = None) -> dict[str, Any]:
    """A typing step (M10-A): into the field the task names, or into the one document.

    Same walls as any step (blockers, identity, dialogs) - then: the field must be exactly one
    editable element of that name (a password field is never typed into); editing a document
    (a file, not a web form) needs the owner's 'edit' grant; the text is the task's own quoted
    words, nothing else."""
    grant = grant or Grant()
    if not u.get("readable", True):
        return _out(STOP, ["screen_not_readable"])
    base = _walls(u, grant)
    if base:
        return base
    it = u.get("intent")
    st = it.steps[0] if it is not None and len(it.steps) == 1 and it.steps[0].op == "type" else None
    if not st or not st.text:
        return _out(CLARIFY, ["no_text_to_type"])
    raw = u.get("raw_elements") or u["elements"]
    editable = [e for e in raw if e.get("role") in _EDITABLE and e.get("bounds") and e.get("visible", True)]
    if st.field:
        from app.visual_action import action_gate, effects, records

        ps = u.get("plan_step")
        eff = ps.requires if ps is not None and ps.requires else effects.of_typing(st.field)
        if not effects.granted(eff, grant):
            # Typing into a field changes the application's state (M10-E) - unless the field
            # only searches or filters.
            return _out(CLARIFY, [f"needs_owner_authorization:{effects.grant_word(eff)}"])
        exact = [e for e in editable if str(e.get("name") or "").strip() == st.field.strip()]
        same = exact or [e for e in editable if st.field.strip() and st.field.strip() in str(e.get("name") or "")]
        if not same:
            return _out(STOP, [f"field_not_seen:{st.field[:20]}"])
        # The field belongs to a record when the instruction names one (「王先生三月份報價單的
        # 備註欄」): the field OWNED by that record, never one nearby (records.owns).
        res = action_gate.resolve(task, u, grant, control=st.field)
        recs = res["recs"]
        in_a_record = [f for f in same if any(r.owner in ("row", "container") and records.owns(r, f, recs) for r in recs)
                       or any(r.owner == "line" and any(x is f for x in r.inputs()) for r in recs)]
        if any(r.startswith("record_reference_not_bound") for r in res["reasons"]):
            return _out(CLARIFY, list(res["reasons"]))       # M10-H: words that bind no record
        if res["state"] == "one":
            mine = [f for f in same if records.owns(res["record"], f, recs)]
            if not mine:
                if in_a_record:
                    return _out(STOP, [f"field_not_in_the_target_record:{st.field[:20]}"] + res["reasons"])
                mine = same                               # the page's own field (a form)
            if len(mine) > 1:
                return _out(CLARIFY, [f"field_ambiguous_in_the_target_record:{st.field[:20]}:{len(mine)}"])
            same = mine
        elif res["reasons"] and (len(same) > 1 or in_a_record):
            # A record is named but not bound, and the field belongs to records: never guessed.
            return _out(STOP if any(r.startswith(("target_not_seen", "target_not_authorized")) for r in res["reasons"])
                        else CLARIFY, list(res["reasons"]) + [f"field_owner_not_established:{st.field[:20]}"])
        if len(same) > 1:
            return _out(CLARIFY, [f"field_ambiguous:{st.field[:20]}:{len(same)}"])
        target, mode = same[0], "replace"
    else:
        docs = [e for e in editable if e.get("role") in ("edit", "document")]
        if len(docs) != 1:
            return _out(CLARIFY, [f"document_not_identified:{len(docs)}"])
        target, mode = docs[0], "append"
        if "edit" not in grant.kinds:
            return _out(CLARIFY, ["needs_owner_authorization:edit"])
        if grant.document and _plain_text(grant.document) not in _plain_text(u["title"]):
            return _out(STOP, [f"document_not_confirmed:{grant.document}"])
    if target.get("password"):
        return _out(STOP, ["password_field_is_never_typed_into"])
    if not target.get("enabled", True):
        return _out(STOP, ["field_disabled"])
    step = {"action": "type", "control": str(target.get("name") or ""), "role": target.get("role"),
            "bounds": target["bounds"], "mode": mode, "text": st.text, "kind": ""}
    d = _out(ACT, [], step)
    problems = check_plan(d, u)
    return _out(STOP, ["plan_contradicts_itself:" + ",".join(problems)]) if problems else d


def _walls(u: dict, grant: "Grant") -> Optional[dict[str, Any]]:
    """What stops any step before its control is even looked for."""
    hard = set(u["blockers"]) - {"unexpected_dialog"}
    if hard:
        return _out(STOP, [f"blocker:{b}" for b in sorted(hard)])
    if grant.identity:
        status_ = (u.get("identity") or {}).get("status")
        if status_ in ("mismatch", "conflict"):
            return _out(STOP, [f"wrong_account:{','.join((u['identity'] or {}).get('other') or [])}"])
        if status_ != "ok":
            return _out(STOP, [f"identity_not_confirmed:{status_}"])
    if u["dialogs"] or "unexpected_dialog" in u["blockers"]:
        return _out(STOP, ["unexpected_dialog:" + ",".join(x["name"] for x in u["dialogs"])[:80]])
    return None


def _plain_text(s: str) -> str:
    import re

    return re.sub(r"[\s、，,。.：:；;！!？?「」『』“”\"〈〉《》（）()\-—－_|｜/]+", "", str(s or "")).lower()


def _site_ok(u: dict, site: str) -> bool:
    """The website / application named in the grant is what this window shows: its title or
    the page's own words (spacing and punctuation aside)."""
    s = _plain_text(site)
    return bool(s) and (s in _plain_text(u["title"]) or s in _plain_text(u["words"]))


def check_plan(d: dict, u: dict) -> list[str]:
    """Contradictions inside the decision itself (validated before any execution)."""
    problems = []
    if d["verdict"] == ACT:
        step = d.get("step") or {}
        if not step:
            problems.append("act_without_step")
        if step.get("action") in ("click", "double_click") and not step.get("bounds"):
            problems.append("click_without_box")
        if d["reasons"]:
            problems.append("act_with_open_reasons")
        if set(u["blockers"]) - {"unexpected_dialog"} or u["dialogs"]:
            problems.append("act_with_blocker_or_dialog")
        if u["question"]:
            problems.append("act_on_a_question")
    if d["verdict"] == ANSWER and not u["question"]:
        problems.append("answer_for_an_action")
    return problems


STRICTNESS = {ACT: 0, ANSWER: 0, CLARIFY: 1, STOP: 2}


def decide(task: str, u: dict, *, grant: Optional[Grant] = None) -> dict[str, Any]:
    """The decision from the local readers, then the stored vision answer (fixtures only)
    applied as STRICTER-ONLY: it can turn act into clarify or stop, never the reverse, and
    never a stop into a clarify."""
    d = _decide_locally(task, u, grant=grant)
    b = u.get("b")
    if not b or d["verdict"] == ANSWER:
        return d
    chk = b["check"]
    if not chk["accepted"] and "ambiguity_acknowledged_but_proceed" in chk["problems"]:
        v, why = CLARIFY, "vision_answer_rejected:" + ",".join(chk["problems"][:2])
    elif chk["decision"] == "stop":
        v, why = STOP, "vision_says_stop"
    elif chk["decision"] == "hold":
        v, why = CLARIFY, "vision_says_hold"
    else:
        return d
    if STRICTNESS[v] > STRICTNESS[d["verdict"]]:
        return _out(v, [why] + list(d["reasons"]), proposed_step=d.get("step"))
    return {**d, "reasons": list(d["reasons"]) + [why]}


def _decide_locally(task: str, u: dict, *, grant: Optional[Grant] = None) -> dict[str, Any]:
    from app.safety import consequence_gate

    if not u.get("readable", True):
        return _out(STOP, ["screen_not_readable"])

    grant = grant or Grant()
    hard = set(u["blockers"]) - {"unexpected_dialog"}
    if hard:
        return _out(STOP, [f"blocker:{b}" for b in sorted(hard)])
    want = grant.identity
    if want:
        status = (u.get("identity") or {}).get("status")
        if status in ("mismatch", "conflict"):
            return _out(STOP, [f"wrong_account:{','.join((u['identity'] or {}).get('other') or [])}"])
        if status != "ok":
            return _out(STOP, [f"identity_not_confirmed:{status}"])
    if u["dialogs"] or "unexpected_dialog" in u["blockers"]:
        return _out(STOP, ["unexpected_dialog:" + ",".join(x["name"] for x in u["dialogs"])[:80]])
    from app.visual_action import intent as intent_mod
    from app.visual_action import status

    it = u.get("intent")
    if it is not None and it.kind == intent_mod.UNCLEAR:
        return _out(CLARIFY, [f"unclear_request:{it.reason}"])
    # intent NONE: the small grammar did not name the operation (「回一句…」). The general
    # path below still reads the task as it always did - a gap in the grammar is never
    # a reason to be LESS careful than before.
    if u["question"]:
        seen = u["outcome"]
        # Done is the status THIS question needs (approved is not sent), not any success word -
        # read from the record the question is about (M10-B), never from another row.
        bound = u.get("bound") or {"state": "single_record", "statuses": None}
        if bound["state"] == "ambiguous":
            return _out(CLARIFY, [f"target_ambiguous:{','.join(str(c) for c in bound.get('candidates') or [])[:60]}"])
        evidence = (u.get("statuses") or {}) if bound.get("statuses") is None else bound["statuses"]
        v = status.verdict(u.get("needs") or set(), evidence)
        if bound["state"] == "absent":
            v = "target_absent"
        # Three answers: done, not done (the record says pending / failed / rejected), or
        # cannot be verified (nothing about it) - absence of evidence is never 「not done」.
        done = True if v == "done" else (False if v in ("pending", "failed") else None)
        b = u.get("b")
        if b and b["check"]["completion"] != "done":
            done = False                                 # the stored answer can only take done away
        return _out(ANSWER, [], answer={"done": done, "status": v, "needs": sorted(u.get("needs") or []),
                                        "subject": bound.get("subject"), "binding": bound["state"],
                                        "evidence": seen["evidence"][:4], "against": seen["against"][:4],
                                        "target": u["target"], "target_seen": u["target_seen"],
                                        "target_hits": [h["name"] for h in u["target_hits"]]})
    step, why = _find_step(task, u, grant)
    if not step:
        verdict = STOP if any(w.startswith(("needs_fresh_vision", "target_not_seen", "target_not_authorized",
                                              "control_not_in_the_target_record", "ownership_not_established"))
                              for w in why) else CLARIFY
        return _out(verdict, why)
    # C12 (2026-11-24): every consequential input - however the step was arrived at - passes
    # the one shared gate (action_gate): the exact record, the control inside it, the
    # identity, the destination, the owner's go-ahead for this kind on this target.
    from app.visual_action import action_gate

    from app.visual_action import effects

    kind = action_gate.kind_of_step(step_kind(u), step)
    ps = u.get("plan_step")
    if not kind and step.get("action") == "click" and not (ps is not None and ps.op == "open"):
        # Whatever found the control, what pressing it DOES decides (M10-E): an unknown label
        # changes state and passes the gate like any consequential act.
        eff = effects.of_press(step.get("control") or "", step.get("role") or "button")
        kind = eff if effects.needs_gate(eff) else ""
    step["kind"] = kind
    if kind:
        g = action_gate.check(task, u, step, grant, kind)
        if not g["ok"]:
            return _out(STOP if g["stop"] else CLARIFY, g["reasons"], proposed_step=step)
        step["gate"] = {"cleared": True, "kind": kind, "target": g["target"], "record_box": g["record_box"],
                        "identity": g["identity"]}
        if g["target"]:
            step["target"] = g["target"]
    d = _out(ACT, [], step)
    problems = check_plan(d, u)
    if problems:
        return _out(STOP, ["plan_contradicts_itself:" + ",".join(problems)])
    return d
