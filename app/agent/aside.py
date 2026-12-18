"""Parts of a sentence that are said around a request, not asked: how the speaker
feels, a sigh, thanks, what they are busy with.

「幫我播放工作音樂吧 我現在很躁鬱」 searched YouTube for the whole sentence, and
「我現在很躁鬱，幫我播放工作音樂」 was read as two requests, so no quick route took it
(installed log, 2026-11-05). People put their mood before the request, after it, with
a space, a comma or nothing between. One judgment for every route: a clause that asks
for nothing and is about the speaker is an aside.
"""

from __future__ import annotations

import re

# How someone feels or what state they are in.
_FEELING = (
    r"躁鬱|躁|(?<!麻)煩|累(?!積|計|犯|贅|加)|疲憊|疲倦|難過|傷心|心情|壓力|焦慮|無聊|睡不著|失眠|開心|高興|"
    r"生氣|火大|不爽|崩潰|emo|悶|鬱悶|憂鬱|低落|沮喪|緊張|想哭|厭世|頭痛|頭好痛|孤單|寂寞|"
    r"放空|心累|好忙|很忙|超忙|爆炸|抓狂|受不了|好餓|好睏|想睡|好冷|好熱"
)
_FEELING_RE = re.compile(_FEELING, re.I)
# Something the speaker is busy with (a reason, not a job for 小言).
_BUSY_RE = re.compile(
    r"^(?:我|我現在|我今天|我等一下|我正在|我在)?(?:要|得|正在|在|準備)?"
    r"(?:讀書|念書|唸書|工作|上班|加班|趕報告|趕稿|寫作業|寫報告|做報告|睡覺|運動|開車|煮飯|做家事|"
    r"打掃|專心|休息|午休|放鬆)(?:中|了|啦|喔|一下)?$")
# Sighs, thanks and fillers said on their own.
_FILLER_RE = re.compile(
    r"^(?:唉+|哎+|唉唷|哎呀|欸+|嗯+|喔+|哦+|嘿+|哈+|呼+|好|好的|好啊|對|對啊|ok|okay|好吧|好啦|好喔|那個|拜託|拜託你|"
    r"謝謝你?|謝啦|感謝|麻煩你了|麻煩了)$")
# A clause that asks for something. 放 is not 放鬆 / 放空 / 放假; 開 is not 開心.
_ASKS_RE = re.compile(
    r"幫|請|播|撥放|放(?!鬆|空|假|心|棄)|打開|開啟|開(?!心)|關掉|關(?!係)|查|找|搜|寫|做|"
    r"提醒|寄|傳|設定|記住|算|翻|整理|下載|安裝|刪|聽|看|來點|來首|來一|給我|告訴|唸|念(?!書)|"
    r"說(?:一|個|給)|叫|訂|買|改|換|切|停|暫停|繼續|嗎|呢|怎麼|如何|為什麼|為何|什麼|哪|幾|誰|(.)[不沒]\1|\?|？")


def is_aside(clause: str) -> bool:
    """True when the clause asks for nothing and is the speaker's mood, a sigh,
    thanks, or what they are busy with."""
    c = (clause or "").strip(" 　，,。.！!？?；;～~…、")
    if not c:
        return True
    from app.voice import wake_names

    if any(c.lower() == n.lower() for n in wake_names.variants()):
        return True
    if _FILLER_RE.match(c):
        return True
    if _BUSY_RE.match(c):
        return True
    if _FEELING_RE.search(c):
        # 「好煩，放點音樂」 vs 「我好煩」: only a clause with no request in it.
        bare = _FEELING_RE.sub("", c)
        return not _ASKS_RE.search(bare)
    return False


_DOWN_RE = re.compile(
    r"躁鬱|躁|(?<!麻)煩|累(?!積|計|犯|贅|加)|疲憊|疲倦|難過|傷心|心情(?:不好|很差|差|低落|很糟|爛)|壓力|焦慮|"
    r"無聊|睡不著|失眠|生氣|火大|不爽|崩潰|emo|悶|鬱悶|憂鬱|低落|沮喪|緊張|想哭|厭世|頭痛|頭好痛|"
    r"孤單|寂寞|心累|好忙|很忙|超忙|爆炸|抓狂|受不了|好餓|好睏|想睡|不舒服|生病|感冒", re.I)
_UP_RE = re.compile(r"開心|高興|好爽|太爽|興奮|心情(?:很好|不錯|好)|超棒|好棒|成交了|升職|加薪|放假了")


def feeling(text: str) -> str:
    """「down」 when the speaker says they feel low / tired / stressed, 「up」 when they
    are happy, else 「」. Only feelings said about themselves, not a request's topic
    (「幫我寫一篇開心的文章」 asks for a cheerful article)."""
    t = text or ""
    for part in clauses(t) or [t]:
        if _ASKS_RE.search(_FEELING_RE.sub("", part)) and not is_aside(part):
            # A clause that asks for something: its feeling words describe the job.
            continue
        if _DOWN_RE.search(part):
            return "down"
        if _UP_RE.search(part):
            return "up"
    return ""


_SPLIT_RE = re.compile(r"[，,。！!；;～~…]+|(?<=[一-鿿])[ \t　]+(?=[一-鿿])|[ \t　]{2,}")


def clauses(text: str) -> list[str]:
    return [p.strip() for p in _SPLIT_RE.split(text or "") if p.strip()]


def without_asides(text: str) -> str:
    """The sentence with its aside clauses left out (joined with 「，」). Returns the
    text unchanged when nothing is an aside, or when everything would be."""
    parts = clauses(text)
    kept = [p for p in parts if not is_aside(p)]
    if not kept or len(kept) == len(parts):
        return text
    return "，".join(kept)
