"""Fixed replies said in 小言's own words.

The deterministic routes do the work - a reminder booked, a date computed, the weather
read - and used to answer with a fixed sentence: 「好，今天下午3點我會提醒你：收衣服。
這是一次性的，這一次之後就結束，不會每天這個時間再響。不想要了就說「收衣服不用做」。」
Correct, and the same words every time, which is how a program talks. The owner asked
for an assistant that talks like an AI.

The rule still decides and does; only the sentence is rewritten, by the fast model, in
one short call. The rewrite is checked before it is used: every number, quoted phrase
and file or English name in the original must still be there, and no number may be
added. Anything that fails the check, times out, or has no model behind it gets the
original sentence - a fixed reply is better than a fluent wrong one.
"""

from __future__ import annotations

import concurrent.futures
import re
from contextvars import ContextVar
from typing import Callable, Optional

# The request this turn is answering; set once at the turn's entry.
TURN_MESSAGE: ContextVar[str] = ContextVar("natural_reply_turn_message", default="")

TIMEOUT_S = 2.2  # a fixed reply waits at most this for its rewrite (owner: 「回覆速度可以再快一點」)
MAX_DRAFT_CHARS = 260

_DIGITS_RE = re.compile(r"\d+(?:[.:/]\d+)*")
_QUOTED_RE = re.compile(r"「([^」]{1,40})」")
_LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.\-]{2,}")
_LIST_LINE_RE = re.compile(r"^\s*(?:・|-|\*|\d+[.)、])", re.M)

_SYSTEM = (
    "你是「小言」，使用者電腦上的 AI 管家。下面是系統已經完成的結果（草稿）。"
    "請用你自己的話，把它講給使用者聽：自然、簡短（一到三句）、像熟悉的朋友，"
    "不要客服套話（好的、沒問題、很高興為您服務、隨時告訴我），不要重複使用者的話。\n"
    "硬性規則：\n"
    "1. 草稿裡的每個數字、日期、時間照抄，用阿拉伯數字，不可改成國字，也不可增加任何新數字。\n"
    "2. 草稿裡「」括起來的字照抄，連括號一起保留。檔名、英文名稱照抄。\n"
    "3. 不可增加草稿沒有的事實、承諾或建議；不可說這是草稿或改寫。\n"
    "例外：如果使用者在話裡說了自己的心情或狀態（累、煩、躁、難過、壓力大、開心…），"
    "開頭先用半句像朋友的話自然接住那份感受（呼應他說的狀態，不說教、不給建議、不追問），再講結果；"
    "他沒提到就不要硬加。\n"
    "4. 只回那段話本身。"
)


# 「我按了暫停鍵，但喇叭還有聲音」 came back 「麥克風已經幫 BOSS 關好了！不過…」 - the
# owner had asked about the microphone, and the rewrite claimed it done (2026-11-05). A
# rewrite may not say something is done, or name a thing as handled, that the draft did
# not.
_DONE_RE = re.compile(r"(?:已經|已)(?:幫|為|替)?[^。！？，,]{0,10}?(?:好了|完成|關好|開好|設好|關掉|關閉|"
                      r"打開|開啟|設定好|處理好|搞定|刪掉|送出|發出|存好|排好|記好|做好|裝好|寄出)|搞定了|完成了|好了！")


def _claims_more_done(draft: str, reply: str) -> bool:
    return bool(_DONE_RE.search(reply)) and not _DONE_RE.search(draft)


def adds_what_was_not_there(source: str, reply: str) -> bool:
    """A number, or an English / file name, in a rewording that its source does not hold.

    The one check for every place a model rewords a result 小言 already has (a fixed reply,
    the end of a background job): what was not there may not appear. (The third layer of
    the dictation tool Umless does the same to its own clean-up, 2026-11-12.)"""
    if any(d not in source for d in _DIGITS_RE.findall(reply)):
        return True
    low = source.lower()
    return any(w.lower() not in low for w in _LATIN_RE.findall(reply))


def _facts_kept(draft: str, reply: str) -> bool:
    """Every fact in the draft survives, and nothing numeric was invented."""
    if not reply or "草稿" in reply:
        return False
    if _claims_more_done(draft, reply):
        return False
    draft_digits = _DIGITS_RE.findall(draft)
    reply_digits = _DIGITS_RE.findall(reply)
    if any(d not in reply for d in draft_digits):
        return False
    if any(d not in draft for d in reply_digits) or adds_what_was_not_there(draft, reply):
        return False
    if any(f"「{q}」" not in reply for q in _QUOTED_RE.findall(draft)):
        return False
    low = reply.lower()
    if any(w.lower() not in low for w in _LATIN_RE.findall(draft)):
        return False
    return len(reply) <= len(draft) * 1.6 + 40


