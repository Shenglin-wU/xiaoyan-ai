"""Was this sentence said to 小言 at all?

Installed log, 2026-11-10 17:28. The owner took a phone call on the speaker. Their voice
passes the voiceprint, so no name is needed (owner: 「如果有聲紋 是否就不用每一句話叫他名字?」)
- and 小言 answered thirteen sentences of that call, out loud, into it: 「我是範例房屋的
王先生…」 got 「王先生您好，已經幫您記下來了。不過我是 AI 管家…」, 「請問您什麼時候」 got
「我是電腦裡的 AI 軟體，沒有實體也沒辦法出門看屋」.

Nothing in the words alone is a rule: the same 「不是，是…」 is a correction when said to
小言 and a clarification when said to a caller. What tells them apart is the situation -
someone else was just heard in the room, the name was not said - and then the meaning,
read with the last lines of the conversation and how old they are. The orb reports the situation
(`heard = among_others`); here the LIGHT model reads the sentence with the last lines of
the conversation and says whether it was meant for 小言. Only a sure 「said to someone
else」 leaves the sentence unanswered; no answer in time, no key, a doubt - and the turn
goes on exactly as before.

Measured on the installed copy's own messages (read only): the thirteen sentences of the
call, 11-13 left unanswered; of 200 other real requests judged as if heard the same way,
8 left unanswered, and those were themselves things said to other people or a video's
sound (「我是，請問」, 「回測完回要快封掉，你看這」, 「歡迎收看」).
"""

from __future__ import annotations

import datetime
import json
import re
from typing import Callable, Optional

from app.logging_setup import get_logger

logger = get_logger("app.agent.addressed")

# What the client says about how a sentence was heard: the owner's voice, no name, and
# another person's voice in the room a moment before.
AMONG_OTHERS = "among_others"
# The weaker note: the owner's voice, no name - and nobody else heard. A phone call taken
# on the handset sounds exactly like this (installed log, 2026-11-14 16:46: 「喂，範例房屋
# 某某店你好，很高興為您服務」 and the two sentences after it were each answered,
# aloud, into the call). There is no other voice to notice, so only the meaning tells.
# Most of what the owner says to 小言 is heard this way too, so it costs nothing extra:
# no second model is asked. When such a sentence is one nothing recognises as a request,
# the model that answers is told the situation (`aside_note`) and may answer with
# ASIDE_MARK alone; the turn then ends as a sentence left unanswered.
NO_NAME = "no_name"
ASIDE_MARK = "〔不是對我說的〕"
_MARK_OPENINGS = ("〔", "[不是", "［不是", "（不是對我說", "(不是對我說", "【不是對我說")


def aside_note() -> str:
    """For the model's turn note, when the sentence was heard by voice with no name and
    nothing recognised it as a request."""
    return (
        "\n\n【這句是麥克風聽到的，主人沒有叫你的名字】主人可能正在講電話（用話筒，你聽不到對方），"
        "或在跟身邊的人說話，麥克風只是剛好收到。先判斷這句是不是對你說的：\n"
        "- 是對你說的：交代你做事、問你問題、接著你們剛剛的對話（看上面最近的對話）、跟你閒聊、"
        "不完整但像是要你查或做的短句 → 照平常回覆。\n"
        "- 明顯是對別人說的：接電話的開場白（「喂，某某公司你好」）、向對方介紹自己、用先生／小姐／您稱呼對方、"
        "談兩個人之間的事（對方的車、鑰匙、約時間、帶看、有沒有聯絡誰）、句子裡的「你」做了你這個 AI 不可能做的事"
        "（借了東西、跟誰聯絡、去了哪裡、昨天打給誰）、接著一段你沒有參與的談話 → "
        "不要回答、不要呼叫任何工具、不要猜他在忙什麼也不要說「您先忙」，整個回覆只輸出這幾個字："
        + ASIDE_MARK + "\n"
        "只有有把握是對別人說的才這樣做；看不出來就照平常回覆。"
    )


# 「喂」「喂你好」「喂，請說」 with no name: the phone being answered. Nobody opens a
# request to their assistant with 喂 and nothing else; the orb used to answer 「我在，請說」
# aloud, into the call. (「喂，幫我播音樂」 is a request and is not this.)
_PHONE_OPENING_RE = re.compile(
    r"^喂+(?:你好|您好|哈囉|hello|hi)?(?:請說|請講|請問|哪位|您哪位|你哪位|請問哪位|請問您哪位|找哪位|哪裡找)?$",
    re.IGNORECASE)


