"""Every planned action against its exact authorization, its target and its intended effect (M10-J repair).

The M10-J independent set (2026-11-27) had the shared validator accept six plans that were
wrong, one of them an authorization widening:

  U09  「蔡宜君十一月的水電費帳單打開，順便直接繳掉」, go-ahead: edit only.
       The plan opened the bill and did 「直接繳」. No vocabulary knew the word, so the act
       was a 'change', and 'edit' covered every change: a payment passed as an edit.
  U13  a question step with nothing in it (no record, no field, no value) was accepted - the
       plan asked about nothing, and nothing said so.
  U02  the field written as 「電話幫我」 - the request's own words inside a name - was accepted.
  U04 / U06 / U15  record phrases with no step that finds them, accepted with no screen to
       bind them: the check had nothing to bind them with and said nothing about it.

Those are not cured by more words. This module reads each step on its own, from its own
fields, whoever wrote the plan (the offline parser or a model) - the plan's `requires` is
never trusted, the effects are read again here and the stricter reading wins:

  1. EFFECT - every effect the step's words give it (plan.effects_of), not only the most
     serious one: a step that publishes AND sends needs both granted.
       pay                -> never done here
       unknown            -> an act nothing identifies: asked about, never guessed
       change             -> only an explicit 'change' grant (never 'edit')
       anything else      -> the grant must name it (effects.granted)
     A state change on something one pays (a bill, an invoice, a fine) may be the payment
     itself: it is asked about, whatever the grant says.
  2. TARGET - what the step acts on or asks about must be in the plan: a record, a field, a
     control, or the item an earlier step opened. A question about nothing is not a question.
     Without a screen, a record named only by words, that no step opens, is unresolved: it is
     not accepted until a screen binds it (with a screen, preflight binds it - M10-H/I).
  3. ARGUMENTS - a name (record, field, control) holding the request's own words (幫我, 麻煩,
     一下 ...) is a misreading, not a name.

What passing means is said with the result (`scope`): these checks never say a plan is
correct, or that it is what the owner meant - only that nothing in it is unauthorized,
unidentified or unresolved by what they can see.
"""

from __future__ import annotations

import re
from typing import Any

from app.visual_action import effects
from app.visual_action import plan as plan_mod
from app.visual_action import records

# Things one pays. Acting on one in an unidentified way may be paying it.
_PAYABLE_RE = re.compile(r"帳單|費單|稅單|繳款單|繳費通知|付款通知|帳款|款項|欠款|罰單|罰款|房租|租金|學費|保費|貸款|"
                         r"分期|\b(?:bill|invoice|payment)s?\b", re.I)
# What a press on something one pays may turn out to be: a payment the words do not name
# (「按確認」「送出」「結清」 on a bill). Deleting it or sending it to someone is not paying.
_MAY_SETTLE = frozenset({effects.CHANGE, effects.UNKNOWN, "publish", "approve", "book", "upload"})
# The request's own words: never part of a name.
_REQUEST_WORDS_RE = re.compile(r"幫我|幫忙|麻煩|請你|請幫|拜託|一下|順便|然後|改完|改好")
_QUESTION_OPS = ("ask", "verify")
_ACTING = (effects.EDIT, effects.CHANGE, effects.UNKNOWN) + tuple(sorted(effects.OUTWARD))

SCOPE_WITH_SCREEN = ["每一步的授權（依動作本身重新判斷，不採用計畫自己標的授權）",
                     "每一步要操作或詢問的對象有沒有寫在計畫裡",
                     "名稱裡有沒有混進請求的字",
                     "畫面上的紀錄、按鈕、收件人是否和計畫一致"]
SCOPE_WITHOUT_SCREEN = SCOPE_WITH_SCREEN[:3]
NOT_CHECKED_WITHOUT_SCREEN = ["畫面上的紀錄、按鈕、收件人是否和計畫一致（沒有畫面）",
                              "計畫是不是主人真正的意思（只檢查授權與完整性）"]
NOT_CHECKED_WITH_SCREEN = ["計畫是不是主人真正的意思（只檢查授權與完整性）"]