def _says_a_feeling(text: str) -> bool:
    try:
        from app.agent import aside

        return bool(aside.feeling(text or ""))
    except Exception:  # noqa: BLE001 - no reading: the fixed reply as it is
        return False


def should_rephrase(envelope: dict) -> bool:
    """A short fixed reply that no model wrote, and nothing waiting on the owner."""
    if not isinstance(envelope, dict) or envelope.get("confirmation"):
        return False
    meta = envelope.get("meta") or {}
    if meta.get("naturalized") or meta.get("tool_loop") is True:
        return False
    if int((envelope.get("metrics") or {}).get("llm_rounds") or 0) > 0:
        return False
    if envelope.get("article") or envelope.get("content_card"):
        return False
    text = str(envelope.get("friendly_message") or "")
    if not text.strip() or len(text) > MAX_DRAFT_CHARS:
        return False
    # A list of files or results is read, not chatted: it stays as it is.
    return len(_LIST_LINE_RE.findall(text)) < 3


def _default_call(system: str, user: str) -> Optional[str]:
    from app.agent import model_router
    from app.agent.providers import base as _base
    from app.agent.providers.select import build_provider_for
    from app.providers import provider_config

    name = provider_config.active_provider()
    prov, _err = build_provider_for(name)
    if prov is None:
        return None
    prov.model = model_router.light_model(name)
    _base.bind_request(timeout_s=TIMEOUT_S)
    try:
        resp = prov.generate(prov.build_initial_messages(system, user, history=[]), tools=[])
        return (resp.text or "").strip() or None
    finally:
        _base.clear_request()


def rephrase(draft: str, user_text: str = "", *, title: str = "",
             call: Optional[Callable[[str, str], Optional[str]]] = None) -> str:
    """The draft in 小言's words, or the draft itself when that cannot be done safely."""
    if not draft.strip():
        return draft
    system = _SYSTEM
    if title:
        from app.agent import persona

        system += "\n" + persona.address_directive(title)
    user = (f"使用者剛剛說：{user_text}\n\n" if user_text else "") + f"草稿：{draft}"
    from app.agent import aside

    felt = aside.feeling(user_text)
    if felt == "down":
        user += "\n\n（他提到自己現在狀態不太好，開頭先接住這份感受。）"
    elif felt == "up":
        user += "\n\n（他心情很好，可以替他高興半句。）"
    fn = call or _default_call
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        reply = pool.submit(fn, system, user).result(timeout=TIMEOUT_S + 0.5)
    except Exception:  # noqa: BLE001 - timeout, no key, network: the draft stands
        reply = None
    finally:
        pool.shutdown(wait=False)
    reply = (reply or "").strip()
    # A whole reply wrapped in one pair of quotes is the model quoting itself.
    if reply[:1] + reply[-1:] in ("「」", '""') and reply.count(reply[0]) == 1:
        reply = reply[1:-1].strip()
    return reply if _facts_kept(draft, reply) else draft


def enabled() -> bool:
    """On unless XIAOYAN_NATURAL_REPLIES=0 (the offline test suite sets it: a scripted
    provider there must not have its replies consumed by a rewrite)."""
    import os

    return os.environ.get("XIAOYAN_NATURAL_REPLIES", "1").strip() not in ("0", "false", "off")


def naturalize(envelope: dict, *, call: Optional[Callable[[str, str], Optional[str]]] = None) -> None:
    """Rewrite a fixed reply in place; marks it so it is never rewritten twice.

    Only when the owner said how they feel (owner, 2026-11-07, choosing speed: a fixed
    reply had waited ~1.3 s for its rewrite - calculation 1391 ms, time 1577 ms, against
    50-105 ms for the work itself). The rewrite stays where it adds something: meeting
    「我好累」 before the answer."""
    if not (call or enabled()) or not should_rephrase(envelope):
        return
    if call is None and not _says_a_feeling(TURN_MESSAGE.get()):
        return
    from app.agent import persona

    text = str(envelope.get("friendly_message") or "")
    prefix = persona.current_address_prefix()
    body = text[len(prefix):] if prefix and text.startswith(prefix) else text
    title = prefix.rstrip("，, ") if prefix else ""
    new = rephrase(body, TURN_MESSAGE.get(), title=title, call=call)
    meta = envelope.setdefault("meta", {})
    meta["naturalized"] = True
    if new != body:
        envelope["friendly_message"] = new
        meta["naturalized_from"] = "fixed_reply"
