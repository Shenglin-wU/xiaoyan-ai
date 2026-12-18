"""空泛請求偵測 — 「幫我」「幫個忙」「在嗎」這種【沒有具體任務內容】的話。

問題:使用者只說「幫我」時,沒有動作對象,若丟進 agent loop,模型可能【自己亂猜一個動作】
(例如直接打開 YouTube)。正確行為是【先問清楚要幫什麼】,而不是亂做。

純、可測、site-agnostic。router 在進 loop 之前本地攔下、回一句澄清問句(不走 LLM、不做任何動作)。
帶了實際任務的句子(幫我查天氣 / 幫我寫信)一律放行給正常流程。
"""
from __future__ import annotations

import re

# 求助語 + 客套 + 代名詞 + 語助詞:把這些拿掉後若沒剩下實際內容 → 空泛的「幫我」。
# 注意:純招呼語(你好/嗨/在嗎)【不】算空泛——那些交給正常流程(LLM 會正常回招呼,不會亂做動作),
# 這裡只攔「幫我」這種【有求助意圖但沒說要幫什麼】的話,避免 loop 亂猜一個動作。
_STRIP = ("幫我", "幫忙", "幫個忙", "幫一下", "幫", "請", "麻煩", "拜託", "你", "我", "一下",
          "一點", "個", "忙", "喔", "哦", "啊", "吧", "呢", "嗎", "嘛", "好", "可以", "能不能",
          "能", "要", "想")


# 光一個動詞、沒有受詞,同樣沒說要對什麼做事。這類話不帶「幫」,原本整個漏掉:
# 單獨一個「查」會被丟進 loop,而 loop 為了不空手而歸,竟從舊脈絡湊出一個
# 不相干的答案(實測 40 秒、回了上一個任務的路線查詢)。這正是本模組要擋的
# 「模型自己亂猜一個動作」。「停/取消」不在此列——那是中斷指令,更早就處理掉了。
_BARE_ACTION_VERBS = frozenset({
    "查", "找", "開", "關", "寫", "做", "播", "傳", "送", "刪", "改", "看",
    "選", "訂", "算", "整理", "處理", "搜尋", "打開", "關掉",
})


# Only WHEN, with nothing about WHAT. 「今天」 typed on its own started the morning
# briefing - weather, calendar, headlines, a page of text - with no question first
# (owner, 2026-10-15: 「他出很多東西 沒有問我」). After a recent turn the same word
# is a follow-up (「明天台北天氣」 then 「今天呢」) and the router lets it through.
_BARE_TIME_WORDS = frozenset({
    "今天", "明天", "昨天", "後天", "前天", "現在", "今晚", "今早", "明早", "明晚",
    "等一下", "晚點", "待會", "這週", "下週", "上週", "週末", "這個月", "下個月",
    "今年", "明年", "早上", "下午", "晚上", "中午",
})
_TIME_FILLER = ("的", "呢", "嗎", "啊", "喔", "哦", "耶", "呀", "啦")


def bare_time_word(message: str) -> str:
    """The time word when that is ALL the message says (「今天」「今天呢？」); else ""."""
    body = re.sub(r"[\s\W_]+", "", message or "")
    for word in _TIME_FILLER:
        if body.endswith(word) and body[: -len(word)] in _BARE_TIME_WORDS:
            body = body[: -len(word)]
            break
    return body if body in _BARE_TIME_WORDS else ""


# A message sent before it was finished (owner, 2026-10-15: 「使用者沒打完誤送出去
# 小言要會判斷 要會回問」): Enter pressed mid-sentence, or speech cut off. Only the
# endings that cannot close a Chinese request are read here; anything subtler is left
# to the model, whose prompt says to ask when a message looks unfinished.
_OPEN_PUNCT = ("，", ",", "、", "：", ":", "「", "『", "（", "(", "；", ";")
_JOINING_WORDS = ("把", "給", "跟", "與", "從", "讓", "將",
                  "關於", "如果", "因為", "所以", "但是", "可是", "然後", "還有", "而且",
                  "或是", "或者", "比如", "例如", "像是", "以及", "並且", "順便")
_REQUEST_LEAD_INS = ("我想要", "我需要", "可以幫我", "能不能幫我", "能不能", "麻煩你",
                     "請你", "幫我", "我想", "我要")
_ACTS = ("幫我", "請", "把", "查", "找", "打開", "開", "寫", "做", "整理", "寄", "傳", "播",
         "放", "存", "改", "刪", "搜尋", "下載", "上傳", "提醒", "排", "算")
_CLOSED_ENDINGS = ("好的", "是的", "對的", "真的", "我想想", "想一想", "我要走了")
# 「幫我寫一封」: a count and its measure word with the thing itself missing.
_COUNT_WITHOUT_NOUN = re.compile(
    # Not after 第 and not 這 / 那: 「開第一篇」「打開最新那則」 point at a listed item.
    # 幾 asks how many (「告訴我找到幾個」) - a whole question, not a missing noun.
    # 「不要上次那一首」 points back too (the owner's request, replayed 2026-10-21).
    r"(?<![第那這])(?:一|兩|二|三|每)(?:封|個|份|張|篇|首|支|部|段|則|間|件|條|本|台|位|杯|碗|頁|組)$")
