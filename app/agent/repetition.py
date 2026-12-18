"""Notice that the user keeps asking for the same thing, and offer to keep it.

小言 can be taught a skill and can be shown one. What it could not do is the thing
that makes an assistant feel like one: notice by itself. A person who has been
asked for the same report three Mondays running says 「要我固定幫你做嗎？」 without
being told to.

This is pure counting over what was already stored — no new recording, no
watching. It looks at the user's own past messages, groups the ones that are
asking for the same job, and reports when a group is worth offering to keep. The
offer itself is still the user's decision; nothing is created here.

Deliberately conservative:
  - three occurrences, not two: twice is a coincidence and an assistant that
    offers on every repeat is a nag
  - the same job, not the same words: 「幫我整理本週成交」 and 「整理這週的成交」 are
    one habit, and requiring identical text would find almost nothing
  - never for anything risky: a repeated 「把檔案刪掉」 is not a routine to propose
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

MIN_OCCURRENCES = 3

# Words that carry no information about WHAT the job is.
_NOISE = ("幫我", "幫忙", "麻煩", "請", "一下", "可以", "我要", "我想", "然後",
          "那", "這", "的", "了", "嗎", "呢", "吧", "喔", "啊",
          "今天", "明天", "昨天", "現在", "剛剛", "等等")

# Never propose a standing arrangement for these, however often they are asked.
_NEVER_OFFER = ("刪除", "刪掉", "清除", "移除", "解除", "付款", "轉帳", "下單",
                "發布", "發文", "寄出", "送出", "登入", "密碼",
                # Calling something off is not a job to keep: 「…不用做了」 said after a
                # request asked twice was offered as a skill (2026-11-11).
                "不用做", "不要做", "別做了", "取消", "停止", "停掉")


def _fingerprint(text: str) -> str:
    """What the request is ABOUT, with the phrasing taken out."""
    out = str(text or "")
    # A path or a link says WHERE, not what the job is: nineteen different requests about
    # one folder shared its long path, read as 「the same request asked 4 times」, and
    # the keep-it offer quoted another sentence (2026-10-25).
    from app.files import path_text

    out = path_text.PATH_OR_LINK_RE.sub(" ", out)
    for word in _NOISE:
        out = out.replace(word, "")
    out = re.sub(r"[\s\W_0-9]", "", out)
    return out


def _is_offerable(text: str) -> bool:
    """Not for something that leaves the computer or calls work off - and not for a control
    (volume, standby, the microphone, next song…): 「音量幫我調15%」 said three times in one
    conversation was turned into a skill by the answer 「好」 (installed log 2026-12-01). The
    habits noticed across days leave out a wider list (habits._CONTROL_RE, which also holds
    行程 / 對話 / 技能: a real job such as 「做成 Word 行程表」 may still be kept here)."""
    said = str(text or "")
    return not any(word in said for word in _NEVER_OFFER) and not _A_CONTROL_RE.search(said)


# Switching something on this computer, not a job: volume, standby, the microphone, the song.
_A_CONTROL_RE = re.compile(
    r"待機|休息|麥克風|收音|聽得到|聽到我|在嗎|換一首|下一首|上一首|暫停|繼續播|音量|大聲一點|小聲一點|"
    r"靜音|停止播|關掉音樂|把音樂關|鬧鐘|謝謝|早安|午安|晚安|你好|哈囉")


def _similar(a: str, b: str, *, threshold: float = 0.7) -> bool:
    """Two fingerprints describing one job.

    Exact equality finds almost nothing: 「幫我整理本週成交」 and 「整理這週的成交」
    are the same habit and differ by one character. Overlap of the characters that
    remain after the phrasing is stripped is crude and holds up in Chinese, where
    the content words are the characters.
    """
    # Three comparisons of 「the same job」 exist, each for its own question, on purpose:
    # this one (loose: one conversation, the owner is asked before anything is kept),
    # habits.same_job (strict: across days, it may become a standing routine) and
    # followups._same_job (the unfinished job that was finished later). The strict one
    # here would not join 「幫我整理本週成交」 with 「整理這週的成交」.
    if not a or not b:
        return False
    first, second = set(a), set(b)
    overlap = len(first & second) / max(len(first), len(second))
    return overlap >= threshold


def find_habit(messages: list[dict], *, min_occurrences: int = MIN_OCCURRENCES) -> dict[str, Any]:
    """The job this user keeps asking for, or an empty verdict.

    `messages` are stored turns: {role, content}. Only the user's own count.
    """
    asked = [str(m.get("content") or "") for m in (messages or [])
             if m.get("role") == "user"]
    groups: dict[str, list[str]] = {}
    for text in asked:
        key = _fingerprint(text)
        if len(key) < 3 or not _is_offerable(text):
            continue
        # Join an existing group when it is describing the same job, so that
        # 本週 and 這週 do not become two habits asked once each.
        match = next((k for k in groups if _similar(k, key)), key)
        groups.setdefault(match, []).append(text)

    best = max(groups.items(), key=lambda kv: len(kv[1]), default=None)
    if best is None or len(best[1]) < min_occurrences:
        return {"found": False, "occurrences": 0, "examples": []}
    return {"found": True, "key": best[0], "occurrences": len(best[1]),
            # The most recent phrasing is the one to quote back: it is how they
            # say it now, not how they said it first.
            "example": best[1][-1], "examples": best[1][-3:]}


# 「我是要他記住檢查大腦 他怎麼會變房屋速記?」: the offer was a sentence and nothing
# more - answering it did not create anything, so the next turn was read as 「list my
# skills」 and named an unrelated one. The offer is now remembered, and the answer
# to it is what turns the repeated request into a skill.
_PENDING_SETTING = "repetition_offer_pending"
# The answer to an offer is a whole short sentence, matched exactly. 「要開瀏覽器」,
# 「好想睡覺」 and 「技能市集在哪」 were all read as 「yes」 by a startswith match, and the
# request the owner actually made was dropped for an answer to a question about
# something else.
_YES = frozenset({"好", "好啊", "好的", "要", "記起來", "記下來", "幫我記", "幫我記起來",
                  "存起來", "學起來", "可以", "沒問題", "技能", "存成技能", "記成技能",
                  "ok", "yes", "嗯"})
_NO = frozenset({"不用", "不要", "免了", "算了", "先不用", "先不要", "不必", "沒關係",
                 "不用了", "不要了"})
# An offer nobody answered is not an open question days later.
OFFER_GOOD_FOR_S = 30 * 60


def remember_pending(conversation_id: str, habit: dict[str, Any], steps=None) -> None:
    """The offer, and how the job was just done - the yes builds the skill from both."""
    import time

    try:
        from app.db import database
        from app.skills import self_made

        database.set_setting(_PENDING_SETTING, {
            "conversation_id": str(conversation_id or ""),
            "example": str(habit.get("example") or ""),
            "key": str(habit.get("key") or ""),
            "method": self_made.method_from_steps(steps),
            # A habit kept by the clock (habits.py): the yes books this routine instead.
            "routine": habit.get("routine") or None,
            "at": time.time(),
        })
    except Exception:  # noqa: BLE001 - an offer must never break a turn
        pass


def pending_offer(conversation_id: str) -> dict[str, Any]:
    import time

    try:
        from app.db import database

        stored = database.get_setting(_PENDING_SETTING, None)
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(stored, dict) or not stored.get("example"):
        return {}
    if str(stored.get("conversation_id") or "") != str(conversation_id or ""):
        return {}
    if time.time() - float(stored.get("at") or 0.0) > OFFER_GOOD_FOR_S:
        return {}
    return stored


def clear_pending() -> None:
    try:
        from app.db import database

        database.set_setting(_PENDING_SETTING, None)
    except Exception:  # noqa: BLE001
        pass


# 「要我把它記成一個技能嗎？」 was answered 「（記成）一個技能」 - heard as 「繼承一個技能」 -
# and that was taken for a new request (「你是指要把哪一套流程…」): 「他好像無法繼承上下文」
# (owner, 2026-11-15). A short reply that says the offer's own word back, with no 「不」 in
# it, is a yes to the offer.
_SAYS_THE_OFFER_BACK_RE = re.compile(r"技能|記起來|記下來|記成|存起來")
_REFUSES_RE = re.compile(r"不|別|免|算了|沒有要|取消")
# Saying the offer's word back answers it; ASKING something with that word does not
# (「技能市集在哪」, the offer read back as 「要我把它記成技能嗎？」), nor naming another thing
# that has the word in it (the skill market, the list of skills).
_ASKS_RE = re.compile(r"[?？]|嗎|呢|哪|什麼|甚麼|怎麼|如何|為什麼|幾個|有沒有")
_ANOTHER_THING_RE = re.compile(r"技能(?:市集|商店|市場|清單|列表|有哪些)")


def answer_to_offer(text: str) -> str:
    """"yes" / "no" / "" - what the owner said about the offer that is open."""
    from app.agent import confirmation_resolver

    said = confirmation_resolver.short_answer(text, yes=_YES, no=_NO)
    if said:
        return said
    short = re.sub(r"[\s，。！？、,.!?~～]+", "", str(text or ""))
    if (2 <= len(short) <= 12 and _SAYS_THE_OFFER_BACK_RE.search(short)
            and not _ASKS_RE.search(str(text or "")) and not _ANOTHER_THING_RE.search(short)):
        return "no" if _REFUSES_RE.search(short) else "yes"
    return ""


def teach_sentence(example: str) -> str:
    """The repeated request, written as the teach instruction 小言 already understands."""
    name = str(example or "").strip().strip("。.!！?？")[:14]
    return f"教你一個技能，叫「{name}」，內容是{example}"


def offer(habit: dict[str, Any]) -> str:
    """What to say. A question, not an announcement — the user decides."""
    if not habit.get("found"):
        return ""
    return (f"我注意到「{habit['example']}」你問過 {habit['occurrences']} 次了。"
            "要我把它記成一個技能嗎？以後你說一次就好。")


# An offer already made is not made again. Without this the same suggestion
# arrives after every repeat, which is nagging rather than noticing.
_OFFERED_SETTING = "repetition_offers_made"


def already_offered(key: str) -> bool:
    try:
        from app.db import database

        made = database.get_setting(_OFFERED_SETTING, None) or []
        return str(key) in {str(k) for k in made}
    except Exception:  # noqa: BLE001 - a suggestion must never break a turn
        return True          # unsure -> stay quiet


def remember_offer(key: str) -> None:
    try:
        from app.db import database

        made = list(database.get_setting(_OFFERED_SETTING, None) or [])
        if str(key) not in made:
            made.append(str(key))
        database.set_setting(_OFFERED_SETTING, made[-300:])
    except Exception:  # noqa: BLE001
        pass


def suggestion_for(conversation_id: str, *, lookback: int = 60) -> str:
    """The one line to add to a reply, or "" — the whole feature, wired.

    Reads what is already stored; records nothing new. Silent unless the same
    job has been asked three times and has not been offered before.
    """
    try:
        from app.db import database

        messages = database.recent_messages(conversation_id, limit=lookback)
        habit = find_habit(messages)
    except Exception:  # noqa: BLE001
        return ""
    if not habit.get("found") or already_offered(habit["key"]):
        return ""
    # Only on a turn that IS the habit. Once 「換工作音樂」 had been asked three
    # times, the offer rode on whatever came next - 「有收到我的訊息嗎」 included.
    if not asks_for_the_habit(messages, habit):
        return ""
    remember_offer(habit["key"])
    return offer(habit)


def asks_for_the_habit(messages: list[dict], habit: dict[str, Any]) -> bool:
    latest = next((str(m.get("content") or "") for m in reversed(messages or [])
                   if m.get("role") == "user"), "")
    key = _fingerprint(latest)
    return len(key) >= 3 and _similar(key, str(habit.get("key") or ""))
