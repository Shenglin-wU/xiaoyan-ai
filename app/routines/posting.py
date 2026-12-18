"""A routine that posts: where it posts, and what the owner is told when it is booked.

Installed log, 2026-11-14 18:11-18:13. The owner asked for a post every morning, in
pieces, the way people talk: 「早上十點幫我PO文」 → 「Facebook，你就幫我發一篇，隨便發一個
新聞」 → 「我要你每天早上十點幫我發最新的新聞」 (booked at once, from that sentence alone) →
「…然後是跟房地產相關的」 a second later → 「我不用確認，你可以直接發」.

What was booked was 「幫我發最新的新聞」: no platform and no subject. At ten the next
morning that is a request for headlines, not a post - a routine posts by itself only when
its own instruction names where (`router._routine_post`). The rest of the sentence went
to the model, which answered 「已經完全記下來了…在 Facebook 準備好草稿，等你確認」 with
nothing changed, and the booking's own reply said 「安全層仍會在真正執行前停下來」, so the
owner said 「不用確認，直接發」 - which was then taken as 「post now」.

So, at the booking:
  * whether the job is a post, and where, is read from the sentence and - when the
    sentence leaves it out - from what the owner said in the last few minutes;
  * a post with no platform anywhere is asked about, not booked;
  * the reply says what will really happen: it posts by itself, without asking;
  * the same sentence said to its end replaces what its first half booked.
"""

from __future__ import annotations

import re
import time
from typing import Any

POST_LEVELS = ("publish_content", "schedule_content")
# How long what the owner said before still says what 「發」 means and where.
SAID_LATELY_S = 600.0
# The rest of a sentence arrives within seconds of its first half.
SAME_SENTENCE_S = 90.0
# A word about the booking (「不用確認」, the platform we asked for) is about it this long.
ABOUT_THE_BOOKING_S = 300.0

# 發 that can be 「post」: not 發現 / 發生 / 發票…, not 發給 / 發訊息 (a message to someone).
_COULD_POST_RE = re.compile(r"發(?![現生票燒炎明展覺呆給訊信送])|貼文|po文|po一", re.I)
_NO_NEED_TO_ASK_RE = re.compile(
    r"不用(?:再)?(?:跟我|給我|先)?確認|不[用必](?:再)?問我|不必(?:再)?確認|不用(?:先)?給我看|"
    r"(?:你)?(?:可以)?(?:就)?直接發(?:就好|就可以|就行|吧|布|佈)?[。！!]?$")

_BOOKED: dict[str, dict[str, Any]] = {}
_ASKED_WHERE: dict[str, dict[str, Any]] = {}


def _bare(text: str) -> str:
    return re.sub(r"[\s，,。.、！!？?～~]+", "", str(text or ""))


def reads(text: str) -> tuple[bool, str]:
    """(does this sentence ask for a post, the platform it names)."""
    from app.agent import publish_intent

    try:
        level = (publish_intent.classify(text) or {}).get("level")
        platform = publish_intent.detect_platform(text) or ""
    except Exception:  # noqa: BLE001 - a reading that fails is no reading
        return False, ""
    return level in POST_LEVELS, platform


def target(message: str, said_before: list[str]) -> dict[str, Any]:
    """Is the job this sentence books a post, and where? `said_before`: the owner's own
    words of the last few minutes, newest first."""
    posts, platform = reads(message)
    if posts and platform:
        return {"posts": True, "platform": platform, "from_context": False}
    talked_of_posting, where = False, ""
    for text in said_before or []:
        asked, named = reads(text)
        if asked or (named and _COULD_POST_RE.search(text)):
            talked_of_posting = True
            where = where or named
        if talked_of_posting and where:
            break
    if not posts:
        posts = talked_of_posting and bool(_COULD_POST_RE.search(message))
    if not posts:
        return {"posts": False, "platform": "", "from_context": False}
    return {"posts": True, "platform": platform or where, "from_context": not platform and bool(where)}


def name_of(platform: str) -> str:
    from app.agent import site_catalog

    return site_catalog.platform_name(platform, platform)