# 「是誰唱的」「在哪裡拍的」「是真的還是假的」: a question ending on 的 is whole.
_ASKS_WORD_RE = re.compile(r"誰|哪|什麼|怎麼|怎樣|幾|是不是|還是|為什麼|多少")
# 「一首輕快的」「一張可愛的」: the measure word stands for the thing, nothing is missing.
_COUNTED_RE = re.compile(r"(?:一|兩|二|三|幾|這|那)(?:封|個|份|張|篇|首|支|部|段|則|間|件|條|本|台|位|杯|碗|頁|組|種|款)")


# Speech cut mid-clause (installed log, 2026-11-10): 「你剛剛查的實價登錄幫我做成」 lost
# its 「PPT」 and ran a 90-second query nobody asked for; 「…的實價登錄，我只」 lost
# 「要電梯大樓」. A verb that turns something INTO something needs what it becomes, and
# a subject with 只 / 也 / 還 still needs its verb.
_CUT_MID_CLAUSE_RE = re.compile(
    r"(?:做|存|改|換|變|翻|轉|整理|寫|弄|排|翻譯)成$"
    r"|(?:我們?|你|他|她)(?:只要?|只想|只有|也|還|都|才|又)$")


def unfinished(message: str) -> str:
    """The message as typed when it stops where a request cannot end; else ""."""
    m = (message or "").strip()
    if not m or len(m) > 60:
        return ""
    if not _stripped_body(m):
        return ""                                  # only 「幫我」-type words: the generic question fits
    if m.endswith(_OPEN_PUNCT):
        return m.rstrip("".join(_OPEN_PUNCT)).strip() or m
    if m.endswith(("？", "?", "。", "！", "!", "…", "...", "~", "～")):
        return ""                                  # it was closed on purpose
    if any(m.endswith(e) for e in _CLOSED_ENDINGS):
        return ""
    if len(m) >= 2 and m.endswith(_JOINING_WORDS):
        return m
    if m.endswith(_REQUEST_LEAD_INS) and m not in ("我要", "我想") or m in ("我想要", "我需要"):
        return m
    if _COUNT_WITHOUT_NOUN.search(m) and any(a in m for a in _ACTS) and not _object_said_first(m):
        return m
    if len(m) >= 6 and _CUT_MID_CLAUSE_RE.search(m):
        return m                                   # 「…幫我做成」「…實價登錄，我只」
    if (m.endswith("的") and len(m) >= 4 and any(a in m for a in _ACTS)
            and not _ASKS_WORD_RE.search(m) and not _COUNTED_RE.search(m)
            and "是" not in m and not _afterthought(m) and not _POINTED_DE_RE.search(m)):
        return m                                   # 「幫我把桌面的」「查台北的」
    return ""


# 「…金額用公式加總上面的」: 的 after a word that points at something already there is a
# whole noun (the ones above), not a sentence cut off before its noun.
_POINTED_DE_RE = re.compile(r"(?<![把將給])(?:上面|下面|前面|後面|裡面|上方|下方|剛剛|剛才|這些|那些|全部|所有|其他|"
                            r"之前|以上|以下|旁邊|最後|最新|原本|原來)的$")
_AFTERTHOUGHT_RE = re.compile(r"^(.*\S)[\s，,、]+(\S{1,6}的)$")
# 「幫我查民生路附近的實價登錄，我只要電梯大樓的」 (2026-11-11): a last clause that says
# which kind is wanted - 我只要…的 / 要近捷運的 / 不要太舊的 - is whole, however long.
_KIND_WANTED_RE = re.compile(
    r"^(.*\S)[\s，,、]+((?:我們?)?(?:只|就|都|也|還|先)?(?:不想要|想要|需要|不要|要|想找|想看|喜歡|偏好)"
    # ...followed by the kind itself, not by another thing to do: 「要記得附上昨天的」 and
    # 「我想要知道明天台北的」 still lack their noun (review, 2026-11-11).
    r"(?!記得|知道|了解|確認|附)"
    r"[^\s，,、]{1,14}的)$")


def _afterthought(m: str) -> bool:
    """「幫我打開YOUTUBE 我想聽歌 流行的」: a short 「…的」 said after a request that was
    already whole is what kind of thing, not a sentence cut off (installed log,
    2026-10-19: it was asked 「你好像還沒打完？」). The request before it must be
    finished itself and name something to act on."""
    found = _AFTERTHOUGHT_RE.match(m) or _KIND_WANTED_RE.match(m)
    if not found:
        return False
    before = found.group(1).strip()
    return _real_len(before) >= 3 and not unfinished(before) and any(a in before for a in _ACTS)


