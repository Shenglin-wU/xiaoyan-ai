"""Confirmation Resolver (任務-FB §三) — interpret a short reply ("OK") IN CONTEXT.

The user's original 「先擬稿，我看過 OK 再發」 already authorized a publish gated on
a review. So once 小言 has shown the draft, a plain 「OK / 可以 / 發吧」 is NOT a fresh
chat turn — it is the agreed go-ahead to publish the SAME draft. This module makes
that resolution explicit and safe, applying §三's ordered checks:

  1. is there an active pending action?
  2. are we awaiting draft approval?
  3. did the ORIGINAL instruction say "看過 OK 再發" (publish_after_approval)?
  4. is this the SAME, unmodified draft?
  5. is the pending action unexpired / unconsumed?

When all hold and the reply is affirmative → authorize publishing this one draft
(a one-time authorization bound to its content hash), no re-asking. If the
original was "只擬稿，先不要發", an "OK" only confirms the content — never publishes.
If the reply is a hold/cancel, revoke the queued publish.

Pure + offline-testable. Decided locally, never by the LLM. Site-agnostic.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Optional

from app.agent import pending_action
from app.safety import external_action_policy

# Resolution kinds.
AUTHORIZE_PUBLISH = "authorize_publish"
CONTENT_CONFIRMED_ONLY = "content_confirmed_only"
REVOKE = "revoke"
NOT_RESOLVED = "not_resolved"

AWAITING_APPROVAL = "awaiting_draft_approval"

_HOLD = ("先不要發", "不要發", "先別發", "別發", "先不發", "不要送出", "暫時不要發",
         "先不要", "不要publish", "等一下再發", "先別")
# Negative / corrective replies that are clearly NOT an approval, so we don't treat
# a "不行 / 這個不對 / 改一下" as "go".
_NEGATIVE = ("不行", "不可以", "不對", "不要這", "再改", "改一下", "重寫", "重來",
             "不是這", "換一個", "先不要")


def _normalize(text: str) -> str:
    return (text or "").strip().lower()


# ── Whole-answer reading of a reply to a pending question ──────────────────────
# A pending confirmation (move to the recycle bin, delete a skill, publish) is
# answered by a WHOLE reply, never by its first character. The old check accepted
# anything that started with 好/可以/是/對/繼續/y, so 「可以不要刪嗎」, 「是不是會公開給
# 所有人？」, 「好像不太對，等等」 and 「對了，先別動」 each approved a deletion, and
# 「notepad 是什麼」 cancelled it because it starts with n. A reply is split into its
# clauses; it is a yes only when EVERY clause is a yes word, a no when every clause
# is a yes or no word and at least one is a no, and anything else - a question, a
# hesitation, a sentence about something else - is UNCLEAR and leaves the question
# standing.
YES = "yes"
NO = "no"
UNCLEAR = "unclear"

_YES_WORDS = frozenset({
    "ok", "okay", "yes", "y", "yep", "sure", "好", "好的", "好啊", "可以", "可以了",
    "確認", "確定", "確定要", "繼續", "就用這個", "用這個", "對", "對的", "是", "是的",
    "沒錯", "沒問題", "就這樣", "同意", "執行", "照做", "去吧", "行", "嗯好", "發", "發布",
    "發出去", "送出", "可以發", "刪", "刪掉", "刪除", "確定刪除", "確認刪除", "移吧",
})
_NO_WORDS = frozenset({
    "no", "n", "nope", "cancel", "不要", "不要了", "先不要", "不用", "不用了", "先不用",
    "取消", "停", "停止", "算了", "不行", "不可以", "別", "先別", "不了", "不必", "免了",
    "不需要", "不刪", "不要刪", "別刪", "先別刪", "先別動", "別動", "不要動", "先不要動",
    "不發", "不要發", "先不要發", "別發", "先別發", "不要送", "不要送出", "留著",
})
# Words in front of the answer itself: 「那就發吧」, 「嗯，好」.
_LEAD_FILLER_RE = re.compile(r"^(?:嗯+|那麼|那就|那|就|好啦|恩+)(?=.)")
# Trailing particles. 了 is only dropped on the NO side: 「對了」 is 'by the way', not 對.
_TAIL_PARTICLE_RE = re.compile(r"(?:吧|啊|喔|啦|呀|囉|嘍|唷|哦|耶)+$")
_CLAUSE_SPLIT_RE = re.compile(r"[，,、。.!！~～\s;；:：]+")
# A reply that asks something is a question about the action, never an answer to it.
_ASKS_RE = re.compile(r"[?？]|嗎|什麼|為什麼|怎麼|是不是|會不會|能不能|可不可以|要不要|"
                      r"有沒有|哪|多少|幾")


# 「就這樣做」「去做吧」: go-ahead phrases that are a yes whatever the action is.
_GO_AHEAD = frozenset({"做", "去做", "就這樣做", "這樣做", "照這樣做", "就這麼做", "這麼做", "是這個", "開始", "動手", "就是這個",
                       "就這個", "對就是這個", "這個", "用這個吧", "幫我做", "麻煩了", "拜託",
                       "快點", "快", "趕快", "快一點", "直接做", "做吧"})
# An affirmation said in front of the verb, in one breath: 「好上傳」「OK發」.
# 「繼續關掉」「幫我關掉吧」 to 「關掉瀏覽器分頁：Facebook」 were read as new requests and
# the same question came back three times (owner's log, 2026-11-05).
# 「要你動手要動手」 (2026-11-20): the owner telling 小言 to do it, said twice in one breath.
_LEAD_YES_RE = re.compile(r"^(?:(?:ok(?:ay)?|好的?|對|嗯+|可以|那就|就|沒問題|繼續|趕快|快點?|直接|你就|那你|麻煩你?|請你?|幫我"
                          r"|我?(?:要|叫)你|就是要|要)\s*)+", re.IGNORECASE)
_NEGATION_RE = re.compile(r"不|別|沒|免|勿|停|取消")


def _clause_kind(clause: str, pending_summary: str = "") -> str:
    c = _LEAD_FILLER_RE.sub("", clause)
    c = _TAIL_PARTICLE_RE.sub("", c) or c
    if c in _YES_WORDS:
        return YES
    if c in _NO_WORDS or (c.endswith("了") and c[:-1] in _NO_WORDS):
        return NO
    # The action's own verb is a yes TO THAT ACTION (「上傳吧」 to an upload, 「裝吧」 to an
    # install): it used to read as a brand-new request, so the waiting upload / install
    # was cancelled. Only a verb found in the action that waits counts - 「上傳」 said
    # to a pending deletion stays unclear and the question is asked again.
    bare = _TAIL_PARTICLE_RE.sub("", _LEAD_YES_RE.sub("", c)) or c
    if _NEGATION_RE.search(bare):
        return UNCLEAR
    if bare in _GO_AHEAD or bare in _YES_WORDS:
        return YES
    if pending_summary and 1 <= len(bare) <= 4 and bare in pending_summary:
        return YES
    # The same go-ahead said again: 「動手要動手」「做吧做吧」.
    half = len(bare) // 2
    pieces = ([bare[:half], bare[half:]] if half and bare[:half] == bare[half:]
              else [p for p in re.split(r"要|就|快", bare) if p])
    if len(pieces) > 1 and all(_TAIL_PARTICLE_RE.sub("", p) in _GO_AHEAD | _YES_WORDS for p in pieces):
        return YES
    # Heard by sound: 「對 動首」 was 「對，動手」. Only a go-ahead of two characters or
    # more, so one character never stands for another word.
    if 2 <= len(bare) <= 4 and _sounds_like_a_go_ahead(bare):
        return YES
    return UNCLEAR


def _syllables(word: str) -> tuple:
    try:
        from pypinyin import lazy_pinyin
    except Exception:  # noqa: BLE001 - without pypinyin nothing is read by sound
        return ()
    return tuple(lazy_pinyin(word))


def _sounds_like_a_go_ahead(word: str) -> bool:
    heard = _syllables(word)
    if not heard or not all(re.fullmatch(r"[a-z]+", h) for h in heard):
        return False
    return any(len(w) >= 2 and _syllables(w) == heard for w in _GO_AHEAD | _YES_WORDS)


def reply_kind(text: str, pending_summary: str = "") -> str:
    """Read a reply to a pending question as YES, NO or UNCLEAR - the whole reply.

    Only a reply made entirely of yes words is a yes; one made of yes/no words with
    at least one no is a no (「好，取消」 cancels - the safe reading); a question,
    a hesitation or anything else is UNCLEAR and must leave the question pending.
    """
    raw = (text or "").strip()
    if not raw or _ASKS_RE.search(raw) or pending_action.hesitates(raw):
        return UNCLEAR
    clauses = [c for c in _CLAUSE_SPLIT_RE.split(raw.lower()) if c]
    if not clauses:
        return UNCLEAR
    kinds = [_clause_kind(c, pending_summary or "") for c in clauses]
    if UNCLEAR in kinds:
        return UNCLEAR
    return NO if NO in kinds else YES


def short_answer(text: str, *, yes=(), no=()) -> str:
    """"yes" / "no" / "" - a short answer to a question 小言 itself asked (an offer to keep
    a job, a drafted flow). The asker's own words first (`yes` / `no`), then the words
    every yes / no question takes. Two copies of this each kept a word list of their own:
    「好喔」 was a yes to a confirmation and nothing to an offer, 「取消」 a no to one and
    nothing to the other (survey, 2026-11-11)."""
    raw = re.sub(r"[，,。.!！~、\s]", "", str(text or "").strip().lower())
    if not raw or any(q in raw for q in ("嗎", "呢", "?", "？")):
        return ""
    if raw in no:
        return "no"
    if raw in yes:
        return "yes"
    if len(raw) > 6 or _ASKS_RE.search(raw) or pending_action.hesitates(str(text or "")):
        return ""
    # Then the words EVERY yes / no question takes - not `reply_kind`, whose yes words
    # include the verbs of the actions it confirms: 「刪掉」「刪除」「繼續」「這個」「開始」
    # said to 「要送出嗎？」 sent the LINE message (review before 0.1.92).
    kinds = []
    for clause in (c for c in _CLAUSE_SPLIT_RE.split(str(text or "").strip().lower()) if c):
        c = _LEAD_FILLER_RE.sub("", clause)
        c = _TAIL_PARTICLE_RE.sub("", c) or c
        # As said, then without its particles: 「去吧」「做吧」「就這樣」 are words of their own.
        if clause in _PLAIN_YES or clause in yes or c in _PLAIN_YES or c in yes:
            kinds.append(YES)
        elif (clause in _PLAIN_NO or clause in no or c in _PLAIN_NO or c in no
              or (c.endswith("了") and c[:-1] in _PLAIN_NO)):
            kinds.append(NO)
        else:
            return ""
    if not kinds:
        return ""
    return "no" if NO in kinds else "yes"


# What answers any yes / no question, whatever it asks about.
_PLAIN_YES = frozenset({
    "ok", "okay", "yes", "y", "yep", "sure", "好", "好的", "好啊", "好喔", "好呀", "可以", "可以了",
    "確認", "確定", "對", "對的", "是", "是的", "沒錯", "沒問題", "就這樣", "同意", "行", "嗯好",
    "要", "要啊", "麻煩了", "拜託", "去吧", "照做", "做吧",
})
_PLAIN_NO = frozenset({
    "no", "n", "nope", "cancel", "不要", "先不要", "不用", "先不用", "取消", "算了", "不行",
    "不可以", "別", "先別", "不了", "不必", "免了", "不需要", "不", "不好", "留著",
})


_DECISION_WORDS_RE = re.compile(
    r"不要|不用|別|取消|算了|等等|等一下|先不|不對|好像|確認|確定|刪|停|再想|考慮")
# 可以 answers the question only when that is all there is; 「可以幫我查一下明天台北
# 天氣嗎？」 is a new request that happens to be polite.
_SHORT_MAYBE_RE = re.compile(r"^(?:可以|可以吧|可以啊|可以嗎|可以了|還可以)[。！!？?]*$")


# 「先別管那篇，幫我寫一封道歉信」 sets the pending action aside AND asks for new
# work; it was answered by asking the old question again and the letter was never
# written. A new request after the clause is a new turn.
_THEN_NEW_WORK_RE = re.compile(
    r"[，,。；;]\s*(?:那|你)?(?:幫我|請你?|麻煩你?|先幫我|改幫我)\s*"
    r"(?:寫|查|找|做|整理|打開|開啟|播|翻譯|算|提醒|訂|寄|傳|改|列|規劃|安排|畫|剪|讀|看一下)")


def touches_the_decision(text: str) -> bool:
    """Does this reply talk about the pending action (a half answer, a hedge)?

    Such a reply is neither a yes nor a no, and it is not a new task either: the
    pending question stays open and is asked again.
    """
    raw = (text or "").strip()
    if _THEN_NEW_WORK_RE.search(raw):
        return False
    return (bool(_DECISION_WORDS_RE.search(raw)) or bool(_SHORT_MAYBE_RE.match(raw))
            or pending_action.hesitates(raw))


def _is_affirmative(text: str, expected: list[str]) -> bool:
    t = _normalize(text)
    if not t:
        return False
    # 「好 我再想想」 starts with an affirmative and is not one.
    if pending_action.hesitates(text):
        return False
    if any(neg in (text or "") for neg in _NEGATIVE):
        return False
    # The whole reply has to be the approval: 「OK嗎？」 and 「可以不要發嗎」 used to
    # pass because they START with an affirmative.
    if reply_kind(text) == YES:
        return True
    bare = _TAIL_PARTICLE_RE.sub("", t.rstrip("。!！.~～ ")) or t
    return any(bare == _normalize(w)
               for w in (expected or pending_action.DEFAULT_CONFIRMATION) if w)


def _is_hold(text: str) -> bool:
    t = text or ""
    return any(w in t for w in _HOLD)


def resolve(text: str, task_state: Optional[dict], *,
            now: Optional[datetime] = None) -> dict[str, Any]:
    """Resolve a short reply against a queued publish. Returns:

        {resolved: bool, kind, reason, authorization?, draft_body?, pending?}

    resolved=False (kind=NOT_RESOLVED) means: not a contextual approval — let the
    normal understanding pipeline handle the utterance as usual.
    """
    ts = task_state or {}
    pending = ts.get("pending_action") or {}
    stage = ts.get("current_stage")
    draft_body = ts.get("draft_body") or ""

    base = {"resolved": False, "kind": NOT_RESOLVED, "reason": "",
            "authorization": None, "draft_body": draft_body, "pending": pending or None}

    # Check 1 + 2: there must be an active pending publish awaiting approval.
    if not pending or pending.get("type") != pending_action.PUBLISH:
        return {**base, "reason": "no_pending_publish"}
    if stage != AWAITING_APPROVAL:
        return {**base, "reason": "not_awaiting_approval"}

    # Check 5: unexpired / unconsumed.
    if not pending_action.is_active(pending, now=now):
        return {**base, "reason": "pending_expired_or_consumed"}

    # A hold/cancel reply revokes the queued publish (§六/§十四).
    if _is_hold(text):
        return {**base, "resolved": True, "kind": REVOKE, "reason": "user_hold"}

    if not _is_affirmative(text, pending.get("expected_confirmation") or []):
        return {**base, "reason": "reply_not_affirmative"}

    # Check 4: SAME draft. We bound the pending action to the stored draft body, so
    # a mismatch means the draft changed underneath us — never carry the approval
    # over to different content (§六).
    if draft_body and not pending_action.matches_content(pending, draft_body):
        return {**base, "reason": "draft_changed"}

    # Check 3: was publishing part of the original agreement? "只擬稿，先不要發" →
    # OK confirms the content only; it must NOT publish.
    if not ts.get("publish_after_approval"):
        return {**base, "resolved": True, "kind": CONTENT_CONFIRMED_ONLY,
                "reason": "draft_only_no_publish_agreed"}

    # All checks pass → mint a ONE-TIME authorization bound to this exact draft.
    auth = external_action_policy.make_authorization(
        platform=pending.get("target_platform", ""),
        account=pending.get("account", ""),
        content=draft_body,
        visibility=pending.get("visibility") or "default",
        now=now,
        source_text="contextual_ok_after_review",
    )
    return {"resolved": True, "kind": AUTHORIZE_PUBLISH,
            "reason": "ok_after_agreed_review", "authorization": auth,
            "draft_body": draft_body, "pending": pending}