def answers_the_phone(text: str) -> bool:
    return bool(_PHONE_OPENING_RE.match(re.sub(r"[\s，,。.!！?？~～、]+", "", str(text or ""))))


def is_aside_mark(text: str) -> bool:
    """Is the whole reply the mark (however the model bracketed it)?"""
    said = "".join(str(text or "").split())
    return "不是對我說的" in said and len(said) <= 16


def begins_aside_mark(text: str) -> bool:
    """Is a reply still being written beginning like the mark? (It is neither shown nor
    said while it streams.)"""
    return str(text or "").lstrip().startswith(_MARK_OPENINGS)

# 小言 asked something this recently and nothing was said since: a bare 「好」 is its answer.
# There is no wider 「in an exchange」 exemption. One existed (any reply under 45 s old
# switched the reading off) and one answered sentence then re-opened the whole call: the
# owner said 「喂」 before the caller was heard, 小言 answered 「我在，請說」, and every
# sentence after it passed unread, each answer renewing the 45 s (review, 2026-11-11).
# The reading sees the last lines and their ages; that is what an exchange is.
JUST_ASKED_S = 30.0

REASON = "not_for_me"

_PROMPT = (
    "你是裝在主人電腦裡的 AI 管家。麥克風剛聽到主人說了一句話。主人這次沒有叫你的名字，"
    "而且旁邊剛剛有別人在說話（可能是電話擴音、客人、同事，或電腦正在播的影片、音樂）。請判斷：這句話是在對你說，"
    "還是主人在跟那個人說、或在對影片自言自語？\n\n"
    "是對你說的（true）：\n"
    "- 要你做事、查資料、操作電腦、寫東西、播放、提醒、待機；問你問題；跟你閒聊。\n"
    "- 回答你剛剛問他的問題；更正或接著你剛剛的回覆。\n"
    "- 只有名詞或不完整、像是語音聽錯的短句（例如「中山路的大樓實價登錄」「手機待機」）："
    "那多半是要你查或要你做的事。\n\n"
    "不是對你說的（false）——要有明確的跡象才算：\n"
    "- 主人在向別人介紹自己（「我是某公司的某某」）。\n"
    "- 用先生／小姐／您稱呼對方，或談兩個人之間的事：對方來電、約見面時間、帶看房子、問對方的需求。\n"
    "- 在回答別人問他的話，或接著一段你沒有參與的談話往下講（你最近的回覆是很久以前的，內容也接不上）。\n"
    "- 在對正在播的影片或音樂的內容反應、吐槽、跟著講（例如「不是，不是阿嬤」「他怎麼這樣」），"
    "裡面沒有要你做的事。\n\n"
    "只有在有把握是對別人說的時候才回答 false；看不出來就回答 true。\n\n"
    "最近的對話（由舊到新，括號是多久以前）：\n{recent}\n{doing}\n"
    "主人剛說的這句：「{sentence}」\n\n"
    "只輸出 JSON：{\"for_me\": true 或 false, \"why\": \"一句話說明\"}"
)


_QUIET_OPENINGS = ("（這句聽起來不是在跟我說", "（旁邊有人在說話，我不確定這句")


def quiet_line(name: str = "") -> str:
    """What the panel shows instead of an answer. Never spoken: it would be said into the
    very conversation it stayed out of."""
    who = (name or "").strip() or "小言"
    return f"（這句聽起來不是在跟我說，我沒有回應。要叫我，請先說「{who}」。）"


def unsure_yes_line(said: str, name: str = "") -> str:
    """A bare 「好」 / 「可以」 heard among other people's talk may have been THEIR answer,
    not 小言's. Nothing is approved on it; it is asked for again with the name."""
    who = (name or "").strip() or "小言"
    word = " ".join(str(said or "").split())[:8]
    return (f"（旁邊有人在說話，我不確定這句「{word}」是不是對我說的，所以沒有動作。"
            f"要我繼續，請說「{who}，{word}」。）")


