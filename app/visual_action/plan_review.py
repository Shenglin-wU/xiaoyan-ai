"""The plan the owner sees before the first input, and what an approval of it covers (M10-I).

A reusable checkpoint. Every task that reaches the preflight gets a REVIEW VIEW of its whole
plan - which records, which actions in which order, who receives what, what is typed or sent,
which steps cannot be taken back, and what is uncertain or not understood. When an essential
part of the task rests on interpretation rather than the owner's explicit words and reliable
screen evidence, the task stops before the first input and shows the view:

  - a control label read off the words with no press word before it (「然後確認改期」), even when
    the screen shows exactly one such control;
  - a role the instruction fills only with a pronoun that the go-ahead fills with a name
    (「寄出給他」 and a granted recipient);
  - any plan proposed by a model.

A preparation moved before the step it prepares (dependencies.py) is SHOWN, not asked: the
sentence gave no order. Unresolved clauses are listed in the view but no approval covers them -
they are asked about (or left undone only under an explicit partial go-ahead).

An approval is the hash of the exact view, given back by the owner (`Grant.plan_approval`). It
covers that plan only, within the go-ahead it was reviewed under (the hash includes the grant's
scope; an approval never widens a grant). A generic yes - an empty value, 「好」, 「yes」,
「ok」, true - approves nothing. Change the plan, its target, its recipient, its destination,
what is typed, the order, or the record the screen binds, and the hash changes: the earlier
approval no longer applies. Every consequential step is still decided on its own screen right
before it runs.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Optional

from app.visual_action import dependencies as deps_mod

HASH_LEN = 16
_HASH_RE = re.compile(r"^[0-9a-f]{%d}$" % HASH_LEN)
# What a model's or a person's generic yes looks like: never an approval of a plan.
GENERIC_YES = frozenset({"", "yes", "y", "ok", "okay", "true", "1", "approved", "approve", "好", "好的", "可以", "是",
                         "對", "沒問題", "確定", "同意", "go"})
_STEP_WORDS = {"open": "打開", "type": "輸入", "press": "按", "act": "執行", "save": "存檔", "generic": "執行"}


def _record_of(step, ev: Optional[dict]) -> str:
    r = (ev or {}).get("record") or {}
    if r.get("state") == "one" and r.get("name"):
        return str(r["name"])
    return step.target.name or step.scope or ""


def identifying_fields(ev: Optional[dict]) -> list[str]:
    from app.visual_action import records
    from app.visual_action import status

    r = (ev or {}).get("record") or {}
    if r.get("state") != "one":
        return []
    # The fields that NAMED it (its name, qualifiers and clues) - as many times as it shows them.
    # Statuses and values typed during the task may change; these may not.
    keys = {records.norm(x) for x in [r.get("name")] + list(r.get("qualifiers") or []) + list(r.get("clues") or [])
            if records.norm(x)}
    named = sorted(records.norm(f) for f in r.get("fields") or []
                   if records.norm(f) in keys or any(records.field_equals(f, k) for k in keys))
    return named or sorted(records.norm(f) for f in r.get("fields") or [] if records.norm(f) and not status.says(f))


def same_record(want_fields: list[str], ev: Optional[dict]) -> bool:
    """Is the record bound now the one reviewed? Every identifying field reviewed is still there,
    as many times as it was (new fields - a value just typed, a status - may have appeared)."""
    from app.visual_action import records

    r = (ev or {}).get("record") or {}
    if r.get("state") != "one":
        return False
    from collections import Counter

    now = Counter(records.norm(f) for f in r.get("fields") or [])
    return all(now[f] >= n for f, n in Counter(want_fields).items())


def view(plan, grant, accounting: dict, table: dict, deps: dict, evidence: Optional[dict] = None) -> dict[str, Any]:
    evidence = evidence or {}
    actions = []
    for i, s in enumerate(plan.steps):
        ev = evidence.get(i) or {}
        what = s.control or s.text or s.target.name or s.field or ""
        actions.append({"i": i, "op": s.op, "words": _STEP_WORDS.get(s.op, s.op), "what": what, "field": s.field,
                        "text": s.text if s.op == "type" else "", "record": _record_of(s, ev),
                        "bound_on_screen": ((ev.get("record") or {}).get("state") == "one"),
                        # what identifies the bound record (its fields, statuses aside): the record
                        # the step finds right before it runs must still show all of them
                        "record_fields": identifying_fields(ev),
                        "requires": s.requires, "irreversible": deps_mod.irreversible(s), "clause": s.clause})
    recipients = sorted({x for r in table.get("rows") or [] if r["role"] == "recipient"
                         for x in ([r["grant"]] if r["grant"] else []) + list(r["plan"] or [])})
    v = {
        "instruction": plan.instruction,
        "origin": getattr(plan, "origin", "offline"),
        "records": sorted({a["record"] for a in actions if a["record"]}),
        "actions": actions,
        "recipients": recipients,
        "content": [{"field": a["field"] or "(document)", "text": a["text"]} for a in actions if a["op"] == "type"],
        "irreversible": [a["i"] for a in actions if a["irreversible"]],
        "order_changed": bool(deps.get("reordered")),
        "uncertain": list(table.get("interpretations") or []),
        "unresolved": list(accounting.get("unresolved") or []),
        "prohibited": sorted(getattr(plan, "prohibitions", ()) or ()),
        "grant": _grant_scope(grant),
    }
    v["needed"] = bool(v["uncertain"])
    v["hash"] = plan_hash(v)
    return v


def _grant_scope(grant) -> dict:
    if grant is None:
        return {}
    return {"kinds": sorted(getattr(grant, "kinds", ()) or ()), "target": getattr(grant, "target", ""),
            "recipient": getattr(grant, "recipient", ""), "destination": getattr(grant, "destination", ""),
            "identity": getattr(grant, "identity", ""), "site": getattr(grant, "site", ""),
            "document": getattr(grant, "document", ""), "partial": bool(getattr(grant, "partial", False))}


def plan_hash(v: dict) -> str:
    body = {k: v[k] for k in ("instruction", "origin", "records", "actions", "recipients", "content", "irreversible",
                              "order_changed", "uncertain", "unresolved", "prohibited", "grant")}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:HASH_LEN]


def approval(v: dict, grant) -> str:
    """'approved' / 'not_needed' / 'none' (nothing given) / 'generic' (a yes that names no
    plan) / 'other_plan' (an approval of a different plan - or of this one before it changed)."""
    if not v.get("needed"):
        return "not_needed"
    given = getattr(grant, "plan_approval", "") if grant is not None else ""
    if given is True or str(given).strip().lower() in GENERIC_YES:
        return "none" if not str(given).strip() and given is not True else "generic"
    g = str(given).strip().lower()
    if not _HASH_RE.match(g):
        return "generic"
    return "approved" if g == v["hash"] else "other_plan"


def _said(code: str) -> str:
    """An interpretation as the owner reads it."""
    m = re.match(r"^pronoun_recipient:(.+?)->(.+)$", str(code))
    if m:
        return f"你說的「{m.group(1)}」，我理解為收件人「{m.group(2)}」"
    if code == "plan_from_a_model":
        return "這份計畫是 AI 讀你的話整理出來的"
    m = re.match(r"^step(\d+):inferred_control:(.+)$", str(code))
    if m:
        return f"第 {int(m.group(1)) + 1} 步要按的「{m.group(2)}」是從你的話推出來的"
    return str(code)


def lines(v: dict) -> list[str]:
    """The view as the owner reads it (繁體中文)."""
    out = []
    for a in v["actions"]:
        head = f"{a['words']}「{a['what']}」" if a["what"] else a["words"]
        if a["op"] == "type" and a["field"]:
            head = f"在「{a['field']}」輸入「{a['text']}」"
        if a["record"]:
            head += f"（{a['record']}）"
        if a["irreversible"]:
            head += "【送出後無法收回】"
        out.append(f"{a['i'] + 1}. {head}")
    if v["recipients"]:
        out.append("收件人：" + "、".join(v["recipients"]))
    if v["order_changed"]:
        out.append("順序：先完成要填的內容，最後才送出")
    for u in v["uncertain"]:
        out.append("需要你確認：" + _said(u))
    for c in v["unresolved"]:
        out.append(f"沒有看懂、不會做：「{c}」")
    return out