def instruction_for(instruction: str, platform: str, from_context: bool) -> str:
    """What the scheduler hands the agent. The platform is in the words themselves:
    that is what lets the routine post without asking when its time comes."""
    if not from_context:
        return instruction
    return f"在 {name_of(platform)} 發文：{instruction}"


def booked_line(when: str, platform: str, title: str, extra: str = "") -> str:
    name = name_of(platform)
    return (f"記住了。{when} 我會把要發到 {name} 的這一篇寫好：{title}。{extra}\n\n"
            "內容是到時候才寫的，你還沒看過，所以我不會自己發出去：寫好會把草稿給你，"
            "你看過、說要發，我把那一篇的內容和帳號給你確認後才發。"
            f"（想要時間到就自動發，請用「排貼文」把每一篇的原文先給我，你同意的是那些原文。）"
            f" 要停用時說「{title} 不用做」就行。")


def note_booked(conversation_id: str, message: str, ids: list[int], post: dict[str, Any],
                when: str) -> None:
    _BOOKED[conversation_id or ""] = {"message": message, "ids": list(ids), "at": time.time(),
                                      "posts": bool(post.get("posts")),
                                      "platform": str(post.get("platform") or ""), "when": when}


def half_sentence_ids(conversation_id: str, message: str) -> list[int]:
    """The routines the FIRST HALF of this sentence booked a moment ago. A pause sends a
    sentence in two pieces; the second arrives as the whole sentence, and the whole
    sentence is what the owner asked for."""
    last = _BOOKED.get(conversation_id or "")
    if not last or time.time() - last["at"] > SAME_SENTENCE_S:
        return []
    before, now = _bare(last["message"]), _bare(message)
    if not before or before == now or before not in now:
        return []
    _BOOKED.pop(conversation_id or "", None)
    return list(last["ids"])


def ask_where(conversation_id: str, message: str) -> str:
    _ASKED_WHERE[conversation_id or ""] = {"message": message, "at": time.time()}
    return "要發在哪個平台？Facebook、Threads（脆）還是 IG？跟我說了我就排進去，現在還沒排。"


def where_answer(conversation_id: str, message: str) -> str:
    """The booking sentence with the platform the owner just named, when we asked."""
    asked = _ASKED_WHERE.get(conversation_id or "")
    if not asked or time.time() - asked["at"] > ABOUT_THE_BOOKING_S:
        return ""
    said = str(message or "").strip()
    _, platform = reads(said)
    if not platform or len(_bare(said)) > 16:
        return ""
    _ASKED_WHERE.pop(conversation_id or "", None)
    return f"{asked['message']}，發在 {name_of(platform)}"


def no_need_to_ask(conversation_id: str, message: str) -> str:
    """「不用確認，你可以直接發」 right after a posting routine was booked is about the
    routine. Read as a request, it posted on the spot."""
    last = _BOOKED.get(conversation_id or "")
    if not (last and last.get("posts")) or time.time() - last["at"] > ABOUT_THE_BOOKING_S:
        return ""
    said = str(message or "").strip()
    if len(_bare(said)) > 20 or not _NO_NEED_TO_ASK_RE.search(said):
        return ""
    # The post is written at that time and the owner has not seen it: 「不用確認」 cannot
    # approve words that do not exist yet (P0b S7, 2026-12-01).
    return (f"這個排程的內容是到時候才寫的，你還沒看過，所以我沒辦法不問就發到 {name_of(last['platform'])}："
            f"{last['when']} 我會先把草稿寫好給你，你同意那一篇我才發。"
            "想讓它時間到就自動發，請先把每一篇的原文給我排，你同意的就是那些原文。")


def may_be_about_a_booking(message: str) -> bool:
    """Cheap first look for the skill's precondition; the executor checks the conversation."""
    now = time.time()
    said = str(message or "").strip()
    if not said or len(_bare(said)) > 20:
        return False
    if any(now - a["at"] <= ABOUT_THE_BOOKING_S for a in _ASKED_WHERE.values()) and reads(said)[1]:
        return True
    return (any(b.get("posts") and now - b["at"] <= ABOUT_THE_BOOKING_S for b in _BOOKED.values())
            and bool(_NO_NEED_TO_ASK_RE.search(said)))


def forget_all() -> None:
    _BOOKED.clear()
    _ASKED_WHERE.clear()
