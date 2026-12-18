"""SKILL: routine_reminder — create or disable a daily/standing reminder from
natural language (Phase 2, tool-based, top tier).

Tool-based (does not seize the computer): it only stores or disables a routine;
a due routine later runs through the same /api/chat agent path and safety gates.

Eligibility mirrors the legacy `_resolve_routine_command` interceptor: the
routine intent classifier yields a kind (create_daily / disable). A pasted-posts
style-learning blob never reaches here — the higher-priority paste skill claims
it, and the routine classifier already returns None for a buried 每天 in content.

Behaviour is delegated to the existing, already-tested
`router._resolve_routine_command`, which saves its own messages and applies
_with_conv — so this skill is marked `executor_finishes=True` and the dispatcher
returns its result as-is (ZERO behaviour change).
"""

from __future__ import annotations

from typing import Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_routine_command"


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    from app.agent import routine_intent  # deferred: leaf import, no cycle
    from app.agent.skills import style_learning_from_paste as paste

    # Mutual exclusivity at the PRECONDITION layer (not inside the executor): a
    # pasted-posts style-learning request is NEVER a routine, even if the pasted
    # content contains 每天. paste._eligible keys on a style cue + enough pasted body,
    # so this holds for a SINGLE-BLOCK paste too (no 2-paragraph requirement) — the
    # exact case where routine_intent's own buried-每天 guard is defeated. With this,
    # paste and routine can never both be eligible, so the router never goes ambiguous.
    if paste._eligible(message or "", context):
        return False
    # The scheduler is CARRYING OUT a standing order here, not receiving one. While it
    # runs, 「每天九點跑我的週報流程」 is the instruction to run that flow - booking it
    # again is what kept the saved flow from ever running.
    from app.runtime import proactive

    try:
        if proactive.executing_routine():
            return False
    except Exception:  # noqa: BLE001
        pass
    try:
        decision = routine_intent.classify(message or "") or {}
    except Exception:  # noqa: BLE001 - a classifier hiccup must not crash selection
        return False
    if decision.get("kind"):
        return True
    # 「待會提醒我倒垃圾」 is a reminder request that names no time, so nothing can be
    # booked - but it is still OURS to answer. Handing it to the model produced
    # 「沒問題，待會提醒你倒垃圾」 with no reminder behind it. Asking which time is
    # the honest answer; a promise nothing keeps is not.
    if decision.get("reason") == "vague_time":
        return True
    # The platform 小言 asked for, or 「不用確認，直接發」 said of the posting routine just
    # booked (routines/posting): the executor checks the conversation and returns None
    # when it is neither.
    from app.routines import posting

    if posting.may_be_about_a_booking(message or ""):
        return True
    # A bare time is how people answer 「大概多久之後？」. The executor checks whether a
    # question is actually outstanding and returns None if not, so nothing else loses
    # a turn to this.
    return _is_only_a_time(message or "")


# Everything a bare time answer can be made of. Anything left after removing these
# is the user saying something, not naming a clock.
_TIME_CHARS = set("0123456789１２３４５６７８９０:：.、 　\t"
                  "點分秒時半個小後之再等大約概明今天早上中午下午晚傍夜鐘前內左右多"
                  "週星期一二三四五六七八九十日號月年好嗎吧啦喔ㄛ")


def _is_only_a_time(message: str) -> bool:
    """True when the whole message IS a time, e.g. 「九點」 answering 「大概幾點？」.

    It used to be 「14 characters or fewer and a time can be found inside」, which is a
    different claim: 「每天九點跑我的週報流程」 and 「九點要去銀行」 both fit, and both say
    something the clock is only part of. Whatever is left after the time words is the
    instruction, and an instruction is not an answer to 「幾點」.
    """
    from app.agent import one_off_time

    t = (message or "").strip()
    if not t or len(t) > 14:
        return False
    if one_off_time.resolve(t)["at"] is None:
        return False
    remainder = [c for c in t if c not in _TIME_CHARS]
    return len(remainder) < 2


def run(message: str, conversation_id: str) -> Optional[dict]:
    """Delegate to the existing interceptor (which saves messages + applies
    _with_conv). Returns its finished envelope, or None (e.g. the paste-priority
    guard) so the caller falls back to the waterfall."""
    from app.agent import router  # deferred: avoids an import cycle at module load

    return router._resolve_routine_command(conversation_id, message)


SKILL = SkillSpec(
    name="routine_reminder",
    intent_description=(
        "使用者要建立或停用每天/例行的提醒或待辦(例:每天9點提醒我吃藥、"
        "這件例行任務不用做了)。屬於排程/記憶,不對外發布、不操作畫面。"
    ),
    trigger_examples={
        "positive": ["每天9點提醒我吃藥", "每天早上幫我整理收件匣", "那件每天的提醒不用做了"],
        "negative": ["學我這些貼文的風格<貼了多篇>", "幫我寫一篇貼文", "停"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=(),
    steps=Steps.deterministic(HANDLER),
    output_contract="routine",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=80,
    enabled=True,
    executor_finishes=True,
)
# Registration is performed explicitly by registry.ensure_loaded().