def _object_said_first(m: str) -> bool:
    """「報價單幫我寫一份」: the thing is named before the request, the count refers to it."""
    first = min((m.find(a) for a in ("幫我", "請你", "請", "麻煩") if a in m), default=-1)
    return first >= 2 and bool(re.search(r"[\u4e00-\u9fff]{2,}", m[:first]))


def _real_len(s: str) -> int:
    return len(re.sub(r"[\s\W_]+", "", s or ""))


def _stripped_body(message: str) -> str:
    body = message or ""
    for w in _STRIP:
        body = body.replace(w, "")
    return re.sub(r"[\s\W_]+", "", body)


def is_bare_action_verb(message: str) -> bool:
    """A lone verb with no object — 「開」「查」「播」.

    Separate from `is_vague` because the router may still be able to resolve one:
    with a candidate list on screen, 「開」 means open the item we just listed.
    Without that context it is a guess waiting to happen.
    """
    return _stripped_body((message or "").strip()) in _BARE_ACTION_VERBS


def is_vague(message: str) -> bool:
    """只說『幫我 / 幫個忙 / 幫忙』或光一個動詞這種有意圖但沒具體內容的話 → True;
    帶了實際任務、或只是招呼語 → False(交給正常流程)。"""
    m = (message or "").strip()
    if not m:
        return False                      # 空字串由別處處理
    body = _stripped_body(m)
    if body in _BARE_ACTION_VERBS:
        return True                       # 「查」「開」「幫我寫」→ 沒有受詞
    if bare_time_word(m):
        return True                       # 「今天」→ 只說了什麼時候,沒說要做什麼
    if unfinished(m):
        return True                       # 「幫我把桌面的」→ 話還沒說完就送出
    if "幫" not in m and "help" not in m.lower():
        return False                      # 不是求助語(含招呼語)→ 交給正常流程
    # 拿掉求助/客套/語助後,剩下的實際內容太短(<2 個字)→ 空泛的「幫我」
    return _real_len(body) < 2


# Asked in the verb the user used: 「幫我訂一下」 was answered with the same generic
# 「你想要我幫你做什麼呢？」 as a bare 「幫我」, when it already said what KIND of thing.
_VERB_QUESTIONS = (
    ("訂", "要訂什麼？餐廳、車票、住宿，還是別的？跟我說哪一個、什麼時間。"),
    ("改", "要改哪一個？剛剛的文件、一個檔案，還是一段文字？"),
    (("寄", "傳", "送"), "要把什麼傳給誰？跟我說是哪個檔案或內容，還有對方是誰。"),
    ("買", "要買什麼？跟我說東西和大概的預算。"),
    ("約", "要約誰、什麼時候？"),
    ("刪", "要刪哪一個？跟我說檔名或位置，刪之前我會再跟你確認。"),
    ("算", "要算什麼？把數字或算式給我。"),
    ("播", "要播什麼？歌名、影片或頻道都可以。"),
)


_ASKED_TO_FINISH_RE = re.compile(r"^你好像還沒打完？「(.+?)」後面要接什麼")
_ASKED_ABOUT_TIME_RE = re.compile(r"^(\S{1,6})要我幫你做什麼？")


def continue_unfinished(history: list, message: str) -> str:
    """After 「你好像還沒打完？「幫我打開YOUTUBE 我想聽歌」後面要接什麼」, the answer
    「流行的歌」 is the rest of that sentence: the two are one request. Read alone, the
    answer had no verb, the turn was not a play, and YouTube's results were opened and
    left (installed log, 2026-10-19). Same after 「今天要我幫你做什麼？」. "" when the last
    reply asked neither, or the owner typed the whole request again."""
    turns = [h for h in (history or []) if isinstance(h, dict)]
    text = (message or "").strip()
    if not turns or not text or len(text) > 60:
        return ""
    last = turns[-1]
    if str(last.get("role")) != "assistant":
        return ""
    said = str(last.get("content") or "").strip()
    asked = _ASKED_TO_FINISH_RE.match(said) or _ASKED_ABOUT_TIME_RE.match(said)
    if not asked:
        return ""
    start = asked.group(1).strip()
    if _stripped_body(start) and _stripped_body(start) in _stripped_body(text):
        return ""                                  # typed again in full
    return f"{start} {text}"


def clarify_reply(message: str = "") -> str:
    from app.agent import understanding

    m = message or ""
    cut = unfinished(m)
    if cut:
        return f"你好像還沒打完？「{cut}」後面要接什麼，跟我說完我再開始。"
    when = bare_time_word(m)
    if when:
        return (f"{when}要我幫你做什麼？例如看{when}的行程、天氣，"
                f"或是幫你整理{when}的重點，跟我說一聲就好。")
    for verbs, question in _VERB_QUESTIONS:
        if any(v in m for v in (verbs if isinstance(verbs, tuple) else (verbs,))):
            return question
    if any(v in m for v in understanding._BARE_VERBS):
        return understanding._object_question(m)
    return ("你想要我幫你做什麼呢？說得具體一點我就能開始——"
            "例如「幫我查明天台北的天氣」「幫我寫一封請假信」「幫我把桌面的圖片整理好」。")
