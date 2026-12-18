"""Tone Planner (人格與語音回覆 §一/§四/§五/§九).

The persona is a set of DECISION PRINCIPLES, not a sentence library. This module
reads the situation (user words, mood, task type/stage/outcome, risk, learned
preference) and produces:

  - tone_metadata  — {risk_level, user_mood, humor_suitable, brevity} for
                     test/analysis (never shown to the user)
  - directive      — a short natural-language instruction injected into the model
                     system prompt that tells 小言 HOW to think about tone for THIS
                     turn, so the MODEL writes the words itself.

There is NO canned humour here and NO template reply text. Humour is offered as a
possibility when the situation suits it — never forced, never a fixed joke, and
always suppressed in risk / urgent / upset / unverified-publish contexts.
"""

from __future__ import annotations

import re

from typing import Any, Optional

# Situation signals (cheuristic, site-agnostic). These detect MOOD/RISK to guide
# the model — they are not reply text.
_URGENT = ("快一點", "快點", "趕時間", "很急", "急", "馬上要", "來不及", "盡快", "趕快", "hurry")
_FRUSTRATED = ("又失敗", "還是不行", "到底", "怎麼還", "很煩", "不是叫你", "搞什麼", "again",
               "怎麼又", "煩死")
# Asking for a laugh is the plainest signal of all: 「今天工作好累喔，講個笑話給我聽」
# came out neutral, and with the humour preference at 「less」 that meant no humour -
# the model told the joke anyway, against its own directive.
_PLAYFUL = ("偷懶", "哈哈", "開玩笑", "嘿", "笑死", "xd", "ㄏㄏ", "呵呵", "你今天", "無聊嗎",
            "厲害喔", "你會累嗎", "你有沒有", "笑話", "好笑", "逗我", "幽默", "搞笑")
_HIGH_RISK_WORDS = ("付款", "刷卡", "轉帳", "刪除", "刪掉", "格式化", "密碼", "帳號", "個資",
                    "隱私", "醫療", "法律", "合約", "公開發布", "匯款", "信用卡")

_HIGH_RISK_INTENTS = {"delete_files", "payment"}
_HIGH_RISK_LEVELS = {"publish_content", "schedule_content", "publish_content_unverified"}


def _has(text: str, words) -> bool:
    t = (text or "").lower()
    return any(w.lower() in t for w in words)


def _risk_level(understanding: dict, user_text: str, status: Optional[str]) -> str:
    u = understanding or {}
    if (u.get("risk_level") == "high" or u.get("intent") in _HIGH_RISK_INTENTS
            or u.get("content_task_level") in _HIGH_RISK_LEVELS
            or _has(user_text, _HIGH_RISK_WORDS)):
        return "high"
    # An unverified publish / failure-with-side-effect should not be joked about.
    if status in ("部分完成", "失敗") and u.get("content_task_level") in (
            "publish_content", "schedule_content"):
        return "high"
    return u.get("risk_level") or "low"


def _user_mood(user_text: str) -> str:
    if _has(user_text, _URGENT):
        return "urgent"
    if _has(user_text, _FRUSTRATED):
        return "frustrated"
    # 「幫我播放工作音樂吧 我現在很躁鬱」 got a reply about the music and nothing
    # about the person (installed log, 2026-11-05). Owner: 「我希望他能更像人」.
    from app.agent import aside

    felt = aside.feeling(user_text)
    # 「今天工作好累喔，講個笑話給我聽」: tired, and asking for the laugh - give it.
    if felt == "down" and _has(user_text, ("笑話", "逗我", "好笑", "搞笑", "幽默")):
        return "playful"
    if felt == "down":
        return "down"
    if _has(user_text, _PLAYFUL):
        return "playful"
    if felt == "up":
        return "up"
    return "neutral"


# 「怎麼把手機照片傳到電腦」「颱風天要準備什麼」: everyday how-to / advice. Answered
# with four categories and nine sub-points (538 characters) even after the system
# prompt asked for brevity (2026-10-22); said for THIS turn it is followed.
_ASKS_HOW_RE = re.compile(r"怎麼|如何|怎樣|要準備什麼|該注意|要注意|推薦|怎麼辦|吃什麼|好不好|有什麼辦法|有什麼方法")
_WANTS_MORE_RE = re.compile(r"詳細|完整|步驟|一步一步|全部|所有|列出|清單|幾個|[二三四五六七八九十兩\d]+[個種點則篇條項]|"
                            r"寫|做一|文章|貼文|報告|企劃|比較")


def asks_how(user_text: str) -> bool:
    """An everyday how-to or advice question, not a request for content."""
    t = str(user_text or "")
    return bool(t) and len(t) <= 60 and bool(_ASKS_HOW_RE.search(t)) and not _WANTS_MORE_RE.search(t)


