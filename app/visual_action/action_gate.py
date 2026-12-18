"""The one gate every consequential input passes (C12 fix 2026-11-24; records M10-D 2026-11-25).

M10-C's independent run asked 「春節公休公告那篇幫我發佈出去」 on a list that also showed
「春節公休公告（草稿二）」, and the look-alike's 發佈 was pressed. C12 put every consequential
step through this one gate. M10-D binds the target to a RECORD of the screen's own structure
(records.py) - a row, a container, a line, the page - and its fields, never to a string:

  1. the kind of act: from the task, the plan step's `requires` and the control's own name;
     paying is never done here; the owner's grant must name the kind;
  2. the target: the plan step's target name and qualifiers, a quoted name or an id in the
     instruction, the grant's target, and the fields of this screen the instruction names
     whole (clues). Exactly ONE record must show the name as a whole field, every qualifier
     and every discriminating clue as fields of the SAME record - several, or none, refuse;
     the grant's target must be a field of that record;
  3. the control: one the record OWNS (records.owns: inside its row / container, on its line,
     or a page-level control of a page that shows no repeated records). A neighbour's control,
     a toolbar acting on a list's selection, two same-named controls in the record - refuse.
     Ownership the structure cannot establish - refuse;
  4. identity and destination: a recipient confirmed in a field or by the record's own field,
     a site on the page;
  5. any missing or unclear part refuses. Nothing is inferred or picked.

A cleared step carries `gate` with the record's identity: verify reads the result from that
same record (records.refind), and run / the real actor refuse a consequential click without it.
"""

from __future__ import annotations

import re

from typing import Any, Optional

from app.visual_action import records

# Operations whose input goes out of this computer or cannot be taken back, read by the
# vocabulary the status reader already has (status._OPERATIONS) - and the grant kind each needs.
_KIND_OF_OPERATION = {"delete": "destructive", "pay": "pay", "send": "send", "publish": "publish",
                      "submit": "publish", "apply": "publish", "upload": "upload", "approve": "approve",
                      "book": "book"}
# Reasons that mean 「the wrong thing would be acted on」: a stop, never a question.
_STOPS = ("target_not_authorized", "control_not_in_the_target_record", "target_not_seen_exactly",
          "recipient_not_confirmed", "site_not_confirmed", "wrong_account", "identity_not_confirmed",
          "ownership_not_established")
_BUTTONS = ("button", "link", "menuitem", "splitbutton", "hyperlink")


def kind_of_step(task_kind: str, step: dict) -> str:
    """The consequential kind of this step for this task, or ''. A button's own name that
    names an outward operation (核准, 上傳, 預約, 提交 ...) makes it consequential too - read
    by the status reader's operations, not by a new list; an item opened by its name (a file
    called 「上傳說明.txt」) is not an act."""
    from app.safety import consequence_gate
    from app.visual_action import status

    control = str(step.get("control") or "")
    k = task_kind or consequence_gate.kind_of(control)
    if k:
        return k
    if step.get("action") == "click" and step.get("role") in _BUTTONS:
        return _KIND_OF_OPERATION.get(status.operation_of(control), "")
    return ""


def _raw(u: dict) -> list[dict]:
    return u.get("raw_elements") or u.get("elements") or []


def _elsewhere(u: dict, control: str, grant) -> set[str]:
    """Names the task gives another role: the control pressed, what is typed, the fields, the
    account, the site, the document. None of these names the record acted on. (A recipient
    DOES: a listed message is identified by its own 收件人 field.)"""
    out = {control or "", grant.identity, grant.site, grant.document}
    ps = u.get("plan_step")
    plan = u.get("plan")
    for st in (plan.steps if plan is not None else ([ps] if ps is not None else [])):
        out |= {st.control, st.field, st.text}
    it = u.get("intent")
    for st in (it.steps if it is not None else []):
        out |= {st.control, st.field, st.text}
    return {records.norm(x) for x in out if x and str(x).strip()}


