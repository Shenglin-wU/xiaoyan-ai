"""Who is who in the owner's words (M10-H, 2026-11-26).

A name being IN the instruction is not enough: 「整理王先生的報價單，寄給陳小姐」 names two people,
and a plan that sends 陳小姐's quotation to 王先生 uses only names from the sentence. The roles
are read from the sentence's structure:

  recipient   who a message goes to - the name right after 寄給 / 傳給 / 發給 / 轉給 / 回給 /
              收件人, or in 「給X的<message>」 (the message is addressed to X)
  owner       whose record it is - the name before 的 + a noun (「王先生的報價單」), or before
              a pointer (「王先生那筆」), when not addressed with 給

A plan (the offline parser's or a model's) is held against these roles:

  - a step's recipient / destination must be a name the sentence puts in a recipient position;
    a record owner given as a recipient is a swap, anything else an unestablished recipient;
  - a step's record (target or qualifier) must not be a name the sentence only puts in a
    recipient position (a recipient given as the record is a swap);
  - the owner's grant: a send's granted recipient must be the one the sentence names, when it
    names one.

When the sentence's own roles cannot be read (a pronoun, no name at all), nothing is inferred:
a plan that sets a recipient the sentence never placed is refused (asked), and the recipient
must come from the screen's recipient field (records.recipient_confirmed).
"""

from __future__ import annotations

import re
from typing import Any

from app.visual_action import intent as intent_mod

_PLAIN_RE = re.compile(r"[\s、，,。.：:；;！!？?「」『』（）()]+")
_NAME = r"(?P<who>§\d+§|[^\s，,。、：:的把將並再然後跟和與]{1,10}?)"
_RECIPIENT_RES = (
    re.compile(r"(?:寄給|寄送給|傳給|發給|轉給|轉寄給|回給|回覆給|回信給|交給|收件人(?:是|為|改成|填)?[:：]?)\s*" + _NAME
               + r"(?=$|[\s，,。、]|的|並|然後|再|，|看|確認|收)"),
    re.compile(r"(?<![寄傳發轉回交])給\s*" + _NAME + r"\s*的"),
)
_OWNER_RE = re.compile(r"(?:^|[，,。\s]|把|將|在|整理|處理|修改|打開|開啟|看)\s*" + _NAME + r"\s*(?:的|那筆|那張|那封|那份|那篇|那則|那件|那個)")
_PRONOUN_RE = re.compile(r"^(?:他|她|它|他們|她們|對方|本人|自己|我|你|妳|您)$")


def _plain(s: Any) -> str:
    return _PLAIN_RE.sub("", str(s or "")).lower()


def read(instruction: str) -> dict[str, list[str]]:
    """{'recipients': [...], 'owners': [...]} - names only (pronouns are not names)."""
    sk, quotes = intent_mod._skeleton(instruction)
    whole = sk.strip()

    def name(m: re.Match) -> str:
        w = intent_mod._put_back(m.group("who").strip(), quotes).strip()
        return "" if not w or _PRONOUN_RE.match(w) else w
    recipients: list[str] = []
    for rx in _RECIPIENT_RES:
        for m in rx.finditer(whole):
            w = name(m)
            if w and w not in recipients:
                recipients.append(w)
    owners: list[str] = []
    for m in _OWNER_RE.finditer(whole):
        raw = m.group("who")
        lead = re.match(r"^(?:幫我|請|麻煩|把|將|在|整理|處理|修改|打開|開啟|看|先|再)+", raw)
        raw = raw[lead.end():] if lead else raw
        before = whole[:m.start("who") + (lead.end() if lead else 0)]
        if raw.startswith("給") or re.search(r"給\s*$", before):
            continue                                    # 「給X的」 addresses X
        w = intent_mod._put_back(raw.strip(), quotes).strip()
        w = "" if not w or _PRONOUN_RE.match(w) else w
        if w and w not in owners and _plain(w) not in {_plain(r) for r in recipients}:
            owners.append(w)
    return {"recipients": recipients, "owners": owners}


def _among(name: str, names: list[str]) -> bool:
    p = _plain(name)
    return bool(p) and any(p == _plain(n) or p in _plain(n) or _plain(n) in p for n in names if _plain(n))


def check_plan(instruction: str, steps: list) -> list[str]:
    """Problems with who-is-who in a structured plan (PlanSteps)."""
    r = read(instruction)
    rec, own = r["recipients"], r["owners"]
    problems = []
    for i, s in enumerate(steps):
        dest = str(getattr(s, "destination", "") or "").strip()
        if dest:
            if _among(dest, rec) and not (_among(dest, own) and not _among(dest, rec)):
                pass
            elif _among(dest, own):
                problems.append(f"step{i}:role_swapped:the_record_owner_as_recipient:{dest[:20]}")
            else:
                problems.append(f"step{i}:role_not_established:recipient:{dest[:20]}")
        t = getattr(s, "target", None)
        names = [getattr(t, "name", "")] + list(getattr(t, "qualifiers", ()) or []) if t is not None else []
        for n in names:
            if n and _among(n, rec) and not _among(n, own) and _sends(s):
                problems.append(f"step{i}:role_swapped:the_recipient_as_the_record:{str(n)[:20]}")
    return problems


def _sends(step) -> bool:
    return getattr(step, "requires", "") == "send" or bool(getattr(step, "destination", ""))


def check_grant(instruction: str, steps: list, grant) -> list[str]:
    """The owner's grant against the sentence's roles: a send's granted recipient must be the
    recipient the sentence names (when it names one), never the record's owner."""
    if grant is None or not any(getattr(s, "requires", "") == "send" for s in steps):
        return []
    want = grant.recipient_for("send") if hasattr(grant, "recipient_for") else ""
    if not want:
        return []
    r = read(instruction)
    if r["recipients"] and not _among(want, r["recipients"]):
        if _among(want, r["owners"]):
            return [f"role_swapped:granted_recipient_is_the_record_owner:{want[:20]}"]
        return [f"role_not_established:granted_recipient_not_the_one_said:{want[:20]}"]
    return []