def is_quiet_line(text: str) -> bool:
    """Is this reply one of the lines above? A result replayed after a restart can arrive
    without its meta; the client must still not say it aloud."""
    return str(text or "").lstrip().startswith(_QUIET_OPENINGS)


def _age_s(created_at: str, now: Optional[datetime.datetime] = None) -> float:
    try:
        at = datetime.datetime.fromisoformat(str(created_at or ""))
    except ValueError:
        return 1e9
    if at.tzinfo is None:
        at = at.replace(tzinfo=datetime.timezone.utc)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return max(0.0, (now - at).total_seconds())


def _age_zh(seconds: float) -> str:
    if seconds >= 1e8:
        return "不知道多久以前"
    if seconds < 90:
        return f"{int(seconds)} 秒前"
    if seconds < 5400:
        return f"{int(seconds // 60)} 分鐘前"
    if seconds < 172800:
        return f"{int(seconds // 3600)} 小時前"
    return f"{int(seconds // 86400)} 天前"


def just_asked(history: list[dict], now: Optional[datetime.datetime] = None) -> bool:
    """Did 小言 ask something seconds ago, with nothing said since? `history` is recent
    messages with `created_at` (oldest first)."""
    if not history or history[-1].get("role") != "assistant":
        return False
    last = history[-1]
    text = str(last.get("content") or "").rstrip()
    return (text.endswith(("？", "?"))
            and _age_s(str(last.get("created_at") or ""), now) <= JUST_ASKED_S)


def _recent_lines(history: list[dict], now: Optional[datetime.datetime] = None) -> str:
    lines = []
    for m in (history or [])[-3:]:
        who = "主人" if m.get("role") == "user" else "你"
        text = " ".join(str(m.get("content") or "").split())[:80]
        lines.append(f"{who}（{_age_zh(_age_s(str(m.get('created_at') or ''), now))}）：{text}")
    return "\n".join(lines) or "（沒有）"


def said_to_someone_else(message: str, history: list[dict], *,
                         llm_call: Optional[Callable[[str], Optional[str]]],
                         now: Optional[datetime.datetime] = None, doing_now: str = "") -> bool:
    """True only when the model is sure the sentence was said to another person. No
    caller, no answer in time, an answer that is not the asked JSON: False.
    `doing_now`: the request 小言 is working on, when the sentence arrived mid-task."""
    text = " ".join(str(message or "").split())
    if len(text) < 2 or llm_call is None:
        return False
    doing = ""
    if (doing_now or "").strip():
        # A correction of the running task, something added to it or a word to stop it
        # is for 小言 whoever else is in the room.
        doing = ("\n你現在正在做主人交代的這件事：「%s」。如果這句是在更正、補充或叫停這件事，"
                 "就是對你說的。\n" % " ".join(doing_now.split())[:120])
    prompt = (_PROMPT.replace("{recent}", _recent_lines(history, now)).replace("{doing}", doing)
              .replace("{sentence}", text[:200]))
    try:
        raw = llm_call(prompt) or ""
    except Exception as exc:  # noqa: BLE001 - a judgement that fails is no judgement
        logger.info("addressed: judgement failed: %s", exc)
        return False
    found = re.search(r"\{.*\}", raw, re.S)
    if not found:
        return False
    try:
        verdict = json.loads(found.group(0))
    except (TypeError, ValueError):
        return False
    if not isinstance(verdict, dict) or verdict.get("for_me") is not False:
        return False
    # Never the words themselves in the log: this is someone's phone call.
    logger.info("addressed: left unanswered (said to someone else), %d chars", len(text))
    return True


def envelope(name: str = "", *, line: str = "", unsure: bool = False) -> dict:
    """The reply for a sentence left unanswered: a line for the panel, nothing to say.
    `unsure`: 小言 does not know whom it was for (a bare yes) - the client shows the line
    but does not start waiting for the name."""
    from app.agent import progress

    line = line or quiet_line(name)
    return {"status": progress.DONE, "friendly_message": line, "display_text": line,
            "speakable_text": "", "steps": [], "confirmation": None, "context_update": {},
            "metrics": {"llm_rounds": 0, "tool_calls": 0},
            "meta": {"reason": REASON, "not_for_me": True, "unsure": bool(unsure),
                     "tool_loop": False}}