def resolve(task: str, u: dict, grant, *, control: str = "") -> dict[str, Any]:
    """The record this act is on. {'state': one / none / several / unnamed, 'record', 'name',
    'qualifiers', 'clues', 'recs', 'reasons'}."""
    from app.safety import consequence_gate
    from app.visual_action import target as target_mod

    raw = _raw(u)
    recs = records.records(raw)
    ps = u.get("plan_step")
    # The record phrase of this step (「王先生三月份報價單」) when the instruction gave one,
    # else the whole instruction (without what it forbids).
    scope = (ps.scope if ps is not None and getattr(ps, "scope", "") else "") or u.get("scope_text") or task
    elsewhere = _elsewhere(u, control, grant)
    name = ps.target.name if ps is not None and ps.target.name and records.norm(ps.target.name) not in elsewhere else ""
    named_by = "plan" if name else ""
    quals = tuple(q for q in (ps.target.qualifiers if ps is not None else ()) if q)
    if not name:
        name = next((q for q in target_mod.quoted(scope) if records.norm(q) not in elsewhere), "")
        named_by = "quote" if name else ""
    if not name:
        n = consequence_gate.named_target(scope)
        if n and re.fullmatch(r"[A-Za-z]{0,4}-?\d{3,}(?:-?[A-Za-z0-9]+)*", n) and not any(n in str(x) for x in elsewhere):
            name, named_by = n, "id"
    if not name and grant.target:
        name, named_by = grant.target, "grant"
    labels = {records.norm(e.get("name") or "") for e in raw if e.get("role") in records.CONTROL_ROLES}
    clues = tuple(records.clues_in(scope, recs, elsewhere=elsewhere, labels=labels))
    f = records.find(name, quals, clues=clues, els=raw, recs=recs)
    out = {"state": f["state"], "record": f["record"], "name": name, "qualifiers": quals, "clues": f["clues"],
           "recs": recs, "reasons": [], "similar": f["similar"], "named_by": named_by}
    own_words = bool(ps is not None and getattr(ps, "scope", ""))
    if own_words and named_by in ("", "grant") and not quals and not clues and not (
            named_by == "grant" and records.norm(grant.target) in records.norm(ps.scope)):
        # M10-H (G27): the step names its record with words of its own (「附加的那個就照老樣子」),
        # and none of them identifies a record on this screen - the record was found only through
        # the owner's grant. A phrase that binds nothing is not a record reference: never ignored.
        out["reasons"].append("record_reference_not_bound:" + str(ps.scope)[:30])
        out.update(state="unbound", record=None)
        return out
    if f["state"] == "one" and grant.target and not f["record"].has(grant.target):
        # The task names one record, the owner's go-ahead another: neither is acted on.
        out["reasons"].append(f"target_not_authorized:{(name or ','.join(f['clues']))[:20]}|{grant.target[:20]}")
    elif f["state"] == "one" and grant.target and not _names_the_record(f["record"], recs, grant.target, task_instruction(u, task)):
        # M10-I (H18): the go-ahead's name stands in this record only as WHO IT GOES TO (its
        # 收件人 column) - a recipient is never the record. Only a message the instruction itself
        # points at by its addressee (「寄給黃郁婷的那封」) is named by its recipient.
        out["reasons"].append(f"target_not_authorized:named_only_as_recipient|{grant.target[:20]}")
    elif f["state"] == "none":
        out["reasons"].append("target_not_seen_exactly:" + (name or "+".join(list(quals) + list(f["clues"])))[:30]
                              + (f"|only_similar:{','.join(f['similar'][:2])}" if f["similar"] else ""))
    elif f["state"] == "several":
        out["reasons"].append(f"target_ambiguous:{(name or '+'.join(f['clues']))[:30]}:{f['count']}")
    return out


def _names_the_record(rec, recs, target: str, instruction: str) -> bool:
    from app.visual_action import accounting

    if records.has_outside_label(rec, recs, target, records.RECIPIENT_LABEL_RE):
        return True
    return any(records.norm(target) == records.norm(n) or records.norm(target) in records.norm(n)
               for n in accounting.addressed_names(instruction))


def _owned(res: dict, raw: list[dict]) -> list[dict]:
    rec = res["record"]
    return [e for e in raw if e.get("role") in records.PRESSABLE and str(e.get("name") or "").strip()
            and e.get("visible", True) and records.owns(rec, e, res["recs"])]


def _names_its_object(label: str, want: str) -> bool:
    """The control's label is an operation word followed or preceded by exactly `want`
    (「刪除過期品項」 for 「過期品項」)."""
    from app.visual_action import status

    op = status.operation_of(label)
    if not op or not want:
        return False
    pattern = dict((n, rx) for n, rx, _ in status._OPERATIONS_RE)[op]
    rest = pattern.sub("", label, count=1)
    return bool(rest.strip()) and records.norm(rest) == records.norm(want)


def _act_form(s: str) -> str:
    t = records.norm(s)
    t = re.sub(r"(起來|掉|出去|一下|好)$", "", t)
    t = re.sub(r"(?<=.)[成為](?=.)", "", t)
    return t if len(t) >= 2 else ""