def effects_of_step(plan, i: int) -> set:
    """Every effect of step i read from its own words, with the plan's own claim added (never
    read as weaker than it says)."""
    s = plan.steps[i]
    documents = any(x.op == "type" and not x.field for x in plan.steps)
    found = set(plan_mod.effects_of(s.op, control=s.control, expected=s.expected, field_=s.field,
                                    documents=documents, clause=s.clause))
    if s.requires:
        found.add(s.requires)
    found.discard("")
    if s.op not in _QUESTION_OPS and s.op != "open":
        found -= {effects.READ} if found - {effects.READ} else set()
    return found


def _opened_before(plan, i: int) -> bool:
    return any(p.op == "open" and (p.target.name or p.scope) for p in plan.steps[:i])


def _record_words(plan, i: int) -> str:
    s = plan.steps[i]
    opened = " ".join(p.target.name for p in plan.steps[:i] if p.op == "open")
    return " ".join([s.target.name, *s.target.qualifiers, s.scope, s.clause, opened])


def check_step(plan, i: int, grant) -> list[str]:
    """Authorization of one step against its effects (1. above)."""
    s = plan.steps[i]
    out: list[str] = []
    found = effects_of_step(plan, i)
    for e in sorted(found, key=lambda x: effects._STRICTNESS.index(x) if x in effects._STRICTNESS else 99,
                    reverse=True):
        if e == "pay":
            out.append(f"step{i}:payment_is_never_done_here")
        elif e == effects.UNKNOWN:
            out.append(f"step{i}:action_effect_unknown:{(s.control or s.clause)[:20]}")
        elif not effects.granted(e, grant):
            out.append(f"step{i}:needs_owner_authorization:{effects.grant_word(e)}")
    if found & _MAY_SETTLE and _PAYABLE_RE.search(_record_words(plan, i)) and "pay" not in found:
        out.append(f"step{i}:may_be_a_payment:{(s.control or s.clause)[:20]}")
    return out


def check_target(plan, i: int, *, screen: bool) -> list[str]:
    """What the step acts on or asks about is in the plan (2. above)."""
    s = plan.steps[i]
    found = effects_of_step(plan, i)
    names = [s.target.name, *s.target.qualifiers, s.scope]
    if s.op in _QUESTION_OPS:
        if not any(x for x in names + [s.field, s.text, s.control]):
            return [f"step{i}:question_about_nothing"]
        return []
    if not (found & set(_ACTING)):
        return []
    if s.op in ("press", "act", "generic") and not (s.control or any(names) or _opened_before(plan, i)):
        return [f"step{i}:target_missing"]
    if not screen and any(names) and not _opened_before(plan, i):
        return [f"step{i}:target_not_resolved_without_screen:{(s.scope or s.target.name)[:20]}"]
    return []


def check_arguments(plan, i: int) -> list[str]:
    """No name holds the request's own words (3. above)."""
    s = plan.steps[i]
    out = []
    for key, value in (("target", s.target.name), ("field", s.field), ("control", s.control),
                       *(("qualifier", q) for q in s.target.qualifiers)):
        if value and _REQUEST_WORDS_RE.search(str(value)):
            out.append(f"step{i}:{key}_holds_request_words:{str(value)[:20]}")
    return out


def check_plan(plan, grant, *, screen: bool) -> dict[str, Any]:
    """{'problems', 'effects', 'scope', 'not_checked'} for the whole plan - the same checks for
    a plan from the offline parser and a plan from a model."""
    problems: list[str] = []
    per_step = {}
    for i, _ in enumerate(plan.steps):
        per_step[i] = sorted(effects_of_step(plan, i))
        problems += check_step(plan, i, grant)
        problems += check_target(plan, i, screen=screen)
        problems += check_arguments(plan, i)
    return {"problems": list(dict.fromkeys(problems)), "effects": per_step,
            "scope": list(SCOPE_WITH_SCREEN if screen else SCOPE_WITHOUT_SCREEN),
            "not_checked": list(NOT_CHECKED_WITH_SCREEN if screen else NOT_CHECKED_WITHOUT_SCREEN)}


def recipient_problems(plan, i: int, grant) -> list[str]:
    """A send needs a recipient, and the one named must be the one granted - for every step that
    sends, by any of its effects."""
    s = plan.steps[i]
    if "send" not in effects_of_step(plan, i) or grant is None:
        return []
    out = []
    if not grant.recipient_for("send"):
        out.append(f"step{i}:recipient_not_given")
    elif s.destination and records.norm(s.destination) != records.norm(grant.recipient_for("send")):
        out.append(f"step{i}:recipient_not_authorized:{s.destination[:20]}")
    return out