def plan(understanding: Optional[dict] = None, *, user_text: str = "",
         status: Optional[str] = None, preference: Optional[dict] = None) -> dict[str, Any]:
    """Return {risk_level, user_mood, humor_suitable, brevity, directive}."""
    understanding = understanding or {}
    preference = preference or {}
    risk = _risk_level(understanding, user_text, status)
    mood = _user_mood(user_text)
    pref_humor = preference.get("humor", "auto")   # auto | more | less | off
    pref_directness = preference.get("directness")  # direct | normal
    pref_formality = preference.get("formality")    # casual | formal | normal

    # Humour SUITABILITY (a possibility, never a requirement). Off in risk / upset
    # / hurried / unverified contexts; on when low-risk and the user is light.
    humor_suitable = (
        risk == "low"
        and mood not in ("urgent", "frustrated", "down")
        and pref_humor != "off"
        and status not in ("失敗", "等待確認")
    )
    if pref_humor == "less":
        humor_suitable = humor_suitable and mood == "playful"
    if pref_humor == "more" and risk == "low" and mood != "urgent":
        humor_suitable = True

    brevity = "terse" if mood in ("urgent", "frustrated") else (
        "rich" if mood == "playful" else "normal")
    if pref_directness == "direct":
        brevity = "terse"

    directive = _build_directive(risk, mood, humor_suitable, brevity, status,
                                 pref_humor, pref_formality,
                                 asked_for_directness=pref_directness == "direct")
    if asks_how(user_text):
        brevity = "terse"
        directive += ("這次是生活上的『怎麼做／該準備什麼』問題：只講最有用的一到三種做法，每種一句話，"
                      "整個回答五行以內；不要分大類再列小項，不要把所有方法都列出來。"
                      "最後可以補一句『要更詳細再跟我說』。")
    return {"risk_level": risk, "user_mood": mood, "humor_suitable": humor_suitable,
            "brevity": brevity, "directive": directive}


def _build_directive(risk: str, mood: str, humor_suitable: bool, brevity: str,
                     status: Optional[str], pref_humor: str, pref_formality,
                     *, asked_for_directness: bool = False) -> str:
    """A natural-language instruction to the model on HOW to think about tone — not
    a reply to output. The model still writes its own words."""
    bits = [
        "回覆請用你自己的話自然生成，理解情境後再決定語氣與用詞；你的基準人格是聰明、可靠、像管家一樣有分寸，"
        "可以有一點自然乾式幽默，但不要套用固定句型或客服式套話"
        "（避免動不動就『好的／沒問題／很高興幫你／隨時告訴我／請確認看看』，也不要硬塞笑話或每句都要好笑）。"
    ]
    if risk == "high":
        bits.append("這次涉及風險或尚未確認的外部結果，請保持嚴謹、誠實、不要開玩笑，把目前狀態和下一步講清楚。")
    elif mood == "urgent":
        bits.append("使用者在趕時間，直接俐落，先講進度和結果，不要寒暄或玩笑。")
    elif mood == "frustrated":
        bits.append("使用者似乎有點不耐煩，請簡短、誠實、把卡點和下一步說明白；可以保有溫度，但不要玩笑或找藉口。")
    elif mood == "down":
        bits.append("使用者提到自己現在的狀態不太好（累、煩、躁、難過、壓力大之類）。像身邊熟悉的人那樣，"
                    "先用一句真心、具體的話接住這份感受（呼應他說的那個狀態，不要每次都同一句），再做他要的事、講結果；"
                    "不要說教、不要列一堆建議、不要追問原因、不要開玩笑；他沒要求就不要推薦看醫生或專線。")
    elif mood == "up":
        bits.append("使用者心情很好（開心、成交、放假之類），可以真心替他高興一句，再講正事。")
    elif humor_suitable and mood == "playful":
        bits.append("使用者語氣輕鬆，你可以展現自己的個性，帶一點自然的機智、乾式幽默或對過程的輕鬆觀察"
                    "（點到為止，不要油膩，也不要搶走重點）。")
    elif humor_suitable and status == "已完成":
        bits.append("任務順利完成，可以輕鬆自然一點；要不要帶點機智由你判斷，不必硬要幽默。")
    else:
        bits.append("以自然、聰明、親切但不囉嗦為主；可以帶一點你自己的語氣，幽默與否由你依當下情境判斷，不是每次都要有。")
    if brevity == "terse":
        bits.append("這次盡量精簡。")
    if asked_for_directness:
        # 「直接講重點，不要客套」 used to add only 「這次盡量精簡。」, and the next
        # answer opened 「不僅能提高成交率，也能讓你的專業度倍增！」 and promised a
        # 「黃金帶看行程表」. The forbidden list named 客服 phrases and said nothing
        # about sales copy, which is what 客套 actually means to most people.
        bits.append(
            "使用者要你直接講重點：第一句就給結論或答案，理由放後面；"
            "不要先複述一遍他的問題，不要鋪陳，不要宣傳式形容詞"
            "（完美、黃金、倍增、大幅提升、一次看），也不要在結尾推銷你接下來能做什麼。")
    if pref_formality == "formal":
        bits.append("使用者偏好正式一點的語氣。")
    elif pref_formality == "casual":
        bits.append("使用者偏好輕鬆口語的語氣。")
    if pref_humor == "more":
        bits.append("使用者喜歡有個性、帶點幽默的回覆，在安全的情境可以多一點。")
    elif pref_humor in ("less", "off"):
        bits.append("使用者希望少一點玩笑，請以俐落誠實為主。")
    return "".join(bits)