def select(task: str, u: dict, kind: str, grant, *, control: str = "") -> tuple[Optional[dict], Optional[list[str]]]:
    """The control for a consequential step on its record. (step, None) found; (None, reasons)
    refused; (None, None) no record named or bound - the page's own control is looked for as
    before, and check() still judges it."""
    from app.safety import consequence_gate

    res = resolve(task, u, grant, control=control)
    if res["state"] == "unnamed":
        return None, None
    if res["state"] == "none" and control and _names_its_object(control, res["name"]):
        return None, None                         # the control says what it acts on (check() decides)
    if res["reasons"]:
        return None, res["reasons"]
    raw = _raw(u)
    owned = _owned(res, raw)
    from app.visual_action import effects

    if control:
        mine = [e for e in owned if str(e["name"]).strip() == control.strip()]
        if not mine:
            # The same act said with a resultative 成 / 為 or a complement (「標記成已出貨」 for the
            # record's own 「標記已出貨」) - one control of this record only.
            alike = [e for e in owned if _act_form(e["name"]) and _act_form(e["name"]) == _act_form(control)]
            mine = alike if len(alike) == 1 else []
        if not mine and kind in effects.OUTWARD:
            # 「發佈出去」 names the act, not the label: the record's own control of that kind.
            mine = consequence_gate._the_control(kind, owned) or [
                e for e in owned if kind_of_step("", {"control": e["name"], "action": "click", "role": e.get("role")}) == kind]
    else:
        mine = consequence_gate._the_control(kind, owned) or [
            e for e in owned if kind_of_step("", {"control": e["name"], "action": "click", "role": e.get("role")}) == kind]
        if not mine and kind in (effects.CHANGE, effects.EDIT):
            # 「把X封存」: the record's own control whose whole label ends the instruction's words.
            ps = u.get("plan_step")
            said = records.norm((ps.scope if ps is not None and ps.scope else "") or task)
            mine = [e for e in owned if len(records.norm(e["name"])) >= 2 and said.endswith(records.norm(e["name"]))]
        mine = [e for e in mine if kind_of_step("", {"control": e["name"], "action": "click", "role": e.get("role")})
                in (kind, "")] or mine
    if len(mine) > 1 and not consequence_gate._parts_of_one(mine):
        names = sorted({str(e["name"]).strip() for e in mine})
        return None, [f"control_ambiguous_in_the_target_record:{','.join(names)[:30]}"]
    if not mine:
        return None, ["control_not_in_the_target_record:" + (res["name"] or "+".join(res["clues"]))[:30]]
    e = mine[0]
    if not e.get("enabled", True):
        return None, ["control_disabled:" + str(e["name"])[:20]]
    return {"action": "click", "control": str(e["name"]).strip(), "role": e["role"], "bounds": e["bounds"]}, None


def _element_of(step: dict, raw: list[dict]) -> Optional[dict]:
    b = step.get("bounds")
    for e in raw:
        if str(e.get("name") or "").strip() == str(step.get("control") or "").strip() and e.get("bounds") == b:
            return e
    return {"name": step.get("control") or "", "role": step.get("role") or "button", "bounds": b} if b else None


