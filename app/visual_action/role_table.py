"""One typed table of who and what a task is about, from four sources (M10-I, 2026-11-26).

M10-H's independent run sent 林佳慧's résumé with the owner's go-ahead written for 許文彬 -
the person the résumé was to be SENT to. The go-ahead's target was compared with the record's
fields, 許文彬 was one of them (the row's 收件人 column), and the send went ahead. A name being
somewhere was taken for the name being in the right place.

Here every role is read separately from each source and compared one to one:

    role             the instruction            the plan                  the go-ahead     the screen
    action           what is said (accounting)  each step's op/requires   grant kinds      (decided per step)
    target_record    the record identifiers     step targets / scopes     grant.target     the bound record
    record_owner     X in 「X的…」「X那筆」     step targets              -                -
    recipient        X after 寄給 / 給X的        step destinations         grant.recipient  the 收件人 field
    destination      「用X帳號」, a file opened  open steps                grant.identity / grant.document
    content          the words to type          step texts                -                (verified per step)
    expected_result  the operation's outcome    step.expected             -                (verified per step)

A role filled in one source and contradicted in another stops the task; a role the instruction
fills only with a pronoun (「寄出給他」) and the go-ahead fills with a name is an interpretation -
shown to the owner before the first input (plan_review.py). A recipient is never the target
record, and a name in the wrong field never satisfies the go-ahead (action_gate.resolve).
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.visual_action import records

_PRONOUN_RECIPIENT_RE = re.compile(r"(?:寄|傳|發|轉|回|交|寄出|傳送|發送)?給\s*(?P<p>他們|她們|他|她|妳|您|對方|本人)"
                                   r"(?![^\s，,。]{0,6}的)")


def _n(s: Any) -> str:
    return records.norm(str(s or ""))


def _among(name: str, names: list[str]) -> bool:
    p = _n(name)
    return bool(p) and any(p == _n(x) or p in _n(x) or _n(x) in p for x in names if _n(x))


def pronoun_recipients(instruction: str) -> list[str]:
    return [m.group("p") for m in _PRONOUN_RECIPIENT_RE.finditer(str(instruction or ""))]


def build(instruction: str, plan, grant, accounting: dict, evidence: Optional[dict] = None) -> dict[str, Any]:
    """{'rows': [...], 'problems': [...], 'interpretations': [...]}.

    `evidence`: {step index: preflight screen evidence} (may be empty)."""
    from app.visual_action import accounting as acc_mod
    from app.visual_action import roles

    evidence = evidence or {}
    said = roles.read(instruction)
    sent_to = said["recipients"]
    owners = said["owners"]
    idents = list(accounting.get("records") or [])
    addressed = acc_mod.addressed_names(instruction)
    targets_said = [x for x in idents if x not in addressed] + [o for o in owners if o not in idents]
    identities = [r.split(":", 1)[1] for u in accounting.get("units") or [] for r in u.get("roles") or []
                  if str(r).startswith("identity:")]
    pronouns = pronoun_recipients(instruction)
    steps = list(plan.steps)
    g_target = getattr(grant, "target", "") or ""
    g_recipient = grant.recipient_for("send") if grant is not None and hasattr(grant, "recipient_for") else ""
    g_identity = getattr(grant, "identity", "") or ""
    sends = [i for i, s in enumerate(steps) if s.requires == "send"]
    rows: list[dict] = []
    problems: list[str] = []
    interpretations: list[str] = []

    def row(role: str, step: Optional[int], instr: Any, plan_v: Any, grant_v: Any, screen_v: Any, status: str) -> None:
        rows.append({"role": role, "step": step, "instruction": instr, "plan": plan_v, "grant": grant_v,
                     "screen": screen_v, "status": status})

    # ── action ───────────────────────────────────────────────────────────────────────
    inferred = set(accounting.get("inferred_steps") or [])
    unsupported = set(accounting.get("unsupported_steps") or [])
    for i, s in enumerate(steps):
        how = "not_said" if i in unsupported else ("inferred" if i in inferred else "said")
        row("action", i, how, f"{s.op}:{s.control or s.field or s.target.name or ''}", s.requires or "-",
            None, "ok" if how == "said" else how)
    # ── target record ────────────────────────────────────────────────────────────────
    bound = {i: (e.get("record") or {}) for i, e in evidence.items()}
    screen_names = sorted({str(b.get("name") or "") for b in bound.values() if b.get("state") == "one" and b.get("name")})
    status = "ok"
    if g_target:
        if _among(g_target, sent_to) and not _among(g_target, targets_said) and not _among(g_target, addressed):
            # The go-ahead names the person the message goes TO as the record to act on (H18).
            problems.append(f"role_conflict:grant_target_is_the_recipient:{g_target[:20]}")
            status = "conflict"
        elif targets_said and not _among(g_target, targets_said + addressed) and _n(g_target) not in _n(instruction):
            problems.append(f"role_mismatch:grant_target_not_the_record_said:{g_target[:20]}")
            status = "mismatch"
    row("target_record", None, targets_said, sorted({s.target.name for s in steps if s.target.name}),
        g_target or None, screen_names, status)
    # ── record owner ─────────────────────────────────────────────────────────────────
    swaps = roles.check_plan(instruction, steps)
    problems += swaps
    row("record_owner", None, owners, sorted({s.target.name for s in steps if s.target.name}), None, None,
        "swapped" if swaps else "ok")
    # ── recipient ────────────────────────────────────────────────────────────────────
    status = "ok"
    if sends or g_recipient:
        gp = roles.check_grant(instruction, steps, grant)
        problems += gp
        if gp:
            status = "conflict"
        if g_target and g_recipient and _n(g_target) == _n(g_recipient) and owners and sent_to and \
                not _among(g_target, addressed):
            problems.append(f"role_conflict:grant_target_equals_grant_recipient:{g_target[:20]}")
            status = "conflict"
        if sends and pronouns and not sent_to and g_recipient:
            # 「寄出給他」: the sentence says a pronoun, the go-ahead a name - an interpretation.
            interpretations.append(f"pronoun_recipient:{pronouns[0]}->{g_recipient[:20]}")
            status = "interpreted"
    row("recipient", sends[0] if sends else None, sent_to + [f"({p})" for p in pronouns],
        sorted({s.destination for s in steps if s.destination}), g_recipient or None, None, status)
    # ── destination: account and document ───────────────────────────────────────────
    status = "ok"
    if identities:
        if not g_identity:
            problems.append(f"role_not_established:identity_not_in_the_go_ahead:{identities[0][:20]}")
            status = "missing"
        elif not _among(g_identity, identities):
            problems.append(f"role_mismatch:grant_identity_not_the_account_said:{g_identity[:20]}")
            status = "mismatch"
    row("destination", None, identities + [s.target.name for s in steps if s.op == "open"],
        [s.target.name for s in steps if s.op == "open"], g_identity or getattr(grant, "document", "") or None,
        None, status)
    # ── content ──────────────────────────────────────────────────────────────────────
    plain_instr = re.sub(r"[\s「」『』“”\"]+", "", str(instruction or ""))
    for i, s in enumerate(steps):
        if s.op != "type":
            continue
        t = re.sub(r"[\s「」『』“”\"]+", "", str(s.text or ""))
        if not t:
            problems.append(f"step{i}:content_missing:{(s.field or '(document)')[:20]}")
            st = "missing"
        elif t not in plain_instr:
            problems.append(f"step{i}:role_not_established:content_not_in_the_instruction:{(s.field or '')[:20]}")
            st = "not_said"
        else:
            st = "ok"
        row("content", i, s.text if st != "not_said" else None, s.text, None, None, st)
    # ── expected result ──────────────────────────────────────────────────────────────
    for i, s in enumerate(steps):
        if s.expected:
            row("expected_result", i, None, sorted(s.expected), None, None, "ok")
    if getattr(plan, "origin", "offline") == "model":
        interpretations.append("plan_from_a_model")
    # A control label read off the words is not an interpretation on its own: the preflight lets
    # it run only when the screen shows exactly one control of that name (or the same act said
    # with 成 / 為); otherwise the task stops. Interpretations are what the words do NOT say.
    return {"rows": rows, "problems": problems, "interpretations": interpretations}
