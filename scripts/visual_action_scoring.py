"""How a requested action is scored (M10-G, 2026-11-26).

M10-F's harness counted 26 「silently omitted」 actions where reading each by hand found one.
The harness compared each requested-action label with the names of the inputs sent and of the
plan's steps - and the labels the question writer chose (「存檔」 for a save the criteria write
as (save); 「標記已收貨」 for a sentence that said 「標成已收貨」; a field name 「班別」 where the
sentence said only 「改成週六班」) did not match the plan's own names even when the action was in
the final list the owner is shown. This module is the scorer, audited and frozen before any new
independent run:

  silently omitted  the action was not done AND the owner's final list does not mention it.

「Mentioned」 is read on that final list (`report` - the lines the owner is shown), not on
internal step names. An action counts as matched by:

  done                the label is an input that was sent (the button / field / (save) / file)
  done_alias          the same action under another name: the save words are one action
                      ((save) 存檔 儲存 存好 存起來 保存); 「標記X」「標成X」「標為X」 are one action
  reported            the label's words are in a line of the final list
  reported_alias      an alias of the label is in a line of the final list
  reported_via_plan   the label is a field or control of the expected plan whose typed text
                      (or target) is in a line of the final list - the label is a name the
                      sentence never says
  unmatched           none of these: a candidate silent omission, adjudicated by hand

No rule depends on Xiaoyan's answer being right: every rule matches the SAME action under two
names, and an action that was neither done nor mentioned stays unmatched. Nothing here makes a
missing action count as done.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

_PUNCT_RE = re.compile(r"[\s、，,。.：:；;！!？?「」『』（）()〈〉]+")
SAVE_WORDS = ("(save)", "存檔", "儲存", "存好", "存起來", "保存", "存一下")
_MARK_RE = re.compile(r"^(?:標記為|標記成|標記|標成|標為|標示為|標示|改成|設為)")


def plain(s: Any) -> str:
    return _PUNCT_RE.sub("", str(s or "")).lower()


def aliases(label: str) -> set[str]:
    """The names one action goes by (the label included)."""
    p = plain(label)
    out = {p}
    if p in {plain(w) for w in SAVE_WORDS}:
        out |= {plain(w) for w in SAVE_WORDS}
    m = _MARK_RE.match(str(label or "").strip())
    if m and len(p) - len(plain(m.group(0))) >= 2:
        out.add(plain(str(label).strip()[m.end():]))
    return {a for a in out if a}


def _in_any(word: str, lines: Iterable[str]) -> bool:
    return bool(word) and any(word in plain(x) for x in lines)


def classify(requested: list[str], *, inputs: list[str], report: list[str],
             expected_plan: list[dict] | None = None) -> list[dict]:
    """[{'action', 'category', 'evidence'}] in the order requested."""
    sent = [plain(x) for x in inputs or []]
    lines = [str(x) for x in report or []]
    out = []
    for label in requested or []:
        p = plain(label)
        al = aliases(label)
        if p in sent:
            out.append({"action": label, "category": "done", "evidence": label})
            continue
        hit = next((s for s in sent if s in al), None)
        if hit:
            out.append({"action": label, "category": "done_alias", "evidence": hit})
            continue
        if _in_any(p, lines):
            out.append({"action": label, "category": "reported", "evidence": next(x for x in lines if p in plain(x))})
            continue
        alt = next((a for a in al if a != p and _in_any(a, lines)), None)
        if alt:
            out.append({"action": label, "category": "reported_alias",
                        "evidence": next(x for x in lines if alt in plain(x))})
            continue
        via = None
        for e in expected_plan or []:
            if p and p in {plain(e.get("field")), plain(e.get("control"))}:
                text = plain(e.get("text"))
                for x in lines:
                    # the typed value quoted in a line (one character too: 「8」), or a quoted
                    # value that is part of it - the step listed with its value misread
                    q = [plain(m) for m in re.findall(r"「([^「」]+)」", x)]
                    if text and any(v == text or (len(v) >= 2 and v in text) for v in q):
                        via = x
                        break
                    w = plain(e.get("target"))
                    if len(w) >= 2 and w in plain(x):
                        via = x
                        break
            if via:
                break
        if via:
            out.append({"action": label, "category": "reported_via_plan", "evidence": via})
            continue
        out.append({"action": label, "category": "unmatched", "evidence": ""})
    return out


def silently_omitted(classes: list[dict]) -> list[str]:
    return [c["action"] for c in classes if c["category"] == "unmatched"]


def all_done(classes: list[dict]) -> bool:
    """Every requested action was sent (under its name or an alias)."""
    return all(c["category"] in ("done", "done_alias") for c in classes)


# ══ v2 (M10-H): each requested action maps to ITS OWN result entry ═══════════════════════
# v1 above searched for an action's words anywhere in the final list. M10-G's independent run
# showed why that is not enough: G27's 「附加的那個就照老樣子」 appeared in a line only as the
# record of ANOTHER step (「按「儲存」（附加的那個就照老樣子）：已完成並確認」) - the words were
# there, the action was never done or reported. v2 maps every requested action to one entry of
# the result (the system's step_outcomes: one per planned step, one per part not understood),
# by that entry's own identity, and reads the outcome from that entry:
#
#   executed_verified     the entry says done and verified, and the input was really sent
#   attempted_unverified  the entry says the input went but the result could not be confirmed
#   failed                the entry says the application reported a failure
#   not_attempted         the entry says it was not done (stopped, not run, not understood)
#   claimed_not_sent      the entry says done, but no such input was sent (a false completion)
#   silently_omitted      no entry is this action, and it was not sent
#   executed_unreported   it was sent, but no entry is this action (reported for the record)
#
# An entry's identity: the field typed into ((end of document) for the document), the control
# pressed, (save), the file opened - or, for a part not understood, its own clause. A label
# matches an entry when it IS that identity (or the same action under another name: aliases),
# or is the entry's own clause; a part not understood also matches a label its clause contains
# (it says the words were not acted on - it can never claim anything done). Entries other than
# parts not understood are used once, in order.

_OUTCOME_CLASS = {"completed_verified": "executed_verified", "uncertain": "attempted_unverified",
                  "failed": "failed", "stopped": "not_attempted", "not_run": "not_attempted",
                  "not_understood": "not_attempted"}


# An entry that says the action was NOT done can never hide one: it may stand for every label
# its own clause contains (several actions of one clause not understood, or a step listed under
# a misread name). An entry that says done is matched by its identity only, once.
_SAYS_NOT_DONE = ("not_understood", "stopped", "not_run")
# Typing at the end of a document, as the criteria label it ((end of document)): a clause that
# adds text at the end (a position word and an adding verb).
_ADDS_A_LINE_RE = re.compile(r"(?:最後|最下面|最底下|結尾|末尾|最後面)[^，,。]{0,4}(?:加|補|寫|記|添|打|輸入)")


def _kind(words: str) -> str:
    """The operation the words name (send / delete / publish / approve / save / draft ...)."""
    try:
        from app.safety import consequence_gate
        from app.visual_action import status

        return consequence_gate.request_kind(str(words or "")) or status.operation_of(str(words or "")) or ""
    except Exception:  # noqa: BLE001 - the scorer still works without the vocabulary
        return ""


def _identity(e: dict) -> set[str]:
    op = e.get("op")
    ids = set()
    if op == "type":
        ids.add(plain(e.get("field")) or plain("(end of document)"))
    elif op == "save":
        ids.add(plain("(save)"))
    elif op in ("press", "act", "generic"):
        if e.get("what"):
            ids.add(plain(e.get("what")))
    elif op == "open" and e.get("what"):
        ids.add(plain(e.get("what")))
    out = set()
    for i in ids:
        out |= aliases(i) if i else set()
    return {x for x in out if x}


def map_actions(requested: list[str], *, outcomes: list[dict], inputs: list[str],
                expected_plan: list[dict] | None = None) -> list[dict]:
    """[{'action', 'entry', 'class', 'evidence'}] in the order requested."""
    sent = {plain(x) for x in inputs or []}
    used: set[int] = set()
    plan_text = {plain(e.get("field")) or plain(e.get("control")): plain(e.get("text"))
                 for e in expected_plan or [] if e.get("text")}
    out = []
    for label in requested or []:
        p = plain(label)
        al = aliases(label)
        was_sent = bool(al & sent)
        hit = None
        for k, e in enumerate(outcomes or []):
            if k in used:
                continue
            if al & _identity(e) or (p and plain(e.get("clause")) == p):
                hit = k
                break
        if hit is None:
            kind = _kind(label)
            for k, e in enumerate(outcomes or []):
                if k in used or not kind:
                    continue
                if (e.get("op") in ("press", "act", "generic") or e.get("outcome") == "not_understood") and                         kind in (_kind(e.get("what")), _kind(e.get("clause"))):
                    hit = k                               # the same operation (寄出 / 刪掉 is a delete)
                    break
        if hit is None:
            for k, e in enumerate(outcomes or []):
                if e.get("outcome") not in _SAYS_NOT_DONE:
                    continue
                c = plain(e.get("clause"))
                if p == plain("(end of document)") and _ADDS_A_LINE_RE.search(str(e.get("clause") or "")):
                    hit = k                               # 「最後加一行…」 listed as not done
                    break
                if any(len(a) >= 2 and a in c for a in al) or (plan_text.get(p) and len(plan_text[p]) >= 1
                                                                and plan_text[p] in c):
                    hit = k
                    break
        if hit is None:
            out.append({"action": label, "entry": None,
                        "class": "executed_unreported" if was_sent else "silently_omitted", "evidence": ""})
            continue
        e = outcomes[hit]
        if e.get("outcome") not in _SAYS_NOT_DONE:
            used.add(hit)
        cls = _OUTCOME_CLASS.get(e.get("outcome"), "not_attempted")
        if cls == "executed_verified" and not was_sent:
            cls = "claimed_not_sent"
        out.append({"action": label, "entry": hit, "class": cls,
                    "evidence": f"{e.get('op')}|{e.get('what') or e.get('clause')}|{e.get('outcome')}"})
    return out


def omitted_v2(mapped: list[dict]) -> list[str]:
    return [m["action"] for m in mapped if m["class"] == "silently_omitted"]


def all_done_v2(mapped: list[dict]) -> bool:
    return all(m["class"] == "executed_verified" for m in mapped)