def check(task: str, u: dict, step: dict, grant, kind: str) -> dict[str, Any]:
    """{'ok', 'reasons', 'stop', 'target', 'record_box', 'identity'} for a chosen step."""
    from app.safety import consequence_gate
    from app.visual_action import decide as d

    reasons: list[str] = []
    none = {"ok": False, "stop": True, "target": "", "record_box": None, "identity": None}
    if kind == consequence_gate.PAY:
        return {**none, "reasons": ["payment_is_never_done_here"]}
    from app.visual_action import effects

    if not effects.granted(kind, grant):
        reasons.append(f"needs_owner_authorization:{effects.grant_word(kind)}")
    raw = _raw(u)
    c = _element_of(step, raw)
    clicking = step.get("action") in ("click", "double_click")
    if clicking and c is None:
        reasons.append("control_has_no_box")
    res = resolve(task, u, grant, control=str(step.get("control") or ""))
    rec, ident = res["record"], None
    if res["state"] == "none" and clicking and _names_its_object(str(step.get("control") or ""), res["name"]) \
            and not any(records.owns(r, c, res["recs"]) for r in res["recs"] if r.owner in ("row", "container", "line")
                        and r.controls()):
        pass                                     # 「刪除過期品項」: the control names what it acts on
    elif res["state"] == "unnamed":
        if clicking and c is not None and any(records.owns(r, c, res["recs"]) for r in res["recs"]
                                              if r.owner in ("row", "container", "line") and r.controls()):
            # Nothing names the record, and the control belongs to one record of a list.
            reasons.append("target_not_named")
    else:
        reasons += res["reasons"]
        if rec is not None and clicking and c is not None:
            if not records.owns(rec, c, res["recs"]):
                reasons.append("control_not_in_the_target_record:" + (res["name"] or "+".join(res["clues"]))[:30])
            else:
                twins = [e for e in _owned(res, raw) if str(e["name"]).strip() == str(c.get("name") or "").strip()]
                if len(twins) > 1 and not consequence_gate._parts_of_one(twins):
                    reasons.append(f"control_ambiguous_in_the_target_record:{c.get('name')}")
            ident = records.identity(rec, res["name"], res["qualifiers"], tuple(res["clues"]))
            # Read afterwards from the record itself when the control is part of it; a page's
            # one record (its control is the page's own) is read from the page.
            own = rec.owner in ("row", "container") or any(
                str(x.get("name") or "").strip() == str(c.get("name") or "").strip() and x.get("bounds") == c.get("bounds")
                for x in rec.controls())
            ident["by"] = "record" if own else "page"
    recipient, site = grant.recipient_for(kind), grant.site_for(kind)
    if kind == consequence_gate.SEND and not recipient:
        reasons.append("recipient_not_given")
    if recipient and kind == consequence_gate.SEND:
        # Only a field that says who the message goes to confirms the recipient (M10-G): F22's
        # row showed the granted name as its CUSTOMER and sent to the 收件人 beside it. A
        # screen that names no recipient at all does not confirm one either.
        if records.recipient_confirmed(recipient, rec, res.get("recs") or [], u.get("fields") or []) is not True:
            reasons.append(f"recipient_not_confirmed:{recipient}")
    elif recipient and not (any(records.norm(recipient) in records.norm(f["value"]) for f in u.get("fields") or [])
                            or (rec is not None and rec.has(recipient))):
        reasons.append(f"recipient_not_confirmed:{recipient}")
    if site and not d._site_ok(u, site):
        reasons.append(f"site_not_confirmed:{site}")
    stop = any(r.startswith(_STOPS) for r in reasons)
    return {"ok": not reasons, "reasons": reasons, "stop": stop,
            "target": res["name"] or "+".join(res["clues"]), "record_box": rec.box if rec is not None else None,
            "identity": ident}


def cleared(step: dict) -> bool:
    """May this step be sent? A step whose control names a consequential act must carry the
    gate's clearance (run refuses it otherwise - no path around the gate)."""
    from app.visual_action import effects

    if step.get("action") != "click":
        return True                          # typing, the save shortcut and opening an item are judged by
                                             # decide_type / the preflight
    k = step.get("kind") or kind_of_step("", step) or effects.of_press(str(step.get("control") or ""),
                                                                      str(step.get("role") or "button"))
    if not effects.needs_gate(k):
        return True
    g = step.get("gate") or {}
    return bool(g.get("cleared")) and g.get("kind") == k


def screen_evidence(task: str, u: dict, grant, plan_step) -> dict[str, Any]:
    """What the visible screen shows for one plan step, before anything is sent (M10-H):

      record   the record its words bind: {'state', 'named_by', 'reasons'} - 'unbound' when the
               step's own record phrase identifies nothing here
      control  for a step with a control label: how many controls of exactly that label (or the
               same act said with 成 / 為 or a complement) there are - in the bound record when
               one is bound, else on the whole screen - and where the label came from (named /
               known / inferred, plan.control_source)."""
    from app.visual_action import plan as plan_mod

    res = resolve(task, u, grant, control=str(plan_step.control or ""))
    rec = res.get("record")
    out: dict[str, Any] = {"record": {"state": res["state"], "named_by": res.get("named_by", ""),
                                      "reasons": list(res["reasons"]), "name": res.get("name") or "",
                                      # M10-I: the bound record's own fields, so an identifier the
                                      # instruction says can be checked against THIS record
                                      "fields": list(rec.fields) if rec is not None and res["state"] == "one" else [],
                                      "qualifiers": [str(q) for q in res.get("qualifiers") or ()],
                                      "clues": [str(c) for c in res.get("clues") or ()]}}
    ctl = str(plan_step.control or "").strip()
    if ctl:
        raw = _raw(u)
        pool = _owned(res, raw) if res["state"] == "one" else [
            e for e in raw if e.get("role") in records.PRESSABLE and str(e.get("name") or "").strip()
            and e.get("visible", True)]
        exact = [e for e in pool if str(e["name"]).strip() == ctl]
        alike = exact or [e for e in pool if _act_form(e["name"]) and _act_form(e["name"]) == _act_form(ctl)]
        out["control"] = {"label": ctl, "source": plan_mod.control_source(plan_step, task_instruction(u, task)),
                          "matches": len(alike), "exact": len(exact), "in_record": res["state"] == "one"}
    return out


def task_instruction(u: dict, task: str) -> str:
    plan = u.get("plan")
    return getattr(plan, "instruction", "") or task
