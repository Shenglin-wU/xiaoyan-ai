"""Fast deterministic handlers for clear, low-risk local tasks.

These are intentionally narrow. They only run when the user's wording maps to a
single obvious local tool, so the router can avoid an LLM round without adding a
second planner or browser runtime.
"""

from __future__ import annotations

import re
import time
from contextvars import ContextVar
import os
from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus

from app.agent import progress
from app.agent import local_file_intent
from app.tools import registry
from app.voice import transcript_filter

_ACTIVE_METRICS: ContextVar[object | None] = ContextVar(
    "direct_local_active_metrics", default=None
)

# Screenshot wording has ONE definition, in image_assets — the module that also
# has to tell a screen capture apart from a drawing request. A second list here
# disagreed with it: it missed 截個圖, so the classifier sent that turn to this
# owner and this owner did not recognise it, and it matched 截圖 inside
# 「把這張截圖去背」, capturing a fresh screen instead of editing the picture.
_TIME_RE = re.compile(
    r"^(?:請問|幫我看|看一下|告訴我|請告訴我)?\s*"
    r"(?:台灣)?\s*(?:現在)?(?:的)?(?:幾點|幾點了|時間|現在時間)\s*[。.!！?？]?$")
# People ask for the date and the weekday in one breath: 「今天幾號星期幾」 matched
# neither alone, fell to the model, and the reply was 「明天是 9 月 26 日星期六」 plus a
# list of weekend exhibitions.
_DATE_WORD = r"(?:日期|幾月幾日|幾月幾號|幾號|幾日|星期幾|禮拜幾|週幾)"
_DATE_RE = re.compile(
    r"^(?:請問|幫我看|看一下|告訴我|請告訴我)?\s*"
    r"(?:今天|今日|現在)?(?:是|的)?" + _DATE_WORD
    + r"(?:\s*[,，、]?\s*(?:是)?" + _DATE_WORD + r")*"
    r"\s*(?:啊|呢|呀|啦)?\s*[。.!！?？]?$")
# 「今天農曆幾號」 took four web searches (11 s); 「中秋節是哪天」 / 「距離過年還有幾天」
# the same. They are dates, answered from lunar_calendar's table.
_LUNAR_RE = re.compile(
    r"^(?:請問|告訴我|幫我看|看一下)?\s*(?P<when>今天|今日|明天|後天|昨天)?\s*(?:是)?\s*"
    r"(?:農曆|陰曆|舊曆)\s*(?:是)?\s*(?:幾月幾號|幾月幾日|幾月|幾號|幾日|日期|哪一天|多少|什麼日子)"
    r"\s*(?:啊|呢|呀)?\s*[。.!！?？]?$")
_FESTIVAL_NAMES = r"春節|過年|新年|除夕|元宵|端午|七夕|中元|中秋|重陽"
_FESTIVAL_RE = re.compile(
    r"^(?:請問|告訴我)?\s*(?P<year>今年|明年)?\s*(?:的)?\s*(?P<name>" + _FESTIVAL_NAMES + r")\s*(?:節)?\s*"
    r"(?:是|在)?\s*(?:哪天|哪一天|幾號|幾月幾號|幾月幾日|什麼時候|何時)\s*(?:啊|呢|呀)?\s*[。.!！?？]?$")
_FESTIVAL_COUNTDOWN_RE = re.compile(
    r"^(?:請問)?\s*(?:距離|離)\s*(?P<name>" + _FESTIVAL_NAMES + r")\s*(?:節)?\s*"
    r"(?:還有|剩)\s*(?:幾天|多少天|多久)\s*(?:啊|呢|呀)?\s*[。.!！?？]?$")
_DAY_OFFSET = {"今天": 0, "今日": 0, "明天": 1, "後天": 2, "昨天": -1}
# 「下下週三是幾號」 was answered 10/21 from the model's own arithmetic (it was 10/14);
# 「距離 12/31 還有幾天」 took four rounds. Calendar arithmetic is local.
_WHICH_DAY_RE = re.compile(
    r"^(?:請問)?\s*(?P<x>[^？?，,。]{1,14}?)\s*(?:是)?\s*(?:幾月幾號|幾月幾日|幾號|幾日|星期幾|禮拜幾|週幾|哪一天|哪天)"
    r"\s*(?:啊|呢|呀)?\s*[。.!！?？]?$")
_DAYS_UNTIL_RE = re.compile(
    r"^(?:請問)?\s*(?:距離|離|到)\s*(?P<x>[^？?，,。]{1,14}?)\s*(?:還有|還剩|剩)\s*(?:幾天|多少天)"
    r"\s*(?:啊|呢|呀)?\s*[。.!！?？]?$")
_LEFT_IN_RE = re.compile(r"^(?:請問)?\s*(?P<span>這個月|本月|今年)\s*(?:還)?\s*剩(?:下)?\s*(?:幾天|多少天)"
                         r"\s*(?:啊|呢|呀)?\s*[。.!！?？]?$")


def _calendar_answer(message: str) -> dict | None:
    import calendar
    from datetime import date as _date, datetime as _dt, timedelta as _td, timezone as _tz

    from app.agent import one_off_time

    text = (message or "").strip()
    today = _date.today()
    left = _LEFT_IN_RE.search(text)
    if left:
        if left.group("span") == "今年":
            end = _date(today.year, 12, 31)
        else:
            end = _date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])
        after = (end - today).days
        what = "今年" if left.group("span") == "今年" else f"這個月（{today.month} 月）"
        return _date_envelope(f"{what}今天之後還有 {after} 天（含今天是 {after + 1} 天）。",
                              "direct_calendar")
    m = _DAYS_UNTIL_RE.search(text) or _WHICH_DAY_RE.search(text)
    if not m:
        return None
    phrase = m.group("x").strip()
    if phrase in ("今天", "今日", "現在"):
        return None              # the plain date answer below says it best
    now = _dt.now(_tz(_td(hours=8)))
    from app.agent import calendar_facts

    fixed = calendar_facts.fixed_holiday(phrase, today)
    if fixed is not None:
        day, words = _dt(fixed.year, fixed.month, fixed.day), phrase
    else:
        day, words = one_off_time._day_start(phrase, now)
    # The whole phrase has to be the date: 「報告是幾號交」 is not a calendar question.
    if day is None or phrase.replace(" ", "") != words.replace(" ", ""):
        return None
    when = day.date()
    weekday = "一二三四五六日"[when.weekday()]
    diff = (when - today).days
    if m.re is _DAYS_UNTIL_RE:
        if diff < 0:
            tail = f"已經過了 {-diff} 天"
        else:
            tail = "就是今天" if diff == 0 else f"還有 {diff} 天"
        return _date_envelope(f"{phrase}是 {when:%Y/%m/%d}（星期{weekday}），{tail}。", "direct_calendar")
    rel = {0: "今天", 1: "明天", -1: "昨天"}.get(diff)
    rel = rel or (f"{diff} 天後" if diff > 0 else f"{-diff} 天前")
    return _date_envelope(f"{phrase}是 {when:%Y/%m/%d}，星期{weekday}（{rel}）。", "direct_calendar")


def _lunar_answer(message: str) -> dict | None:
    from datetime import date as _date, timedelta as _td

    from app.agent import lunar_calendar

    text = (message or "").strip()
    today = _date.today()
    m = _LUNAR_RE.search(text)
    if m:
        offset = _DAY_OFFSET.get(m.group("when") or "今天", 0)
        day = today + _td(days=offset)
        said = lunar_calendar.describe(day)
        if not said:
            return None
        label = {0: "今天", 1: "明天", 2: "後天", -1: "昨天"}[offset]
        return _date_envelope(f"{label}（{day:%m/%d}）是{said}。", "direct_lunar_date")
    m = _FESTIVAL_RE.search(text) or _FESTIVAL_COUNTDOWN_RE.search(text)
    if not m:
        return None
    name = {"過年": "春節", "新年": "春節"}.get(m.group("name"), m.group("name"))
    year_word = m.groupdict().get("year") or ""
    if year_word:
        lunar_now = lunar_calendar.to_lunar(today)
        when = (lunar_calendar.festival(name, lunar_now[0] + (1 if year_word == "明年" else 0))
                if lunar_now else None)
    else:
        when = lunar_calendar.next_festival(name, today)
    if when is None:
        return None
    days = (when - today).days
    label = name if name in ("除夕", "春節") else name + "節"
    weekday = "一二三四五六日"[when.weekday()]
    if days == 0:
        tail = "，就是今天"
    elif days > 0:
        tail = f"，還有 {days} 天"
    else:
        tail = f"，已經過了 {-days} 天"
    text_out = f"{label}是 {when:%Y/%m/%d}（星期{weekday}）{tail}。"
    if not year_word and days > 0:
        # Asked the day after 中秋, the next one is a year away; the one just past is
        # probably the one meant, so it is said too.
        lunar_now = lunar_calendar.to_lunar(today)
        just_past = lunar_calendar.festival(name, lunar_now[0]) if lunar_now else None
        if just_past is not None and 0 < (today - just_past).days <= 7:
            ago = (today - just_past).days
            said = {1: "昨天", 2: "前天"}.get(ago, f"{ago} 天前")
            text_out = f"今年的{label}是{said}（{just_past:%m/%d}）；下一次" + text_out
    return _date_envelope(text_out, "direct_lunar_date")


def _date_envelope(text: str, reason: str) -> dict:
    return {
        "status": progress.DONE,
        "friendly_message": _done(text),
        "steps": [],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": reason, "tool_loop": False},
    }


# 系統 alone is any system: 「Windows 系統更新狀態」 answered with 小言's own health.
_XIAOYAN_STATUS_RE = re.compile(
    r"(?:小言|你的?系統|你的?服務|小言的?服務|對話球).{0,12}(?:目前)?(?:狀態|健康|正常|有沒有問題|是否正常|檢查)"
    r"|(?:目前)?(?:狀態|健康).{0,8}(?:小言|你的?系統|你的?服務|對話球)",
    re.I,
)
_OPEN_RE = re.compile(r"(?:幫我|請|麻煩)?\s*(?:打開|開啟|開一下|開網站|開網頁|open)\s*(.+)", re.I)
_OPEN_PATH_RE = re.compile(
    r"(?:幫我|請|麻煩)?\s*(?:打開|開啟|開一下|open)\s*(?:這個|此|那個)?\s*(?:檔案|文件|資料夾|路徑)?\s*"
    r"(?P<path>(?:[A-Za-z]:[\\/][^。!！?？\n\r]+|\\\\[^。!！?？\n\r]+|%USERPROFILE%[\\/][^。!！?？\n\r]+|~[\\/][^。!！?？\n\r]+))",
    re.I,
)
_OPEN_COMMON_FOLDER_RE = re.compile(
    r"^(?:幫我|請|麻煩)?\s*(?:打開|開啟|開一下|open)\s*"
    # 「打開我的下載資料夾」 was looked for as a folder named 「我的下載」 (Jarvis benchmark,
    # 2026-11-15): 我的 / 電腦的 / 電腦裡的 before an everyday folder is how people say it.
    r"(?:我的|我電腦的|電腦的|電腦裡的|我電腦裡的)?\s*"
    r"(?P<folder>下載|下載資料夾|桌面|桌面資料夾|文件|文件資料夾|圖片|圖片資料夾|照片|相片|影片|影片資料夾)"
    r"\s*[。.!！?？]?$",
    re.I,
)
_OPEN_NAMED_LOCAL_ITEM_RE = re.compile(
    r"^(?:幫我|請|麻煩)?\s*(?:打開|開啟|開一下|open)\s*"
    r"(?P<loc>桌面資料夾|桌面|下載資料夾|下載|文件資料夾|文件|圖片資料夾|圖片|影片資料夾|影片|照片|相片)"
    r"(?:裡面|裡|中的|中|的)?\s*(?P<name>[^。.!！?？\n\r]{2,120})\s*[。.!！?？]?$",
    re.I,
)
_OPEN_ANY_LOCAL_ITEM_RE = re.compile(
    r"^(?:幫我|請|麻煩)?\s*(?:打開|開啟|開一下|open)\s*"
    r"(?P<scope>電腦(?:裡|內|中的)?|我的電腦(?:裡|內)?|本機(?:裡|內)?|檔案|文件|資料夾)?\s*"
    r"(?P<name>[^。.!！?？\n\r]{2,120})\s*[。.!！?？]?$",
    re.I,
)
_NON_LOCAL_OPEN_CUE_RE = re.compile(
    r"(?:facebook|fb|instagram|ig|threads|youtube|yt|gmail|google|chrome|"
    r"chatgpt|claude|canva|notion|messenger|臉書|優兔|油管|官網|網站|網頁|網址)"
    r"|(?:去|並且?|然後|再)?\s*(?:學習|分析|研究|歸納|參考|閱讀|查看|比較|整理|"
    r"寫|製作|生成|發文|發布|搜尋|播放|登入)",
    re.I,
)
_OPEN_FILE_MANAGER_RE = re.compile(
    r"^(?:幫我|請|麻煩)?\s*(?:打開|開啟|開一下|open)\s*"
    r"(?:(?:我的|這台)?(?:電腦|筆電|本機)(?:裡|內|中的|裡面|內部)?(?:的)?\s*)?"
    r"(?:檔案總管|檔案管理|資料夾|檔案|文件)\s*[。.!！?？]?$",
    re.I,
)
_LIST_REFERENCE_LIKE_RE = re.compile(
    r"(?:剛剛|上一輪|上面|最新|第一|第二|第三|第\s*[0-9一二兩三四五六七八九十]+)"
    r"\s*(?:個|項|則|筆|篇|條|新聞|報導|結果|連結)?",
    re.I,
)
_SEARCH_RE = re.compile(
    r"^(?:幫我|請|麻煩)?\s*(?:用\s*)?(?:chrome|google|谷歌|估狗)?\s*"
    r"(?:搜尋|搜|google\s+search|search)\s+(.{2,80})$",
    re.I,
)
_FIND_RE = re.compile(
    r"^(?:幫我|請|麻煩)?\s*(?:找一下|找找|找尋|尋找|找)\s*(.{2,80})$",
    re.I,
)
_ANSWER_RESEARCH_RE = re.compile(
    r"(?:列出|整理|摘要|內容|告訴我|我想知道|報告|分析|比較|新聞.{0,10}(?:\d+|十).{0,4}則)",
    re.I,
)
_ENVIRONMENT_APPS_RE = re.compile(
    r"(?:(?:我的|這台)?(?:電腦|筆電).{0,16}(?:有哪些|有什麼|安裝了哪些|裝了哪些)"
    r".{0,10}(?:軟體|程式|應用程式|app)|"
    r"(?:列出|查看|檢查).{0,10}(?:已安裝|可用).{0,10}(?:軟體|程式|應用程式))",
    re.I,
)
_OPEN_WINDOWS_RE = re.compile(
    r"(?:(?:目前|現在)?(?:開著|開啟中|執行中).{0,8}(?:哪些|什麼)?"
    r"(?:程式|軟體|視窗)|(?:有哪些|有什麼).{0,8}(?:程式|軟體|視窗)"
    r".{0,8}(?:開著|開啟中|執行中))",
    re.I,
)
_ACTIVE_WINDOW_RE = re.compile(
    r"(?:(?:我)?(?:現在|目前).{0,6}(?:在哪個|哪一個|什麼)(?:視窗|程式)|"
    r"(?:目前|現在)?(?:前景|最上層)(?:視窗|程式).{0,6}(?:是什麼|是哪個|哪一個))",
    re.I,
)
_BROWSER_TABS_RE = re.compile(
    r"(?:(?:目前|現在)?(?:瀏覽器|chrome|edge).{0,12}"
    r"(?:有哪些|有什麼|開著哪些|開啟哪些|哪幾個|什麼)(?:分頁|頁面|網站)|"
    r"(?:目前|現在)?(?:有哪些|有什麼|哪幾個|什麼)(?:瀏覽器)?(?:分頁|頁面|網站)"
    r".{0,10}(?:開著|開啟中)|"
    r"(?:我)?(?:現在|目前).{0,8}(?:瀏覽器|chrome|edge).{0,6}"
    r"(?:在哪一頁|在哪個頁面|是什麼頁面|開什麼頁面))",
    re.I,
)
# 「我在新聞看到油價要漲」 is something the owner saw, not a question about the screen.
_READ_SCREEN_RE = re.compile(
    r"(?:(?:你|小言)?(?:現在|目前)?.{0,8}(?:看得到什麼|看到什麼|看到了什麼|看得到嗎|看到嗎|畫面上有什麼)|"
    r"(?:幫我|請|麻煩)?(?:讀|看|辨識|理解|描述|摘要).{0,8}(?:目前|現在)?(?:畫面|螢幕|視窗)|"
    r"(?:目前|現在)?(?:畫面|螢幕|視窗).{0,8}(?:在講什麼|有什麼|是什麼|內容))",
    re.I,
)
# LINE as a word (not 「deadline」「online」), 賴 as the app (not 「賴清德」).
_LINE_APP = r"(?:(?<![A-Za-z])LINE(?![A-Za-z])|賴(?=[上裡的]?(?:有沒有|是否|訊息|消息|對話|聊天|最新|未讀|裡|$)))"
_LINE_READ_RE = re.compile(
    r"(?:(?:幫我|請|麻煩)?(?:讀|看|查看|檢查|摘要).{0,8}" + _LINE_APP + r".{0,8}(?:訊息|消息|對話|聊天|內容)|"
    r"(?:幫我|請|麻煩)?(?:讀|看|查看|檢查|摘要)\s*" + _LINE_APP + r"\s*|"
    + _LINE_APP + r".{0,8}(?:有沒有|是否有|最新|未讀|訊息|消息))",
    re.I,
)
_LINE_REPLY_RE = re.compile(
    r"(?:LINE|line|賴).{0,18}(?:回覆|回復|回|傳|發|輸入).{0,12}(?:說|內容是|內容為|[:：])\s*(.{1,300})",
    re.I,
)
_LINE_REPLY_SHORTHAND_RE = re.compile(
    r"(?:(?:幫我|請|麻煩)?\s*)?"
    r"(?:回覆|回復|回|傳|發|輸入|傳訊息到|發訊息到)\s*"
    r"(?:LINE|line|賴)\s*(?:(?:說|內容是|內容為)\s*[:：]?|[:：])\s*(.{1,300})",
    re.I,
)
# A single ambiguous character is not a command. 「幫我寫一封開發信給屋主，簡短有禮，說
# 我手上有客戶…」 opened LINE and hunted for a contact called 「信給屋主，簡短有禮，」,
# because the 發 inside 開發信 matched the send verb and 說 supplied the content. Asking
# for a letter is not asking to message anyone, and this one actually touched the
# machine. Same rule this project already applies to 停 (停水 / 停車 are ordinary
# words): an ambiguous single character needs command shape.
#
# So: without the word LINE in the sentence, only an unmistakable send verb counts.
# 「回覆王先生說…」 is one. 「寫一封開發信給屋主」 is not.
_LINE_REPLY_TO_CONTACT_RE = re.compile(
    r"(?:(?:LINE|line|賴)\s*(?:回覆|回復|回|傳|發|輸入|傳訊息給|發訊息給)"
    r"|(?:回覆|回復|傳訊息給|發訊息給|傳訊給|發訊給|傳簡訊給))\s*"
    r"(?P<contact>[^：:\n\r]{1,40}?)\s*"
    r"(?:LINE|line|賴)?\s*(?:說|內容是|內容為|[:：])\s*(?P<content>.{1,300})",
    re.I,
)
# Anchored to the start of the message for the same reason. Every part before the
# verb was optional, so a bare 發 anywhere with a 說 within ten characters was a
# reply to the open chat — 「幫我寫一份出發通知，說明天七點集合」 included. A reply to the
# current chat is a command that STARTS with the reply, not a syllable inside a noun.
_CURRENT_CHAT_REPLY_RE = re.compile(
    r"^\s*(?:幫我|請|麻煩|我要|要)?\s*"
    r"(?:"
    # a chat is named, so even an ambiguous verb is unmistakable here
    r"(?:(?:目前|現在|當前|這個|這位|已選|選好的)\s*)*"
    r"(?:聊天室|對話|聊天|他|她|對方)\s*(?:回覆|回復|回|傳|發|輸入)"
    # or the verb itself can only mean replying
    r"|(?:回覆|回復|回他|回她|回)"
    r")"
    r".{0,10}(?:說|內容是|內容為|[:：])\s*(.{1,300})",
    re.I,
)
_LINE_CURRENT_CHAT_RE = re.compile(r"(?:目前|現在|當前|這個|這位|已選|選好的).{0,8}(?:聊天室|對話|聊天|LINE|line)", re.I)
_LINE_REPLY_INTENT_RE = re.compile(
    r"(?:幫我|請|麻煩)?\s*(?:回覆|回復|回|傳|發|輸入).{0,10}" + _LINE_APP + r".{0,8}(?:訊息|消息|對話|聊天)?"
    r"|" + _LINE_APP + r".{0,8}(?:回覆|回復|回|傳|發|輸入).{0,8}(?:訊息|消息|對話|聊天)?",
    re.I,
)
# 「好」 is how people answer 「要送出嗎？」: it went past this route and the message stayed in
# the box (live test, 2026-11-09).
_LINE_SEND_CONFIRM_RE = re.compile(r"^(?:確定)?(?:送出|傳送|發送|送出LINE|傳出去|送出去|enter|按enter"
                                   r"|好|好的|好啊|好喔|可以|ok|確認|對|沒問題|傳吧|送吧|發吧|送出吧|傳出去吧)[。.!！?？]?$", re.I)
_LINE_CANCEL_RE = re.compile(r"^(?:取消|不要送|先不要|不要發|不要傳|清掉|不要|不用|算了|先別|別傳|別送)[。.!！?？]?$", re.I)



def _line_answer(text: str) -> str:
    """"yes" / "no" / "" to 「要送出嗎？」: this question's own words (送出 / 傳吧 / 別傳…),
    then the shared reader (confirmation_resolver.short_answer) - 「不用了」 and 「好，取消」
    were neither here, so the question was dropped and the words went to the model."""
    if _LINE_CANCEL_RE.search(text):
        return "no"
    if _LINE_SEND_CONFIRM_RE.search(text):
        return "yes"
    from app.agent import confirmation_resolver

    # With this question's own verbs, so 「好的，送出」 is a yes - and only these: the shared
    # reader no longer takes another action's verb (「刪掉」「繼續」「這個」) for one.
    return confirmation_resolver.short_answer(
        text, yes=("送出", "傳送", "發送", "傳出去", "送出去", "傳", "送", "發"),
        no=("不要送", "不要發", "不要傳", "清掉", "別傳", "別送", "別發", "不送", "不傳", "不發"))


_LINE_PENDING: dict[str, dict] = {}
_LINE_UI_TEXT_EXACT = {
    "LINE", "line", "聊天", "好友", "主頁", "錢包", "VOOM", "設定", "搜尋",
    "通話", "加入好友", "貼圖", "Keep", "訊息輸入", "輸入訊息", "傳送",
    "送出", "表情貼", "表情符號", "圖片", "檔案", "關閉", "最小化", "最大化",
}
_LINE_UI_TEXT_RE = re.compile(
    r"^(?:未讀訊息|搜尋|輸入訊息|訊息輸入|傳送|送出|貼圖|表情|語音訊息|"
    r"附加檔案|圖片|照片|影片|檔案|通話|視訊通話|更多|選單|通知|已讀)$",
    re.I,
)

# The words are this route's own (「打開 X」); the addresses come from site_catalog.
from app.agent.site_catalog import URLS as _URL  # noqa: E402

_SITE_ALIASES = {
    "google": _URL["google"],
    "chrome": _URL["google"],
    "youtube": _URL["youtube"],
    "yt": _URL["youtube"],
    "gmail": _URL["gmail"],
    "line": _URL["line"],
    "facebook": _URL["facebook"],
    "fb": _URL["facebook"],
    "messenger": _URL["messenger"],
    "instagram": _URL["instagram"],
    "ig": _URL["instagram"],
    "threads": _URL["threads"],
    "x": _URL["x"],
    "twitter": _URL["x"],
    "chatgpt": _URL["chatgpt"],
    "claude": _URL["claude"],
    "canva": _URL["canva"],
    "notion": _URL["notion"],
    "google drive": _URL["drive"],
    "drive": _URL["drive"],
    "google calendar": _URL["calendar"],
    "calendar": _URL["calendar"],
    "google docs": _URL["docs"],
    "docs": _URL["docs"],
}

_ZH_SITE_ALIASES = {
    "小言官網": _URL["twfzai"],
    "官網": _URL["twfzai"],
    "會員中心": _URL["twfzai_member"],
    "會員頁": _URL["twfzai_member"],
    "下載頁": _URL["twfzai_download"],
    "小言下載": _URL["twfzai_download"],
    "谷歌": _URL["google"],
    "估狗": _URL["google"],
    "優兔": _URL["youtube"],
    "油管": _URL["youtube"],
    "臉書": _URL["facebook"],
    "即時通": _URL["messenger"],
    "雲端硬碟": _URL["drive"],
    "行事曆": _URL["calendar"],
    "文件": _URL["docs"],
    "聊天機器人": _URL["chatgpt"],
    "聊天GPT": _URL["chatgpt"],
    "克勞德": _URL["claude"],
    "畫圖工具": _URL["canva"],
}

_APP_ALIASES = {
    "line": "LINE",
    "line desktop": "LINE",
    "line app": "LINE",
    "chrome": "Chrome",
    "google chrome": "Chrome",
    "edge": "Microsoft Edge",
    "microsoft edge": "Microsoft Edge",
    "notepad": "記事本",
    "calc": "計算機",
    "calculator": "計算機",
    "explorer": "檔案總管",
    "file explorer": "檔案總管",
    "word": "Word",
    "microsoft word": "Word",
    "excel": "Excel",
    "microsoft excel": "Excel",
    "powerpoint": "PowerPoint",
    "ppt": "PowerPoint",
    "microsoft powerpoint": "PowerPoint",
    "onenote": "OneNote",
    "one note": "OneNote",
    "outlook": "Outlook",
    "teams": "Microsoft Teams",
    "microsoft teams": "Microsoft Teams",
    "zoom": "Zoom",
    "discord": "Discord",
    "telegram": "Telegram",
    "whatsapp": "WhatsApp",
    "vscode": "Visual Studio Code",
    "vs code": "Visual Studio Code",
    "visual studio code": "Visual Studio Code",
    "task manager": "工作管理員",
    "taskmgr": "工作管理員",
    "settings": "設定",
    "windows settings": "設定",
    "sound settings": "音效設定",
    "microphone settings": "麥克風設定",
    "bluetooth settings": "藍牙設定",
    "network settings": "網路設定",
    "downloads": "下載資料夾",
    "download folder": "下載資料夾",
    "desktop folder": "桌面資料夾",
    "documents": "文件資料夾",
    "pictures": "圖片資料夾",
}

_ZH_APP_ALIASES = {
    "記事本": "記事本",
    "小算盤": "計算機",
    "計算機": "計算機",
    "檔案總管": "檔案總管",
    "檔案管理": "檔案總管",
    "我的電腦": "檔案總管",
    "本機": "檔案總管",
    "資料夾": "檔案總管",
    "檔案": "檔案總管",
    "賴": "LINE",
    "賴訊": "LINE",
    "賴軟體": "LINE",
    "微軟edge": "Microsoft Edge",
    "邊緣瀏覽器": "Microsoft Edge",
    "瀏覽器": "Chrome",
    "谷歌瀏覽器": "Chrome",
    "估狗瀏覽器": "Chrome",
    "文字檔": "記事本",
    "備忘錄": "記事本",
    "word": "Word",
    "文書": "Word",
    "文書軟體": "Word",
    "文件軟體": "Word",
    "試算表": "Excel",
    "excel": "Excel",
    "表格": "Excel",
    "表格軟體": "Excel",
    "簡報": "PowerPoint",
    "簡報軟體": "PowerPoint",
    "ppt": "PowerPoint",
    "powerpoint": "PowerPoint",
    "筆記": "OneNote",
    "筆記軟體": "OneNote",
    "郵件": "Outlook",
    "信箱": "Outlook",
    "郵件軟體": "Outlook",
    "teams": "Microsoft Teams",
    "微軟teams": "Microsoft Teams",
    "團隊": "Microsoft Teams",
    "團隊軟體": "Microsoft Teams",
    "zoom": "Zoom",
    "視訊會議": "Zoom",
    "視訊會議軟體": "Zoom",
    "discord": "Discord",
    "dc": "Discord",
    "telegram": "Telegram",
    "tg": "Telegram",
    "whatsapp": "WhatsApp",
    "程式碼": "Visual Studio Code",
    "編輯器": "Visual Studio Code",
    "程式編輯器": "Visual Studio Code",
    "vs code": "Visual Studio Code",
    "vscode": "Visual Studio Code",
    "工作管理員": "工作管理員",
    "任務管理員": "工作管理員",
    "設定": "設定",
    "系統設定": "設定",
    "音效設定": "音效設定",
    "聲音設定": "音效設定",
    "麥克風設定": "麥克風設定",
    "藍牙設定": "藍牙設定",
    "網路設定": "網路設定",
    "顯示設定": "顯示設定",
    "控制台": "控制台",
}

_COMMON_FOLDER_PATHS = {
    "下載": "Downloads",
    "下載資料夾": "Downloads",
    "桌面": "Desktop",
    "桌面資料夾": "Desktop",
    "文件": "Documents",
    "文件資料夾": "Documents",
    "圖片": "Pictures",
    "圖片資料夾": "Pictures",
    "照片": "Pictures",
    "相片": "Pictures",
    "影片": "Videos",
    "影片資料夾": "Videos",
}

_COMMON_SEARCH_RELS = ("Desktop", "Downloads", "Documents", "Pictures", "Videos")


def _artifact_for_result(result, conversation_id: str) -> str:
    local_path = (result.data or {}).get("local_path")
    if not local_path:
        return (result.data or {}).get("artifact_id") or ""
    try:
        from app.artifacts import service as artifact_service

        art = artifact_service.register_existing(
            conversation_id or "task",
            str(Path(local_path)),
            name=Path(local_path).name,
            mime_type=(result.data or {}).get("mime_type") or "application/octet-stream",
            type="screenshot",
        )
        return art.artifact_id if art is not None else ""
    except Exception:  # noqa: BLE001 - artifact indexing must not hide the tool outcome
        return (result.data or {}).get("artifact_id") or ""


def _prefix() -> str:
    try:
        from app.agent import persona

        return persona.current_address_prefix()
    except Exception:  # noqa: BLE001
        return ""


def _done(text: str) -> str:
    return _prefix() + text


def _failed(action: str, detail: str = "") -> str:
    msg = f"{action}沒有成功"
    msg += f"：{detail}。" if detail and detail.strip("。") not in action else "。"
    return _prefix() + msg


def _weekday_zh(dt: datetime) -> str:
    return "一二三四五六日"[dt.weekday()]


def _time_or_date(message: str) -> dict | None:
    text = (message or "").strip()
    now = datetime.now()
    if _TIME_RE.search(text):
        friendly = _done(f"現在是 {now:%H:%M}。")
        return {
            "status": progress.DONE,
            "friendly_message": friendly,
            "steps": [],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_time", "tool_loop": False},
        }
    lunar = _lunar_answer(text)
    if lunar is not None:
        return lunar
    calendar_answer = _calendar_answer(text)
    if calendar_answer is not None:
        return calendar_answer
    if _DATE_RE.search(text):
        friendly = _done(f"今天是 {now:%Y/%m/%d}，星期{_weekday_zh(now)}。")
        return {
            "status": progress.DONE,
            "friendly_message": friendly,
            "steps": [],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_date", "tool_loop": False},
        }
    return None


def _xiaoyan_status() -> dict:
    try:
        from app.runtime import heartbeat, keepalive, lifecycle
        from app.voice import runtime as voice_runtime

        life = lifecycle.snapshot()
        hb = heartbeat.aggregate()
        keep = keepalive.status()
        voice = voice_runtime.status()
    except Exception as e:  # noqa: BLE001
        return {
            "status": progress.FAILED,
            "friendly_message": _failed("讀取小言狀態", f"{type(e).__name__}"),
            "steps": [],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_xiaoyan_status_failed", "tool_loop": False},
        }

    subsystems = hb.get("subsystems") or []
    unhealthy = [
        str(s.get("name") or "unknown")
        for s in subsystems
        if isinstance(s, dict) and s.get("healthy") is not True
        and str(s.get("name") or "") != "mobile_gateway"
    ]
    service_state = str(life.get("state") or "unknown")
    accepting = bool(life.get("accepting_new_tasks", True))
    keepalive_ok = (
        bool(keep.get("running"))
        and not keep.get("last_error")
        and (keep.get("last_success_age_s") is None or float(keep.get("last_success_age_s") or 9999) < 120)
    )
    voice_label = str(voice.get("label") or voice.get("state") or "unknown")
    voice_reply = bool(((voice.get("settings") or {}).get("voice_reply", True)))

    if not unhealthy and keepalive_ok and accepting:
        summary = "小言目前正常，背景服務、核心迴圈與 keepalive 都在運作。"
    else:
        issues = []
        if unhealthy:
            issues.append("需要注意：" + "、".join(unhealthy))
        if not keepalive_ok:
            issues.append("keepalive 需要檢查")
        if not accepting:
            issues.append("目前暫停接收新任務")
        summary = "小言目前可讀取狀態；" + "；".join(issues) + "。"

    speech = "語音回覆已開啟" if voice_reply else "語音回覆已關閉"
    friendly = _done(
        f"{summary}目前狀態是 {service_state}，語音狀態是 {voice_label}，{speech}。"
        "如果要完整紀錄，請說「幫我產生小言診斷包」。"
    )
    return {
        "status": progress.DONE,
        "friendly_message": friendly,
        "steps": [],
        "confirmation": None,
        "context_update": {},
        "meta": {
            "reason": "direct_xiaoyan_status",
            "tool_loop": False,
            "service_state": service_state,
            "unhealthy_subsystems": unhealthy[:6],
            "keepalive_ok": keepalive_ok,
            "voice_reply": voice_reply,
        },
    }


def _wants_screen_capture(message: str) -> bool:
    """A screen capture, and not an edit of a picture that already exists."""
    from app.agent import image_assets

    text = message or ""
    if image_assets.wants_image_edit(text):
        return False
    # 「截圖，然後存到文件資料夾，檔名 X」 was answered after the screenshot, the
    # rest dropped. A second step goes to the loop, which has both tools.
    return image_assets.is_screenshot_request(text) and not _SCREENSHOT_AND_MORE_RE.search(text or "")


_SCREENSHOT_AND_MORE_RE = re.compile(r"然後|接著|再把|存到|存成|檔名|傳給|寄給|貼到|放到")


def _screenshot(conversation_id: str) -> dict:
    result = registry.dispatch("desktop_screenshot", {})
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed("擷取螢幕畫面", result.error_message or "目前無法截圖"),
            "steps": [{"tool": "desktop_screenshot", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_screenshot_failed", "tool_loop": False},
        }
    aid = _artifact_for_result(result, conversation_id)
    return {
        "status": progress.DONE,
        "friendly_message": _done("截好了，圖在下面。"),
        "steps": [{"tool": "desktop_screenshot", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {"artifacts": [aid] if aid else []},
        "meta": {"reason": "direct_screenshot", "tool_loop": False},
    }


def _environment_apps() -> dict:
    result = registry.dispatch("computer_environment_snapshot", {
        "include_apps": True,
        "include_browser": False,
        "include_tabs": False,
        "app_limit": 120,
        "force_refresh": False,
    })
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed(
                "讀取可用軟體摘要", result.error_message or "目前無法取得安全摘要"
            ),
            "steps": [{"tool": "computer_environment_snapshot", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_environment_snapshot_failed", "tool_loop": False},
        }

    installed = (result.data or {}).get("installed_apps") or {}
    apps = installed.get("apps") or []
    names = []
    for row in apps:
        name = str((row or {}).get("name") or "").strip()
        if name and name not in names:
            names.append(name)
        if len(names) >= 12:
            break
    count = int(installed.get("count") or len(names))
    if names:
        detail = "，".join(names)
        friendly = _done(
            f"我目前辨識到 {count} 個可用程式，包含：{detail}。"
            "這份結果只讀取程式名稱摘要，沒有讀取檔案內容、密碼、Cookie 或瀏覽紀錄。"
        )
    else:
        friendly = _done(
            "我已完成安全檢查，但目前沒有取得可列出的程式名稱。"
            "我沒有讀取檔案內容、密碼、Cookie 或瀏覽紀錄。"
        )
    return {
        "status": progress.DONE,
        "friendly_message": friendly,
        "steps": [{"tool": "computer_environment_snapshot", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "direct_environment_snapshot", "tool_loop": False,
                 "app_count": count, "returned_names": len(names)},
    }


def _visible_windows() -> dict:
    result = registry.dispatch("desktop_list_windows", {"max_windows": 30})
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed(
                "讀取目前開啟的視窗", result.error_message or "目前無法取得視窗摘要"
            ),
            "steps": [{"tool": "desktop_list_windows", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_visible_windows_failed", "tool_loop": False},
        }
    data = result.data or {}
    windows = data.get("windows") or []
    visible_windows: list[dict] = []
    labels: list[str] = []
    for row in windows[:10]:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        process = str(row.get("process_name") or "").strip()
        if not title and not process:
            continue
        label = title or process
        if process and process.casefold() not in label.casefold():
            label = f"{label}（{process}）"
        labels.append(label)
        visible_windows.append({
            "title": title,
            "process_name": process,
            "window_handle": row.get("window_handle"),
        })
    friendly = result.summary or "已讀取目前開啟的視窗。"
    if labels:
        friendly = f"目前可見視窗包含：{'、'.join(labels)}。"
    return {
        "status": progress.DONE,
        "friendly_message": _done(friendly),
        "steps": [{"tool": "desktop_list_windows", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {"visible_windows": visible_windows},
        "meta": {"reason": "direct_visible_windows", "tool_loop": False,
                 "window_count": int(data.get("count") or 0),
                 "returned_windows": len(visible_windows)},
    }


def _active_window() -> dict:
    result = registry.dispatch("desktop_get_active_window", {})
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed(
                "讀取目前視窗", result.error_message or "目前無法確認前景視窗"
            ),
            "steps": [{"tool": "desktop_get_active_window", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_active_window_failed", "tool_loop": False},
        }
    data = result.data or {}
    title = str(data.get("title") or "").strip()
    process = str(data.get("process_name") or "").strip()
    if title:
        body = f"目前前景視窗是「{title}」"
        if process:
            body += f"（{process}）"
        body += "。"
    else:
        body = result.summary or "已確認目前的前景視窗。"
    return {
        "status": progress.DONE,
        "friendly_message": _done(body),
        "steps": [{"tool": "desktop_get_active_window", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {
            "active_window_title": title,
            "active_window_process": process,
            "active_window_handle": data.get("window_handle"),
            "active_window_observed_at": data.get("observed_at"),
        },
        "meta": {"reason": "direct_active_window", "tool_loop": False,
                 "process_name": process},
    }


def _read_screen() -> dict:
    result = registry.dispatch("desktop_snapshot", {"max_controls": 80})
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed(
                "讀取目前畫面", result.error_message or "目前無法讀取前景視窗的可見文字"
            ),
            "steps": [{"tool": "desktop_snapshot", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_read_screen_failed", "tool_loop": False},
        }

    data = result.data or {}
    window = data.get("window") or {}
    title = str(window.get("title") or "目前視窗").strip()
    process = str(window.get("process_name") or "").strip()
    source = str(data.get("source") or "").strip()
    elements = data.get("elements") or []
    names: list[str] = []
    for element in elements:
        name = str((element or {}).get("name") or "").strip()
        if not name or name in names:
            continue
        names.append(name)
        if len(names) >= 12:
            break
    sparse = len(names) < 3
    if names:
        visible = "、".join(names)
        body = f"我目前看到前景視窗「{title}」"
        if process:
            body += f"（{process}）"
        body += f"，可見文字包含：{visible}。"
        if sparse:
            body += "可見控制項偏少，這個畫面可能是自繪介面、圖片、影片或權限受限視窗。"
    else:
        body = f"我目前看到前景視窗「{title}」，但沒有讀到足夠的可見文字或可操作項目。"
        body += "這通常代表該畫面是圖片/影片、自繪介面，或目前只能用截圖/視覺辨識輔助。"
    friendly = _done(
        body + "這是 UIA/視窗控制項摘要，不是螢幕 OCR；我沒有讀取檔案內容、密碼、Cookie 或背景視窗。"
    )
    return {
        "status": progress.DONE,
        "friendly_message": friendly,
        "steps": [{"tool": "desktop_snapshot", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {
            "active_window_title": title,
            "active_window_process": process,
            "visible_screen_text": names,
            "snapshot_revision": data.get("revision"),
            "snapshot_source": source,
            "screen_snapshot_sparse": sparse,
        },
        "meta": {"reason": "direct_read_screen", "tool_loop": False,
                 "element_count": int(data.get("element_count") or len(elements)),
                 "returned_names": len(names),
                 "snapshot_source": source,
                 "sparse": sparse},
    }


def _snapshot_visible_names(result) -> tuple[dict, list[str], list[dict]]:
    data = result.data or {}
    elements = data.get("elements") or []
    names: list[str] = []
    for element in elements:
        name = str((element or {}).get("name") or "").strip()
        if not name or name in names:
            continue
        if len(name) > 120:
            name = name[:117] + "..."
        names.append(name)
        if len(names) >= 18:
            break
    return data, names, elements


def _filter_line_visible_messages(names: list[str]) -> list[str]:
    filtered: list[str] = []
    for name in names:
        clean = str(name or "").strip()
        if not clean:
            continue
        clean = re.sub(r"\s+", " ", clean)
        if clean in _LINE_UI_TEXT_EXACT or _LINE_UI_TEXT_RE.search(clean):
            continue
        if len(clean) <= 1:
            continue
        if clean not in filtered:
            filtered.append(clean)
    return filtered


def _summarize_line_visible_messages(line_names: list[str]) -> tuple[str, list[str]]:
    """Return a user-facing LINE summary and the safest message-like snippets.

    LINE desktop is an Electron-style app on many machines, so the snapshot often
    contains a mixed list of chat names, buttons, and visible message text. Keep
    the logic conservative: summarize only what is visible, never infer hidden
    history, and never claim unread counts unless the UI text explicitly says so.
    """
    if not line_names:
        return (
            "我已打開 LINE，但目前沒有讀到足夠的可見訊息。"
            "請先點進要查看的聊天室，再說一次「讀 LINE」。"
        ), []
    snippets = line_names[-8:]
    if len(snippets) == 1:
        body = snippets[0]
    else:
        body = "；".join(f"{i}. {text}" for i, text in enumerate(snippets, 1))
    summary = (
        f"我目前只能讀取 LINE 視窗上看得到的內容，最近可見文字是：{body}。"
        "我沒有讀取背景聊天紀錄、Cookie、密碼或 LINE 本機資料庫。"
    )
    return summary, snippets


def _active_window_is_line() -> bool:
    result = registry.dispatch("desktop_get_active_window", {})
    if not result.success:
        return False
    window = result.data or {}
    return _window_is_line(window)


def _window_is_line(window: dict) -> bool:
    title = str(window.get("title") or "").lower()
    process = str(window.get("process_name") or "").lower()
    return "line" in title or "line" in process


def _clean_line_contact(name: str) -> str:
    contact = (name or "").strip(" 　。.!！?？「」'\"")
    contact = re.sub(r"^(?:訊息|消息|簡訊)?(?:給|跟|對|向|給那個|給這個|到)\s*", "", contact).strip()
    contact = contact.rstrip("，,、 　")
    contact = re.sub(r"(?:的)?(?:LINE|line|賴|聊天室|對話|聊天)$", "", contact, flags=re.I).strip()
    return contact.strip(" 　。.!！?？「」'\"")


_NO_ACTIVE_PROBE = object()


def _open_line_then_snapshot(max_controls: int = 120, *, active_probe=_NO_ACTIVE_PROBE):
    if active_probe is _NO_ACTIVE_PROBE:
        try:
            active = registry.dispatch("desktop_get_active_window", {})
        except Exception:  # noqa: BLE001 - foreground probe is an optimization; fall back to opening LINE.
            active = None
    else:
        active = active_probe
    if active and active.success and _window_is_line(active.data or {}):
        snap = registry.dispatch("desktop_snapshot", {"max_controls": max_controls})
        return active, snap, "desktop_get_active_window"
    opened = registry.dispatch("desktop_open_app", {"app_name": "LINE"})
    if not opened.success:
        return opened, None, "desktop_open_app"
    snap = registry.dispatch("desktop_snapshot", {"max_controls": max_controls})
    return opened, snap, "desktop_open_app"


# Writing a message FOR LINE is writing: 「幫我寫一段跟主管請病假的 LINE 訊息」 (an
# example on the website) opened LINE and tried to read the chat (2026-10-18).
_DRAFTS_A_MESSAGE_RE = re.compile(r"寫|擬|草稿|起草|撰寫|想一?(?:段|則|句|個)|改寫|潤飾|翻成|翻譯")


def asks_to_read_line(message: str) -> bool:
    return bool(_LINE_READ_RE.search(message or "")) and not _DRAFTS_A_MESSAGE_RE.search(message or "")


def _read_line(message: str) -> dict | None:
    if not asks_to_read_line(message):
        return None
    opened, snap, line_ready_tool = _open_line_then_snapshot()
    if not opened.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed("開啟 LINE", opened.error_message or "目前無法開啟 LINE"),
            "steps": [{"tool": "desktop_open_app", "success": False,
                       "error_type": opened.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_line_read_failed", "tool_loop": False},
        }
    if snap is None or not snap.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed("讀取 LINE 視窗", (snap.error_message if snap else "") or "目前無法讀取 LINE 畫面"),
            "steps": [
                {"tool": line_ready_tool, "success": True, "verified": opened.verified},
                {"tool": "desktop_snapshot", "success": False,
                 "error_type": (snap.error_type if snap else "snapshot_missing")},
            ],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_line_read_failed", "tool_loop": False},
        }
    data, names, elements = _snapshot_visible_names(snap)
    window = data.get("window") or {}
    if not _window_is_line(window):
        return {
            "status": progress.NEEDS_USER_ATTENTION,
            "friendly_message": _done(
                "我已嘗試打開 LINE，但目前前景視窗不是 LINE。請把 LINE 切到前景後，再說一次「讀 LINE」。"
            ),
            "steps": [
                {"tool": line_ready_tool, "success": True, "verified": opened.verified},
                {"tool": "desktop_snapshot", "success": True, "verified": snap.verified,
                 "summary": snap.summary},
            ],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_line_read_window_not_line", "tool_loop": False},
        }
    line_names = _filter_line_visible_messages(names)
    line_summary, line_snippets = _summarize_line_visible_messages(line_names)
    friendly = _done(line_summary)
    return {
        "status": progress.DONE,
        "friendly_message": friendly,
        "steps": [
            {"tool": line_ready_tool, "success": True, "verified": opened.verified},
            {"tool": "desktop_snapshot", "success": True, "verified": snap.verified,
             "summary": snap.summary},
        ],
        "confirmation": None,
        "context_update": {
            "active_window_title": str(window.get("title") or ""),
            "line_visible_text": line_names,
            "line_visible_recent_messages": line_snippets,
            "line_raw_visible_text_count": len(names),
            "snapshot_revision": data.get("revision"),
        },
        "meta": {"reason": "direct_line_read", "tool_loop": False,
                 "element_count": int(data.get("element_count") or len(elements)),
                 "returned_names": len(line_names)},
    }


# Returned by a LINE route that cannot finish what it claimed: every fixed route steps
# aside and the model does it (it finds a named contact with LINE's own search box).
_TO_MODEL: dict = {"_to_model": True}


# How people name who gets a LINE message, beyond 「LINE 傳 X：」: 「用LINE跟媽媽說我晚點到」,
# 「在LINE上跟測試聯絡人說測試」, 「傳LINE給老婆：今天加班」, 「幫我LINE老婆說今天加班」, 「用LINE告訴
# 小明明天見」. Each read only 「LINE + a send verb」 and was answered 「請先點進聊天室」 with the
# person and the words right there in the sentence (2026-11-09). 賴 counts only after 用 / 在
# / 傳 / 發 - it is also a surname.
_LINE_NAMED = r"(?:(?<![A-Za-z])LINE(?![A-Za-z])|(?<=[用在傳發丟])賴)"
_LINE_SAY = r"\s*(?:說|講|[:：]|，\s*(?:內容是|內容為|說))\s*"
_LINE_WHO = r"(?P<contact>[^：:\n\r，,。？?！!]{1,20}?)"
_LINE_TELL_RES = (
    re.compile(_LINE_NAMED + r"\s*(?:上|裡)?\s*(?:跟|對|告訴|通知)\s*" + _LINE_WHO + _LINE_SAY
               + r"(?P<content>.{1,300})", re.I),
    re.compile(r"(?:傳|發|丟)\s*(?:個|一則|一封|一下)?\s*" + _LINE_NAMED + r"\s*(?:訊息|消息)?\s*(?:給|跟|到)\s*"
               + _LINE_WHO + _LINE_SAY + r"(?P<content>.{1,300})", re.I),
    re.compile(r"^(?:幫我|請|麻煩)?\s*" + _LINE_NAMED + r"\s*" + _LINE_WHO + _LINE_SAY
               + r"(?P<content>.{1,300})", re.I),
    re.compile(_LINE_NAMED + r"\s*(?:上|裡)?\s*告訴\s*" + r"(?P<contact>[^\s：:，,。]{1,8})\s+(?P<content>.{1,300})", re.I),
)
# 「LINE 上跟小明說了什麼」 asks what was said - a read, not a send.
_LINE_ASKS_WHAT_WAS_SAID_RE = re.compile(r"^\s*(?:了|過|的)|什麼|哪些|嗎\s*[？?]?\s*$|[？?]\s*$")
# A 「contact」 that is a word about the message: 「在 LINE 輸入回覆草稿，內容是…」 hunted for a
# chat called 「回覆草稿」.
_NOT_A_CONTACT_RE = re.compile(r"^(?:回覆|回復|回應|草稿|回覆草稿|訊息|消息|內容|文字|一段話|一句話)$")


# A message someone ELSE sent, told to 小言 - usually to ask whether it is a scam - is not a
# message to send. 「我兒子傳LINE說他換新號碼，要我先匯三萬給他朋友」 read as 「傳LINE 說…」:
# LINE was opened to send the scam text on (five-jobs benchmark, 2026-11-15).
_SOMEONE_SENT_RE = re.compile(
    r"(?:兒子|女兒|小孩|孩子|媽媽|爸爸|老媽|老爸|老婆|老公|太太|先生|朋友|同學|同事|客戶|主管|老闆|姊姊|哥哥|"
    r"弟弟|妹妹|親戚|阿姨|叔叔|舅舅|姑姑|有人|對方|陌生人|某人|一個人|網友|銀行|客服|警察|檢察官|他|她|它)"
    r"[^，,。！？!?\n]{0,6}?(?:用|在|透過)?\s*(?:傳|發|丟|回|寄)(?:了|來|過來)?\s*(?:個|一則|一封|一個)?\s*"
    r"(?:LINE|line|賴|訊息|簡訊|私訊|消息)", re.I)
_SENT_TO_ME_RE = re.compile(r"(?:傳|發|丟|寄)(?:了|來)?[^，,。\n]{0,10}(?:給我|跟我說|來說)")
_ASKS_IF_REAL_RE = re.compile(r"詐騙|是真的嗎|是不是真的|可信嗎|可以信|要不要匯|可以匯嗎|該不該匯|要我(?:先)?(?:匯|轉帳|付)")


def tells_of_a_message_received(message: str) -> bool:
    """The sentence tells of a message someone else sent the owner (or asks whether one is
    real): no LINE route may send anything for it - the model reads it."""
    text = message or ""
    if re.match(r"^\s*(?:幫我|請|麻煩|我要|要)", text) and not _ASKS_IF_REAL_RE.search(text):
        return False                     # 「幫我跟客戶傳LINE說…」 is a request
    return bool(_SOMEONE_SENT_RE.search(text) or _SENT_TO_ME_RE.search(text) or _ASKS_IF_REAL_RE.search(text))


def _line_said_to(message: str):
    """(contact, content) from the everyday ways of telling someone something on LINE."""
    for rx in _LINE_TELL_RES:
        m = rx.search(message or "")
        if not m:
            continue
        content = (m.group("content") or "").strip(" 　。：:")
        if not content or _LINE_ASKS_WHAT_WAS_SAID_RE.search(content):
            return None
        return _clean_line_contact(m.group("contact") or ""), content
    return None


def _line_reply(message: str, conversation_id: str) -> dict | None:
    contact = ""
    m = None
    used_current_chat_shorthand = False
    told = _line_said_to(message)
    if told and told[0] and told[0] not in {"他", "她", "對方", "這個", "這位"}:
        if _NOT_A_CONTACT_RE.match(told[0]):
            return _TO_MODEL
        return _line_prepare(told[0], told[1], conversation_id)
    # A named contact first: 「幫我用LINE傳訊息給測試聯絡人，內容是：…」 matched the no-contact
    # pattern, and the owner was told to click into the chat themselves (live test,
    # 2026-11-09).
    mc = _LINE_REPLY_TO_CONTACT_RE.search(message or "")
    if mc:
        contact = _clean_line_contact(mc.group("contact") or "")
        if contact and _NOT_A_CONTACT_RE.match(contact):
            return _TO_MODEL
        if contact and contact not in {"他", "她", "對方", "這個", "這位"}:
            m = mc
        else:
            contact = ""
    if not m:
        m = _LINE_REPLY_RE.search(message or "")
    if not m:
        m = _LINE_REPLY_SHORTHAND_RE.search(message or "")
        used_current_chat_shorthand = bool(m)
    if not m:
        m = _CURRENT_CHAT_REPLY_RE.search(message or "")
        used_current_chat_shorthand = bool(m)
    if not m:
        return None
    content = (m.group("content") if "content" in m.re.groupindex else m.group(1)).strip(" 　。：:")
    if not content:
        return None
    if contact:
        return _line_prepare(contact, content, conversation_id)
    if not contact and not used_current_chat_shorthand and not _LINE_CURRENT_CHAT_RE.search(message or ""):
        opened = registry.dispatch("desktop_open_app", {"app_name": "LINE"})
        steps = [{"tool": "desktop_open_app", "success": opened.success,
                  "verified": opened.verified, "error_type": opened.error_type}]
        return {
            "status": progress.NEEDS_USER_ATTENTION,
            "friendly_message": _done(
                "我已先幫您打開 LINE。請先點進要回覆的聊天室，"
                "再說「在目前 LINE 聊天室回覆：要傳的內容」。我不會自動猜聯絡人，避免傳錯人。"
            ),
            "steps": steps,
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_line_reply_needs_current_chat", "tool_loop": False},
        }

    _snap_data: dict = {}
    _visible_elements: list[dict] = []
    _line_context_summary = ""
    _line_context_snippets: list[str] = []
    steps: list[dict] = []
    active = _NO_ACTIVE_PROBE
    if not contact:
        try:
            active = registry.dispatch("desktop_get_active_window", {})
        except Exception:  # noqa: BLE001 - foreground probe is an optimization; fall back to the safe snapshot path.
            active = None
        if active and active.success and _window_is_line(active.data or {}):
            steps = [{"tool": "desktop_get_active_window", "success": True,
                      "verified": active.verified}]
    if not steps:
        opened, snap, line_ready_tool = _open_line_then_snapshot(active_probe=active)
        if not opened.success:
            return {
                "status": progress.FAILED,
                "friendly_message": _failed("開啟 LINE", opened.error_message or "目前無法開啟 LINE"),
                "steps": [{"tool": "desktop_open_app", "success": False,
                           "error_type": opened.error_type}],
                "confirmation": None,
                "context_update": {},
                "meta": {"reason": "direct_line_reply_failed", "tool_loop": False},
            }
        if snap is None or not snap.success:
            return {
                "status": progress.FAILED,
                "friendly_message": _failed("讀取 LINE 視窗", (snap.error_message if snap else "") or "目前無法確認 LINE 畫面"),
                "steps": [
                    {"tool": line_ready_tool, "success": True, "verified": opened.verified},
                    {"tool": "desktop_snapshot", "success": False,
                     "error_type": (snap.error_type if snap else "snapshot_missing")},
                ],
                "confirmation": None,
                "context_update": {},
                "meta": {"reason": "direct_line_reply_failed", "tool_loop": False},
            }
        snap_data = snap.data or {}
        if not _window_is_line(snap_data.get("window") or {}):
            return {
                "status": progress.NEEDS_USER_ATTENTION,
                "friendly_message": _done(
                    "我先停下來，因為目前前景視窗不是 LINE。請把要回覆的 LINE 聊天室切到前景後，再說一次回覆內容。"
                ),
                "steps": [
                    {"tool": line_ready_tool, "success": True, "verified": opened.verified},
                    {"tool": "desktop_snapshot", "success": True, "verified": snap.verified,
                     "summary": snap.summary},
                ],
                "confirmation": None,
                "context_update": {},
                "meta": {"reason": "direct_line_reply_window_not_line", "tool_loop": False},
            }
        _snap_data, _visible_names, _visible_elements = _snapshot_visible_names(snap)
        _line_context_names = _filter_line_visible_messages(_visible_names)
        _line_context_summary, _line_context_snippets = _summarize_line_visible_messages(_line_context_names)
        steps = [
            {"tool": line_ready_tool, "success": True, "verified": opened.verified},
            {"tool": "desktop_snapshot", "success": True, "verified": snap.verified,
             "summary": snap.summary},
        ]
    typed = registry.dispatch("desktop_type_text", {
        "text": content,
        "use_clipboard_paste": True,
    })
    if not typed.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed("輸入 LINE 回覆草稿", typed.error_message or "目前無法把文字放進 LINE 輸入框"),
            "steps": steps + [{"tool": "desktop_type_text", "success": False, "error_type": typed.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_line_reply_failed", "tool_loop": False},
        }
    _LINE_PENDING[conversation_id or "default"] = {
        "content_preview": content[:80],
        "contact": contact,
        "created_at": time.time(),
    }
    target_text = f"給 {contact} 的 " if contact else ""
    return {
        "status": progress.NEEDS_USER_ATTENTION,
        "friendly_message": _done(
            f"我已把{target_text}回覆內容放進目前 LINE 聊天室的輸入框，但還沒有送出。"
            "請先確認聊天室與內容都正確；如果要送出，請說「確定送出」。"
        ),
        "steps": steps + [{"tool": "desktop_type_text", "success": True, "verified": typed.verified,
                           "summary": typed.summary}],
        "confirmation": {"summary": "送出目前 LINE 輸入框內容", "risk": "high"},
        "context_update": {
            "pending_line_reply": True,
            "line_reply_preview": content[:80],
            "line_target_contact": contact,
            "line_visible_recent_messages": _line_context_snippets,
            "line_visible_summary": _line_context_summary,
        },
        "meta": {"reason": "direct_line_reply_drafted", "tool_loop": False,
                 "draft_verified": typed.verified},
    }


def _line_prepare(contact: str, content: str, conversation_id: str) -> dict:
    """A named friend: LINE's own search box finds the chat, it opens, the message goes into
    its box (read back) - no model rounds - and the owner is asked once before it is sent.
    The model had taken 12 steps for one message (live test, 2026-11-09)."""
    from app.desktop import line_app

    opened = registry.dispatch("desktop_open_app", {"app_name": "LINE"})
    steps = [{"tool": "desktop_open_app", "success": opened.success, "verified": opened.verified}]
    if not opened.success:
        return {"status": progress.FAILED,
                "friendly_message": _failed("開啟 LINE", opened.error_message or "目前無法開啟 LINE"),
                "steps": steps, "confirmation": None, "context_update": {},
                "meta": {"reason": "direct_line_reply_failed", "tool_loop": False}}
    try:
        found = line_app.open_chat(contact)
    except Exception as exc:  # noqa: BLE001 - accessibility unavailable: the model tries
        import logging
        logging.getLogger(__name__).info("line_app.open_chat failed: %s", exc)
        return _TO_MODEL
    if not found.get("ok"):
        reason = found.get("reason")
        if reason in ("ambiguous", "not_found"):
            said = (f"LINE 裡有不只一個「{contact}」，我不確定是哪一個。請先點進要傳的那個聊天室，再說一次內容。"
                    if reason == "ambiguous" else
                    f"LINE 裡找不到叫「{contact}」的聊天。名字要跟 LINE 上顯示的一樣，再跟我說一次就好。")
            return {"status": progress.NEEDS_USER_ATTENTION, "friendly_message": _done(said),
                    "steps": steps, "confirmation": None,
                    "context_update": {"pending_line_reply": False, "line_target_contact": contact},
                    "meta": {"reason": f"direct_line_reply_contact_{reason}", "tool_loop": False,
                             "contact": contact}}
        return _TO_MODEL
    handle = found["handle"]
    steps.append({"tool": "line_open_chat", "success": True, "verified": True})
    if not line_app.put_message(handle, content):
        return _TO_MODEL
    steps.append({"tool": "line_put_message", "success": True, "verified": True})
    _LINE_PENDING[conversation_id or "default"] = {
        "content_preview": content[:80], "content": content, "contact": contact,
        "handle": handle, "created_at": time.time()}
    return {
        "status": progress.NEEDS_USER_ATTENTION,
        "friendly_message": _done(f"要傳給「{contact}」的訊息已經放進聊天室了：「{content}」。"
                                  "要送出嗎？說「好」我就送出，說「不要」就不送。"),
        "steps": steps,
        "confirmation": {"summary": f"在「LINE」傳給「{contact}」：「{content[:60]}」", "risk": "medium"},
        "context_update": {"pending_line_reply": True, "line_reply_preview": content[:80],
                           "line_target_contact": contact},
        "meta": {"reason": "direct_line_reply_drafted", "tool_loop": False, "draft_verified": True},
    }


def _line_reply_intent_without_content(message: str) -> dict | None:
    """Catch clear LINE-reply intent before the LLM guesses a recipient/content."""
    if not _LINE_REPLY_INTENT_RE.search(message or ""):
        return None
    opened = registry.dispatch("desktop_open_app", {"app_name": "LINE"})
    steps = [{"tool": "desktop_open_app", "success": opened.success,
              "verified": opened.verified, "error_type": opened.error_type}]
    if not opened.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed("開啟 LINE", opened.error_message or "目前無法開啟 LINE"),
            "steps": steps,
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_line_reply_intent_failed", "tool_loop": False},
        }
    return {
        "status": progress.NEEDS_USER_ATTENTION,
        "friendly_message": _done(
            "LINE 開好了。請先點進要回覆的聊天室，"
            "再說「在目前 LINE 聊天室回覆：要傳的內容」。我不會自動猜聯絡人，避免傳錯人。"
        ),
        "steps": steps,
        "confirmation": None,
        "context_update": {"pending_line_reply": False},
        "meta": {"reason": "direct_line_reply_needs_content", "tool_loop": False},
    }


# A typed-in LINE reply waits for 「確定送出」, and the wait ends. It never did:
# created_at was written and never read, so 「確定送出」 three days later pressed
# Enter on whatever was left in the box.
LINE_PENDING_TTL_S = 10 * 60


def awaits_line_answer(conversation_id: str) -> bool:
    """A LINE message is waiting in its box for this conversation's yes or no."""
    return bool(_LINE_PENDING.get(conversation_id or "default"))


def _line_send_prepared(key: str, pending: dict) -> dict:
    """The owner said yes: Enter in that chat, then the chat is read - the box emptied and
    the message is there - before anything is called sent."""
    from app.desktop import line_app

    contact, content = pending.get("contact") or "", pending.get("content") or ""
    try:
        done = line_app.send(str(pending["handle"]), content)
    except Exception as exc:  # noqa: BLE001
        done = {"sent": False, "reason": f"error:{type(exc).__name__}"}
    if done.get("sent") or done.get("reason") != "box_changed":
        _LINE_PENDING.pop(key, None)
    step = [{"tool": "line_send", "success": bool(done.get("sent")), "verified": bool(done.get("sent")),
             "verification_evidence": ["send_key_in_messenger:LINE", "message_in_chat"] if done.get("sent") else []}]
    if done.get("sent"):
        reply, status, why = f"已經傳給「{contact}」了：「{content}」。", progress.DONE, "direct_line_reply_sent"
    elif done.get("reason") == "box_changed":
        reply = (f"「{contact}」的輸入框內容跟剛剛不一樣了（可能你改過），我沒有送出。"
                 "要傳的話，再跟我說一次內容。")
        status, why = progress.NEEDS_USER_ATTENTION, "direct_line_reply_box_changed"
    elif done.get("pressed"):
        reply = (f"我在「{contact}」按了送出，但聊天室裡還沒看到這則訊息，請看一下 LINE 確認有沒有傳出去。")
        status, why = progress.PARTIAL, "direct_line_reply_enter_unverified"
    else:
        reply = f"「{contact}」的聊天視窗沒辦法移到前面，所以我沒有送出，訊息還在輸入框裡。"
        status, why = progress.PARTIAL, "direct_line_reply_send_failed"
    return {"status": status, "friendly_message": _done(reply), "steps": step, "confirmation": None,
            "context_update": {"pending_line_reply": False},
            "meta": {"reason": why, "tool_loop": False, "verified": bool(done.get("sent"))}}


def _line_send_confirmation(message: str, conversation_id: str, *,
                            source: str = "local") -> dict | None:
    key = conversation_id or "default"
    pending = _LINE_PENDING.get(key)
    if not pending:
        return None
    text = (message or "").strip()
    try:
        age = time.time() - float(pending.get("created_at") or 0)
    except (TypeError, ValueError):
        age = LINE_PENDING_TTL_S + 1
    if age > LINE_PENDING_TTL_S:
        _LINE_PENDING.pop(key, None)
        if not _line_answer(text):
            return None
        return {
            "status": progress.NEEDS_USER_ATTENTION,
            "friendly_message": _done(
                "剛剛放進 LINE 輸入框的那則回覆已經放了超過十分鐘，我沒有按送出。"
                "請先看一下輸入框裡的內容，要傳的話再跟我說一次回覆內容。"
            ),
            "steps": [],
            "confirmation": None,
            "context_update": {"pending_line_reply": False},
            "meta": {"reason": "direct_line_reply_expired", "tool_loop": False},
        }
    if _line_answer(text) == "no":
        _LINE_PENDING.pop(key, None)
        return {
            "status": progress.DONE,
            "friendly_message": _done("好的，我不會送出這則 LINE 回覆。"),
            "steps": [],
            "confirmation": None,
            "context_update": {"pending_line_reply": False},
            "meta": {"reason": "direct_line_reply_cancelled", "tool_loop": False},
        }
    if _line_answer(text) != "yes":
        return None
    if source == "remote":
        # Sending is not undone. The phone relay promises such actions wait for the
        # owner at the computer; the draft stays in the box and the question stays.
        return {
            "status": progress.WAITING_CONFIRMATION,
            "friendly_message": _done(
                "送出 LINE 訊息要在電腦前確認，手機遠端不能代為送出。"
                "內容還留在 LINE 輸入框裡，沒有送出。"
            ),
            "steps": [],
            "confirmation": {"pending": True, "requires_local": True},
            "context_update": {"pending_line_reply": True},
            "meta": {"reason": "remote_irreversible_action_blocked", "tool_loop": False},
        }
    if pending.get("handle"):
        return _line_send_prepared(key, pending)
    if not _active_window_is_line():
        return {
            "status": progress.NEEDS_USER_ATTENTION,
            "friendly_message": _done(
                "我先停下來，因為目前前景視窗不是 LINE。請把 LINE 聊天室切到前景後，再說「確定送出」。"
            ),
            "steps": [{"tool": "desktop_get_active_window", "success": True}],
            "confirmation": {"summary": "送出目前 LINE 輸入框內容", "risk": "high"},
            "context_update": {"pending_line_reply": True},
            "meta": {"reason": "direct_line_send_window_not_line", "tool_loop": False},
        }
    sent = registry.dispatch("desktop_press_key", {"key": "Enter"})
    if sent.success:
        _LINE_PENDING.pop(key, None)
    # A key press is not a delivered message. desktop_press_key reports verified with
    # the evidence 「key_sent」 - proof the key went out, not that LINE sent anything.
    # Only evidence of an effect beyond the key itself is reported as sent.
    effect = [e for e in (getattr(sent, "verification_evidence", None) or [])
              if e != "key_sent"]
    delivered = bool(sent.success and sent.verified and effect)
    if delivered:
        reply = _done("已送出目前 LINE 輸入框內容。")
    elif sent.success:
        reply = _done("我已經在 LINE 輸入框按下 Enter，但沒有看到訊息送出的確認；"
                      "請看一下聊天室，確定它真的傳出去了。")
    else:
        reply = _failed("送出 LINE 回覆", sent.error_message or "按 Enter 失敗")
    return {
        "status": (progress.DONE if delivered
                   else progress.PARTIAL if sent.success else progress.FAILED),
        "friendly_message": reply,
        "steps": [{"tool": "desktop_press_key", "success": sent.success,
                   "verified": sent.verified, "error_type": sent.error_type}],
        "confirmation": None if sent.success else {"summary": "送出目前 LINE 輸入框內容", "risk": "high"},
        "context_update": {"pending_line_reply": not sent.success},
        "meta": {"reason": ("direct_line_reply_sent" if delivered
                            else "direct_line_reply_enter_unverified" if sent.success
                            else "direct_line_reply_send_failed"),
                 "tool_loop": False, "verified": delivered},
    }


def _browser_tabs() -> dict:
    result = registry.dispatch("computer_environment_snapshot", {
        "include_apps": False,
        "include_browser": True,
        "include_tabs": True,
        "app_limit": 1,
        "force_refresh": False,
    })
    browser = (result.data or {}).get("browser") or {} if result.success else {}
    if not result.success or browser.get("tabs_available") is not True:
        detail = result.error_message if not result.success else browser.get("tab_error")
        return {
            "status": progress.FAILED,
            "friendly_message": _failed(
                "讀取目前瀏覽器分頁", detail or "目前無法取得可見分頁摘要"
            ),
            "steps": [{"tool": "computer_environment_snapshot", "success": False,
                       "error_type": result.error_type or browser.get("tab_error")}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_browser_tabs_failed", "tool_loop": False},
        }

    tabs = browser.get("tabs") or []
    active = next((tab for tab in tabs if tab.get("active")), None)
    ordered = ([active] if active else []) + [tab for tab in tabs if tab is not active]
    labels: list[str] = []
    for tab in ordered:
        title = str(tab.get("title") or "").strip()
        domain = str(tab.get("domain") or "").strip()
        label = title or domain or "未命名分頁"
        if domain and domain.casefold() not in label.casefold():
            label = f"{label}（{domain}）"
        if label not in labels:
            labels.append(label)
        if len(labels) >= 8:
            break
    count = int(browser.get("tab_count") or len(tabs))
    if labels:
        active_note = f"目前頁面是「{labels[0]}」。" if active else ""
        listing = "、".join(labels)
        friendly = _done(
            f"{active_note}瀏覽器共有 {count} 個可見分頁，包含：{listing}。"
            "我只讀取分頁標題與網域，沒有讀取頁面內容、Cookie、密碼或瀏覽紀錄。"
        )
    else:
        friendly = _done(
            "目前沒有取得可列出的瀏覽器分頁。"
            "我沒有讀取頁面內容、Cookie、密碼或瀏覽紀錄。"
        )
    return {
        "status": progress.DONE,
        "friendly_message": friendly,
        "steps": [{"tool": "computer_environment_snapshot", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {
            "active_browser_title": str((active or {}).get("title") or ""),
            "visible_browser_domains": browser.get("domains") or [],
        },
        "meta": {"reason": "direct_browser_tabs", "tool_loop": False,
                 "tab_count": count, "returned_tabs": len(labels)},
    }


def _navigate(url: str, *, reason: str, target_label: str, friendly_message: str) -> dict:
    # Dispatch is the first externally-visible action on this deterministic
    # route. Record its start separately from completion so a slow page load
    # does not masquerade as slow intent routing.
    active_metrics = _ACTIVE_METRICS.get()
    if active_metrics is not None:
        active_metrics.mark("first_tool_started_ms")
        first_action_ms = active_metrics.first_tool_started_ms
    else:
        first_action_ms = None
    result = registry.dispatch("browser_navigate", {"url": url})
    if active_metrics is not None:
        active_metrics.mark("tool_completed_ms")
        active_metrics.tool_latency_ms = max(
            0,
            active_metrics.tool_completed_ms - active_metrics.first_tool_started_ms,
        )
        if result.verified:
            active_metrics.mark("verification_completed_ms")
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed(f"開啟 {target_label}", result.error_message or "目前無法開啟這個網頁"),
            "steps": [{"tool": "browser_navigate", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "metrics": ({"time_to_first_action_ms": first_action_ms}
                        if first_action_ms is not None else {}),
            "meta": {"reason": f"{reason}_failed", "tool_loop": False, "url": url},
        }
    return {
        "status": progress.DONE,
        "friendly_message": friendly_message,
        "steps": [{"tool": "browser_navigate", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {"active_browser_url": (result.data or {}).get("url") or url},
        "metrics": ({"time_to_first_action_ms": first_action_ms}
                    if first_action_ms is not None else {}),
        "meta": {"reason": reason, "tool_loop": False, "url": url, "target": target_label},
    }


def _search_web(message: str) -> dict | None:
    text = (message or "").strip()
    # Local scope owns find/search before any web route.  Never turn a local miss
    # into a Google search.
    if local_file_intent.parse(text).matched:
        return None
    # A sentence about a place on this computer is never a web search, even when
    # the local route stood down: 「幫我找下載資料夾裡最大的五個檔案」 opened Google.
    if local_file_intent.names_local_scope(text):
        return None
    # Music to listen to is played, not looked up on Google: 「幫我找一個，搖滾樂時間長一點」
    # opened a web search for those very words (installed log, 2026-12-01).
    try:
        from app.agent.skills import youtube_play

        if youtube_play.build_target(text) is not None:
            return None
    except Exception:  # noqa: BLE001 - the web search stays what it was
        pass
    m = _SEARCH_RE.search(text)
    reason = "direct_web_search"
    if not m:
        m = _FIND_RE.search(text)
        reason = "direct_web_find"
        if m and _ANSWER_RESEARCH_RE.search(text):
            return None
    if not m:
        return None
    query = m.group(1).strip(" 　。.!！?？")
    if not query:
        return None
    # Destructive / external-action words keep the task in the normal safety path.
    if re.search(r"(刪除|付款|轉帳|發文|發布|送出|寄出|登入|下單)", query):
        return None
    url = "https://www.google.com/search?q=" + quote_plus(query)
    return _navigate(url, reason=reason, target_label=query,
                     # It has already happened when this is said: a future tense here read as a
                     # promise, and 「幫我找這週全聯的特價」 looked like work still to come.
                     friendly_message=_done(f"已經在瀏覽器打開「{query}」的搜尋結果。"))


def _local_file_search(message: str, conversation_id: str) -> dict | None:
    from app.files import browse

    parsed = local_file_intent.parse(message)
    if not parsed.matched:
        return None
    if not parsed.query:
        return {
            "status": progress.NEEDS_USER_ATTENTION,
            "friendly_message": _prefix() + "請告訴我要找的檔名或關鍵字。",
            "steps": [],
            "confirmation": None,
            "context_update": {"local_file_search_pending": True},
            "meta": {"reason": "local_file_search_missing_query", "tool_loop": False,
                     "local_file_intent": parsed.public_dict()},
        }

    candidates, roots = local_file_intent.search(parsed)
    labels = [browse.friendly_label(str(root)) for root in roots]
    if not candidates:
        searched = "、".join(labels) if labels else "桌面、下載、文件、圖片與影片資料夾"
        return {
            "status": progress.DONE,
            "friendly_message": _done(
                f"沒有找到名稱符合「{parsed.query}」的檔案。我只搜尋了：{searched}，沒有改查網路。"
            ),
            "steps": [],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "local_file_search_not_found", "tool_loop": False,
                     "count": 0, "searched_roots": labels,
                     "local_file_intent": parsed.public_dict()},
        }

    high_confidence = [item for item in candidates if float(item.get("score") or 0) >= 0.88]
    if len(high_confidence) == 1 and (len(candidates) == 1 or
                                      float(high_confidence[0]["score"]) >
                                      float(candidates[1].get("score") or 0) + 0.08):
        target = high_confidence[0]
        result = registry.dispatch("desktop_open_path", {"path": str(target["path"])})
        if not result.success or not result.verified:
            return {
                "status": progress.FAILED,
                "friendly_message": _failed(
                    f"開啟 {target['name']}",
                    result.error_message or "已找到檔案，但 Windows 沒有確認成功開啟。",
                ),
                "steps": [{"tool": "desktop_open_path", "success": result.success,
                           "verified": result.verified, "error_type": result.error_type}],
                "confirmation": None,
                "context_update": {},
                "meta": {"reason": "local_file_search_open_failed", "tool_loop": False,
                         "local_file_intent": parsed.public_dict()},
            }
        return {
            "status": progress.DONE,
            "friendly_message": _done(result.summary or f"已找到並開啟 {target['name']}。"),
            "steps": [{"tool": "desktop_open_path", "success": True,
                       "verified": True, "summary": result.summary}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "local_file_search_opened", "tool_loop": False,
                     "verified": True, "name": target["name"],
                     "local_file_intent": parsed.public_dict()},
        }

    return _list_named_item_candidates(str(Path.home()), candidates, conversation_id,
                                       parsed.query)


def _candidate_url(target: str) -> str:
    raw = (target or "").strip(" 　。.!！?？")
    compact = re.sub(r"\s+", "", raw).lower()
    # 「我的 FB／我的 YouTube」描述的是使用者自己的網站帳號，不是本機檔案。
    compact = re.sub(r"^我的", "", compact)
    for key, url in _SITE_ALIASES.items():
        if compact in {key, f"{key}網站", f"{key}網頁"}:
            return url
    # An alias is the whole target: 「台電官網」 is not 小言's 官網, and 「591 會員中心」
    # is not 小言's member page.
    for key, url in _ZH_SITE_ALIASES.items():
        if compact in {key, f"{key}網站", f"{key}網頁", f"{key}頁面", f"小言{key}", f"你的{key}",
                       f"google{key}", f"谷歌{key}"}:
            return url
    # The address is the whole target too: 「打開 http://127.0.0.1:12118/compose 這個發文頁，
    # 幫我發一篇…」 opened the address with the rest of the sentence glued on, failed,
    # and the post was never written. More than the address is a request for the model.
    whole = re.match(r"^(https?://[^\s，,。；;！!？?「」]+)\s*(?:這個|那個)?\s*(?:網站|網頁|頁面|網址)?$", raw, re.I)
    if whole:
        return whole.group(1)
    if re.match(r"^https?://", raw, re.I):
        return ""
    if re.match(r"^[a-z0-9.-]+\.[a-z]{2,}(/\S*)?$", raw, re.I):
        return "https://" + raw
    # Unknown bare names may be desktop apps ("記事本") or semantic tasks. Do not
    # guess a search URL here; let the normal router/loop decide.
    return ""


def _candidate_app(target: str) -> str:
    # 「Word 這個程式，我要 key 資料」: the program is the part before the first pause,
    # and 「這個程式」 only says it is a program. The whole phrase was looked for as a
    # file and 「沒有找到『Word 這個程式，我要 key 資料』」 came back.
    raw = re.split(r"[，,。；;！!？?]", target or "", maxsplit=1)[0]
    raw = raw.strip(" 　。.!！?？")
    raw = re.sub(r"(?:這個|那個|這|那)?\s*(?:軟體|程式|應用程式|app|APP|瀏覽器)\s*$", "", raw).strip()
    compact = re.sub(r"\s+", " ", raw).strip().lower()
    no_space = compact.replace(" ", "")
    if compact in _APP_ALIASES:
        return _APP_ALIASES[compact]
    if no_space in _APP_ALIASES:
        return _APP_ALIASES[no_space]
    for key, app_name in _ZH_APP_ALIASES.items():
        key_compact = re.sub(r"\s+", "", key).lower()
        raw_compact = re.sub(r"\s+", "", raw).lower()
        if raw == key or raw_compact == key_compact or raw in {f"{key}程式", f"{key}app", f"{key}APP"}:
            return app_name
    return ""


_SECOND_TASK_RE = re.compile(r"幫我|幫忙|請|然後|接著|再|並|順便|把|輸入|打上|寫|算|計算|搜尋|查|找|開|存|寄|傳")


def _open_app(message: str) -> dict | None:
    m = _OPEN_RE.search(message or "")
    if not m:
        return None
    target = m.group(1).strip()
    if re.search(r"(播放|撥放|播|點播|聽|音樂|歌曲|影片|mv|網站|網頁|https?://|\.[a-z]{2,})",
                 target, re.I):
        return None
    app_name = _candidate_app(target)
    if not app_name:
        return None
    from app.safety import browser_desktop_guard

    if browser_desktop_guard.names_a_browser(app_name, target):
        # A browser is opened through the browser tools, which choose the window and keep
        # to it - never brought out by desktop_open_app (P0f F9).
        return None
    # 「打開小算盤，幫我算 1234 乘以 5678」 is two tasks; opening the program alone would
    # drop the second, so the loop takes it. 「，我要 key 資料」 only says why.
    rest = re.split(r"[，,。；;！!？?]", target, maxsplit=1)[1:]
    if rest and _SECOND_TASK_RE.search(rest[0]):
        return None
    return _launch_app(app_name, app_name)


def _launch_app(target: str, app_name: str) -> dict:
    result = registry.dispatch("desktop_open_app", {"app_name": app_name})
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed(f"開啟 {target}", result.error_message or f"目前無法開啟 {target}"),
            "steps": [{"tool": "desktop_open_app", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_open_app_failed", "tool_loop": False, "app_name": app_name},
        }
    return {
        "status": progress.DONE,
        "friendly_message": _done(f"{target}開好了。"),
        "steps": [{"tool": "desktop_open_app", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "direct_open_app", "tool_loop": False, "app_name": app_name},
    }


def _open_file_manager(message: str) -> dict | None:
    if not _OPEN_FILE_MANAGER_RE.search(message or ""):
        return None
    result = registry.dispatch("desktop_open_app", {"app_name": "檔案總管"})
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed("開啟檔案總管", result.error_message or "目前無法開啟檔案總管"),
            "steps": [{"tool": "desktop_open_app", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_open_file_manager_failed", "tool_loop": False},
        }
    return {
        "status": progress.DONE,
        "friendly_message": _done("檔案總管開好了。"),
        "steps": [{"tool": "desktop_open_app", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "direct_open_file_manager", "tool_loop": False,
                 "verified": result.verified},
    }


def _where_the_path_breaks(raw: str) -> str:
    """Say which part of the path is missing and offer the next move.

    「幫我打開 D:\\不存在的資料夾\\報告.docx」 was answered 「我卡在開啟 報告.docx。
    原因：找不到這個檔案或資料夾。」 A person would say where it stops existing and
    offer to look for the file by name.
    """
    path = Path(os.path.expandvars(raw))
    name = path.name or raw
    anchor = path.anchor
    if anchor and not Path(anchor).exists():
        where = f"這台電腦沒有 {anchor.rstrip(chr(92)).rstrip('/')} 槽。"
    else:
        existing, missing = path, None
        while not existing.exists() and existing != existing.parent:
            missing, existing = existing, existing.parent
        if missing is not None and missing != path:
            where = f"「{existing}」裡沒有「{missing.name}」這個資料夾。"
        else:
            where = f"「{existing}」裡沒有「{name}」。"
    return where + f"要我幫你在桌面、下載和文件資料夾找檔名叫「{name}」的檔案嗎？"


def _open_path(message: str) -> dict | None:
    m = _OPEN_PATH_RE.search(message or "")
    if not m:
        return None
    raw = (m.group("path") or "").strip(" 　'\"「」")
    if not raw or re.match(r"^https?://", raw, re.I):
        return None
    result = registry.dispatch("desktop_open_path", {"path": raw})
    label = Path(os.path.expandvars(raw)).name or raw
    if not result.success and result.error_type == "path_not_found":
        return {
            "status": progress.FAILED,
            "friendly_message": _done(_where_the_path_breaks(raw)),
            "steps": [{"tool": "desktop_open_path", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_open_path_failed", "tool_loop": False},
        }
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed(f"開啟 {label}", result.error_message or "目前無法開啟這個路徑"),
            "steps": [{"tool": "desktop_open_path", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_open_path_failed", "tool_loop": False},
        }
    return {
        "status": progress.DONE,
        "friendly_message": _done(result.summary or f"{label}開好了。"),
        "steps": [{"tool": "desktop_open_path", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "direct_open_path", "tool_loop": False,
                 "verified": result.verified},
    }


def _open_common_folder(message: str) -> dict | None:
    m = _OPEN_COMMON_FOLDER_RE.search(message or "")
    if not m:
        return None
    folder = (m.group("folder") or "").strip()
    rel = _COMMON_FOLDER_PATHS.get(folder)
    if not rel:
        return None
    from app.files import known_folders

    path = known_folders.real(rel)
    result = registry.dispatch("desktop_open_path", {"path": str(path)})
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed(f"開啟{folder}", result.error_message or "目前無法開啟這個資料夾"),
            "steps": [{"tool": "desktop_open_path", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_open_common_folder_failed", "tool_loop": False,
                     "folder": folder},
        }
    return {
        "status": progress.DONE,
        "friendly_message": _done(result.summary or f"{folder if folder.endswith('資料夾') else folder + '資料夾'}開好了。"),
        "steps": [{"tool": "desktop_open_path", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "direct_open_common_folder", "tool_loop": False,
                 "folder": folder, "verified": result.verified},
    }


def _clean_named_item_query(name: str) -> str:
    query = (name or "").strip(" 　'\"「」")
    query = re.sub(r"^(?:裡面|裡|中的|中|的)", "", query).strip()
    query = re.sub(r"^(?:我電腦裡的|我電腦的|電腦裡的|電腦的|我的)", "", query).strip()
    query = re.sub(r"(?:這個|那個|檔案|文件|資料夾|檔)\s*$", "", query).strip()
    # 「Adobe 的軟體」 is looked for as 「Adobe」: the words after it only say it is a program.
    query = re.sub(r"(?:的)?\s*(?:軟體|程式|應用程式|捷徑|app|APP)\s*$", "", query).strip()
    return query.strip(" 　'\"「」")


def _rank_named_item(query: str, items: list[dict]) -> list[dict]:
    q = (query or "").strip().casefold()
    if not q:
        return []

    def score(item: dict) -> tuple[int, int, str]:
        name = str(item.get("name") or "")
        n = name.casefold()
        stem = Path(name).stem.casefold()
        if n == q:
            tier = 0
        elif stem == q:
            tier = 1
        elif n.startswith(q) or stem.startswith(q):
            tier = 2
        elif q in n:
            tier = 3
        else:
            tier = 9
        return (tier, len(name), name)

    ranked = sorted(items, key=score)
    return [item for item in ranked if score(item)[0] < 9]


def _list_named_item_candidates(location: str, candidates: list[dict], conversation_id: str, query: str) -> dict:
    from app.db import database

    limited = candidates[:20]
    ts = database.get_task_state(conversation_id) or {}
    ts["browse_candidates"] = limited
    ts["browse_root"] = location
    database.save_task_state(conversation_id, ts)
    lines = [f"我在指定位置找到 {len(candidates)} 個可能是「{query}」的項目："]
    for idx, item in enumerate(limited, start=1):
        tag = "[資料夾] " if item.get("is_dir") else ""
        lines.append(f"{idx}. {tag}{item.get('name')}")
    if len(candidates) > len(limited):
        lines.append(f"（先列出前 {len(limited)} 個。）")
    lines.append("請說第幾個或檔名，我再幫您打開。")
    return {
        "status": progress.NEEDS_USER_ATTENTION,
        "friendly_message": _prefix() + "\n".join(lines),
        "steps": [],
        "confirmation": None,
        "context_update": {"browse_candidates_pending": True},
        "meta": {
            "reason": "direct_open_named_local_item_needs_selection",
            "tool_loop": False,
            "count": len(candidates),
            "location_label": Path(location).name or location[:2],
        },
    }


def _open_named_local_item(message: str, conversation_id: str) -> dict | None:
    m = _OPEN_NAMED_LOCAL_ITEM_RE.search(message or "")
    if not m:
        return None
    loc_label = (m.group("loc") or "").strip()
    query = _clean_named_item_query(m.group("name") or "")
    if not query or _means_the_usual(query):
        return None
    # 「打開桌面的 Word」 is the program (its shortcut sits on the desktop). It was
    # searched for as a file name and 25 files with 「word」 in them were listed.
    # A real file of that name still wins: it has an extension, which an app name has not.
    app_name = _candidate_app(query)
    if app_name and not re.search(r"\.[A-Za-z0-9]{2,5}\s*$", query):
        return _launch_app(app_name, app_name)
    if re.search(r"(網址|網站|網頁|youtube|播放|撥放|搜尋|刪除|移除|複製|搬移)", query, re.I):
        return None
    from app.files import browse

    loc = browse.resolve_location(loc_label)
    if not loc:
        return None
    # Nearest first and bounded: with the file lying on the Desktop this walked every
    # code project under it for three minutes before answering (live, 2026-11-11).
    searched = browse.search_folder(loc, query, max_results=25, budget_s=SEARCH_BUDGET_S,
                                    include_dirs=True, nearest_only=True)
    if not searched.get("ok"):
        return {
            "status": progress.FAILED,
            "friendly_message": _failed(f"尋找 {query}", "指定位置目前無法搜尋或不存在"),
            "steps": [],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_open_named_local_item_failed",
                     "tool_loop": False, "error_type": searched.get("error")},
        }
    candidates = _rank_named_item(query, searched.get("items") or [])
    if not candidates:
        return {
            "status": progress.DONE,
            "friendly_message": _done(
                f"我在{browse.friendly_label(loc)}沒有找到「{query}」。"
                + ("這裡面東西很多，我只找了靠近上層的資料夾；它如果在比較裡面，跟我說是哪個子資料夾。"
                   if searched.get("timed_out") else "")),
            "steps": [],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_open_named_local_item_not_found",
                     "tool_loop": False, "count": 0, "timed_out": bool(searched.get("timed_out"))},
        }
    found_count = len(candidates)
    the_usual = False
    if len(candidates) > 1:
        exact = [
            item for item in candidates
            if str(item.get("name") or "").casefold() == query.casefold()
            or Path(str(item.get("name") or "")).stem.casefold() == query.casefold()
        ]
        if len(exact) == 1:
            candidates = exact
        else:
            candidates, meant = _the_one_usually_opened(candidates)
            if meant is None:
                return _list_named_item_candidates(loc, candidates, conversation_id, query)
            candidates, the_usual = [meant], True

    target = candidates[0]
    result = registry.dispatch("desktop_open_path", {"path": str(target.get("path") or "")})
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed(f"開啟 {target.get('name') or query}",
                                        result.error_message or "Windows 沒有成功開啟這個項目"),
            "steps": [{"tool": "desktop_open_path", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_open_named_local_item_failed", "tool_loop": False},
        }
    return {
        "status": progress.DONE,
        "friendly_message": _done((result.summary or f"「{target.get('name') or query}」開好了。")
                                  + (_usual_note(query, found_count) if the_usual
                                     else _closest_note(query, target, bool(searched.get("timed_out"))))),
        "steps": [{"tool": "desktop_open_path", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "direct_open_named_local_item", "tool_loop": False,
                 "verified": result.verified, "name": target.get("name"),
                 "the_usual": the_usual},
    }


def _closest_note(query: str, target: dict, timed_out: bool = False) -> str:
    """Nothing is called exactly that: what was opened is the nearest name, and that is
    said. 「報價單舊版備份」 was opened for 「報價單」 without a word (review, 2026-11-11)."""
    name = str(target.get("name") or "")
    if name.casefold() == query.casefold() or Path(name).stem.casefold() == query.casefold():
        return ""
    return (f"（沒有剛好叫「{query}」的，我開的是名字最接近的「{name}」"
            + ("；這裡東西很多，我只找了靠近上層的資料夾" if timed_out else "")
            + "。不是這個的話跟我說。）")


def _means_the_usual(query: str) -> bool:
    try:
        from app.agent import usage_habits

        return usage_habits.asks_for_the_usual(query)
    except Exception:  # noqa: BLE001
        return False


def _the_one_usually_opened(candidates: list[dict]) -> tuple[list[dict], dict | None]:
    """Several things fit the name: the ones opened before come first, and the one the
    owner keeps opening - when the others were never opened - is the one meant."""
    try:
        from app.agent import usage_habits

        return usage_habits.prefer(candidates)
    except Exception:  # noqa: BLE001 - not knowing leaves the question as it was
        return candidates, None


def _usual_note(query: str, found: int) -> str:
    return f"（叫「{query}」的有 {found} 個，我開的是你平常開的這個；要別的跟我說。）"


# 「幫我開啟章智明的對話」 walked the whole Desktop - which holds whole code
# repositories - for minutes, ignoring 「先停一下」, and every later request queued
# behind it. The search is bounded in time and depth, skips tool/program trees,
# and stops the moment the user cancels.
SEARCH_BUDGET_S = 4.0
_SEARCH_MAX_DEPTH = 5
_SKIP_DIRS = {"node_modules", "__pycache__", "site-packages", ".venv", "venv", "env",
              ".git", "dist", "build", "appdata", "$recycle.bin", "runtime"}


def _search_common_local_items(query: str, *, max_per_root: int = 12, max_total: int = 40,
                               budget_s: float = SEARCH_BUDGET_S) -> list[dict]:
    import time as _time

    from app.agent import cancellation, safety

    q = (query or "").strip().casefold()
    if not q:
        return []
    deadline = _time.monotonic() + budget_s
    hits: list[dict] = []
    seen: set[str] = set()
    from app.files import known_folders

    for root in [p for rel in _COMMON_SEARCH_RELS for p in known_folders.all_places(rel)]:
        if not root.exists() or not root.is_dir() or safety.is_read_blocked(str(root)):
            continue
        root_hits = 0
        base_depth = str(root).count(os.sep)
        for dirpath, dirnames, filenames in os.walk(root):
            if _time.monotonic() > deadline or cancellation.active_cancelled():
                return hits
            if safety.is_read_blocked(dirpath):
                dirnames[:] = []
                continue
            if dirpath.count(os.sep) - base_depth >= _SEARCH_MAX_DEPTH:
                dirnames[:] = []
            dirnames[:] = [
                d for d in dirnames
                if not safety.is_read_blocked(os.path.join(dirpath, d))
                and not d.startswith(".")
                and d.casefold() not in _SKIP_DIRS
            ]
            for name in sorted(list(dirnames) + list(filenames), key=str.casefold):
                if q not in name.casefold():
                    continue
                fp = os.path.join(dirpath, name)
                if safety.is_read_blocked(fp) or name.startswith("."):
                    continue
                key = os.path.normcase(os.path.abspath(fp))
                if key in seen:
                    continue
                seen.add(key)
                hits.append({"name": name, "path": fp, "is_dir": os.path.isdir(fp), "root": str(root)})
                root_hits += 1
                if len(hits) >= max_total or root_hits >= max_per_root:
                    break
            if len(hits) >= max_total or root_hits >= max_per_root:
                break
    return hits


def _names_an_app(text: str) -> bool:
    """Does the thing to open name a PROGRAM rather than a file?

    「打開小算盤，幫我算 1234 乘以 5678」 and 「打開檔案總管，進到下載資料夾」 were
    searched for on disk, and the answer was that 「小算盤，幫我算…」 could not be found.
    Only the Chinese program names count: folder words (資料夾, 本機) and short
    English ones (write, paint) turn up inside ordinary file names.
    """
    from app.desktop import worker

    low = (text or "").lower()
    for key, spec in worker._APP_MAP.items():
        if spec.startswith("shell:") or key in ("資料夾", "本機", "我的電腦") or key.isascii():
            continue
        if len(key) >= 2 and key in low:
            return True
    return False


_WHERE_IT_IS_RE = re.compile(r"(?:的)?所在(?:的)?(?:資料夾|位置|地方|目錄)?$")
_POINTS_BACK_RE = re.compile(r"(?:剛剛|剛才)?(?:它|他|那個|這個)(?:檔案|檔)?")


def _last_path_mentioned(conversation_id: str) -> Path | None:
    """The most recent existing file or folder path in this conversation."""
    from app.db import database

    from app.files import path_text

    # The one reader of a path in a sentence: forward slashes and a bracket that is part
    # of a folder's name (「剪影片(最終版)」) used to be missed here.
    for msg in reversed(database.recent_messages(conversation_id, 8)):
        found = path_text.existing(str(msg.get("content") or ""))
        if found:
            return found[-1]
    return None


def _open_found_path(target: Path, found: Path) -> dict:
    result = registry.dispatch("desktop_open_path", {"path": str(target)})
    step = {"tool": "desktop_open_path", "success": result.success,
            "verified": result.verified, "summary": result.summary}
    if not result.success:
        return {"status": progress.FAILED,
                "friendly_message": _failed(f"開啟 {target.name}",
                                            result.error_message or "Windows 沒有成功開啟這個項目"),
                "steps": [step], "confirmation": None, "context_update": {},
                "meta": {"reason": "direct_open_referenced_item_failed", "tool_loop": False}}
    text = (f"已打開「{target.name}」資料夾，「{found.name}」就在裡面。" if target != found
            else f"已打開「{found.name}」。")
    return {"status": progress.DONE, "friendly_message": _done(text), "steps": [step],
            "confirmation": None, "context_update": {},
            "meta": {"reason": "direct_open_referenced_item", "tool_loop": False,
                     "verified": result.verified}}


def _points_at_the_last_list(message: str, conversation_id: str) -> bool:
    """Is there a list of links in this conversation, and does the sentence mean it?

    「幫我打開打房的新聞」 right after a news list was searched for on disk as a file
    called 打房的新聞. With no list in the conversation it stays a disk search.
    """
    try:
        from app.agent import router_news, router_state

        return bool(router_state.LAST_CANDIDATES.get(conversation_id)) \
            and router_news._points_at_the_list(message)
    except Exception:  # noqa: BLE001
        return False


def _open_any_local_item(message: str, conversation_id: str) -> dict | None:
    if _LIST_REFERENCE_LIKE_RE.search(message or ""):
        return None
    if _points_at_the_last_list(message, conversation_id):
        return None      # 「幫我打開打房的新聞」 right after a news list is that list
    m = _OPEN_ANY_LOCAL_ITEM_RE.search(message or "")
    if not m:
        return None
    query = _clean_named_item_query(m.group("name") or "")
    if not query:
        return None
    if _means_the_usual(query):
        return None      # 「我常用的那個資料夾」 is no file name: the model knows what is usual
    # 「幫我打開它的所在資料夾」 searched every common folder for a file called 「它的所在」
    # for 52 seconds. 它 is the file just talked about, and 所在資料夾 is where it lives.
    wants_folder = bool(_WHERE_IT_IS_RE.search(query))
    query = _WHERE_IT_IS_RE.sub("", query).strip()
    if _POINTS_BACK_RE.fullmatch(query or "它"):
        found = _last_path_mentioned(conversation_id)
        if found is None:
            return None     # nothing to point back to: the loop can ask or look
        return _open_found_path(found.parent if wants_folder else found, found)
    explicit_local_scope = bool((m.groupdict().get("scope") or "").strip())
    # The catch-all local search is intentionally last, but without this semantic
    # boundary it still steals every compound command beginning with 「打開」 and
    # performs an expensive recursive disk scan. Explicit local wording may contain
    # those tokens as a real filename; implicit requests must remain with the router.
    if not explicit_local_scope and _NON_LOCAL_OPEN_CUE_RE.search(query):
        return None
    if re.search(
        r"(網址|網站|網頁|youtube|facebook|instagram|播放|撥放|搜尋|刪除|移除|複製|搬移|"
        r"LINE|Chrome|Google|Gmail|ChatGPT|Claude)",
        query,
        re.I,
    ):
        return None
    # 「章智明的對話」 is a chat with someone, not a file on disk.
    if not explicit_local_scope and re.search(r"(?:的)?(?:對話|聊天|訊息|群組|聊天室)$", query):
        return None
    # The whole sentence, not just the captured name: in 「打開檔案總管，進到下載資料夾」
    # 檔案 is read as scope and the name left over is 「總管，進到下載」.
    if _names_an_app(query) or _names_an_app(message):
        return None
    candidates = _rank_named_item(query, _opened_before_or_on_disk(query))
    # A program was asked for: its shortcut (.lnk) or program file answers it, not a
    # document or a source file that happens to share the word.
    if re.search(r"(?:軟體|程式|應用程式|捷徑|app)\s*$", m.group("name") or "", re.I):
        programs = [c for c in candidates
                    if str(c.get("name") or "").lower().endswith((".lnk", ".exe", ".url", ".appref-ms"))]
        candidates = programs or candidates
    if not candidates and not explicit_local_scope and not _NAMES_LOCAL_THING_RE.search(message or ""):
        # Nothing on disk and nothing said about the disk: 「打開momo購物網」, 「幫我打開104
        # 人力銀行」, 「打開博客來」 are websites the alias table does not know, and were
        # answered 「我在桌面…沒有找到」. The model can open them.
        return None
    if not candidates:
        return {
            "status": progress.DONE,
            "friendly_message": _done(
                f"我在桌面、下載、文件、圖片和影片資料夾沒有找到「{query}」。"
            ),
            "steps": [],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_open_any_local_item_not_found",
                     "tool_loop": False, "count": 0},
        }
    found_count = len(candidates)
    the_usual = False
    if len(candidates) > 1:
        exact = [
            item for item in candidates
            if str(item.get("name") or "").casefold() == query.casefold()
            or Path(str(item.get("name") or "")).stem.casefold() == query.casefold()
        ]
        if len(exact) == 1:
            candidates = exact
        else:
            candidates, meant = _the_one_usually_opened(candidates)
            if meant is None:
                return _list_named_item_candidates(str(Path.home()), candidates, conversation_id, query)
            candidates, the_usual = [meant], True

    target = candidates[0]
    if wants_folder:
        found = Path(str(target.get("path") or ""))
        return _open_found_path(found.parent, found)
    result = registry.dispatch("desktop_open_path", {"path": str(target.get("path") or "")})
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": _failed(
                f"開啟 {target.get('name') or query}",
                result.error_message or "Windows 沒有成功開啟這個項目",
            ),
            "steps": [{"tool": "desktop_open_path", "success": False,
                       "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "direct_open_any_local_item_failed", "tool_loop": False},
        }
    return {
        "status": progress.DONE,
        "friendly_message": _done((result.summary or f"「{target.get('name') or query}」開好了。")
                                  + (_usual_note(query, found_count) if the_usual else "")),
        "steps": [{"tool": "desktop_open_path", "success": True,
                   "verified": result.verified, "summary": result.summary}],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "direct_open_any_local_item", "tool_loop": False,
                 "verified": result.verified, "name": target.get("name"),
                 "the_usual": the_usual},
    }


def _same_name_on_top(q: str) -> list[dict]:
    """Things named exactly `q` (with or without a file type) lying directly in the
    everyday folders. One listing per folder, no walk."""
    from app.agent import safety
    from app.files import known_folders

    out: list[dict] = []
    looked: set[str] = set()
    for root in [p for rel in _COMMON_SEARCH_RELS for p in known_folders.all_places(rel)]:
        where = os.path.normcase(os.path.abspath(str(root)))
        if where in looked:
            continue
        looked.add(where)
        try:
            with os.scandir(root) as it:
                names = [(e.name, e.path, e.is_dir(follow_symlinks=False)) for e in it]
        except OSError:
            continue
        for name, path, is_dir in sorted(names, key=lambda n: n[0].casefold()):
            if name.startswith(".") or (name.casefold() != q and Path(name).stem.casefold() != q):
                continue
            if safety.is_read_blocked(path):
                continue
            out.append({"name": name, "path": path, "is_dir": is_dir})
    return out


def _opened_before_or_on_disk(query: str) -> list[dict]:
    """What the name could be: things opened before first, then the disk.

    A file opened by this very name on two different days is the answer, without the
    walk: 「打開報價單」 spent its four seconds on the Desktop's code trees every time,
    and a file kept outside the everyday folders was never found again by name."""
    known: list[dict] = []
    days_for_sure = 2
    try:
        from app.agent import usage_habits

        known = usage_habits.opened_named(query)
        days_for_sure = usage_habits.PREFER_DAYS
    except Exception:  # noqa: BLE001 - the disk search still answers
        known = []
    q = (query or "").strip().casefold()
    seen = {os.path.normcase(os.path.abspath(str(k.get("path") or ""))) for k in known}
    if any((str(k.get("name") or "").casefold() == q or Path(str(k.get("name") or "")).stem.casefold() == q)
           and int(k.get("opened_before") or 0) >= days_for_sure for k in known):
        # No walk - but a look at what lies right in the everyday folders: a new 合約.pdf
        # put on the Desktop yesterday must not be hidden by the 合約.docx opened last
        # week (review, 2026-11-11). Then several fit, and which one was opened is said.
        return known + [hit for hit in _same_name_on_top(q)
                        if os.path.normcase(os.path.abspath(str(hit.get("path") or ""))) not in seen]
    return known + [hit for hit in _search_common_local_items(query)
                    if os.path.normcase(os.path.abspath(str(hit.get("path") or ""))) not in seen]


_NAMES_LOCAL_THING_RE = re.compile(
    r"資料夾|桌面|下載區|本機|電腦裡|[^\s./\\]\.(?:xlsx?|docx?|pptx?|pdf|csv|txt|md|jpe?g|png|gif|zip|rar|7z|mp[34]|mov|wav)\b",
    re.I)


def _open_site(message: str) -> dict | None:
    m = _OPEN_RE.search(message or "")
    if not m:
        return None
    target = m.group(1).strip()
    # Media-play commands are owned by youtube_play; do not downgrade them to
    # merely opening a site.
    if re.search(r"(播放|撥放|播|點播|聽|音樂|歌曲|影片|mv)", target, re.I):
        return None
    # A local file or folder is not a website. 「打開文件資料夾裡的 不存在.xlsx」 matched
    # the alias 文件 -> Google 文件, opened Google Docs in the user's Chrome and replied
    # 「已幫您開啟 不存在.xlsx」. Anything naming a folder or a file with an extension
    # belongs to the local routes, which say honestly when it is not there.
    if _NAMES_LOCAL_THING_RE.search(target):
        return None
    url = _candidate_url(target)
    if not url:
        return None
    return _navigate(url, reason="direct_open_site", target_label=target,
                     friendly_message=_done(f"{target}開好了。"))


def maybe_handle(message: str, conversation_id: str = "", *, metrics=None,
                 source: str = "local") -> dict | None:
    started = time.perf_counter()
    metrics_token = _ACTIVE_METRICS.set(metrics)
    try:
        return _maybe_handle_scoped(message, conversation_id, started, source=source)
    finally:
        _ACTIVE_METRICS.reset(metrics_token)


def _maybe_handle_scoped(message: str, conversation_id: str, started: float, *,
                         source: str = "local") -> dict | None:
    message = transcript_filter.collapse_repeated_command_clauses(message)
    env = None
    env = _line_send_confirmation(message, conversation_id, source=source)
    if env is None:
        env = _time_or_date(message)
    reports_a_message = tells_of_a_message_received(message)
    if env is None and not reports_a_message:
        env = _line_reply(message, conversation_id)
        if env is _TO_MODEL:
            return None
    if env is None and not reports_a_message:
        env = _line_reply_intent_without_content(message)
    if env is None:
        env = _read_line(message)
    if env is None:
        from app.agent import line_chat
        env = line_chat.handle(message, conversation_id)
    if env is None and _XIAOYAN_STATUS_RE.search(message or ""):
        env = _xiaoyan_status()
    if env is None and _wants_screen_capture(message):
        env = _screenshot(conversation_id)
    if env is None and _ENVIRONMENT_APPS_RE.search(message or ""):
        env = _environment_apps()
    if env is None and _OPEN_WINDOWS_RE.search(message or ""):
        env = _visible_windows()
    if env is None and _ACTIVE_WINDOW_RE.search(message or ""):
        env = _active_window()
    if env is None and _READ_SCREEN_RE.search(message or ""):
        env = _read_screen()
    if env is None and _BROWSER_TABS_RE.search(message or ""):
        env = _browser_tabs()
    if env is None:
        env = _local_file_search(message, conversation_id)
    if env is None:
        env = _search_web(message)
    if env is None:
        env = _open_path(message)
    if env is None:
        env = _open_named_local_item(message, conversation_id)
    if env is None:
        env = _open_common_folder(message)
    if env is None:
        env = _open_app(message)
    if env is None:
        env = _open_file_manager(message)
    if env is None:
        env = _open_site(message)
    if env is None:
        env = _open_any_local_item(message, conversation_id)
    if env is not None:
        meta = env.setdefault("meta", {})
        meta["route_class"] = "deterministic"
        meta["route_latency_ms"] = int((time.perf_counter() - started) * 1000)
        metrics = env.setdefault("metrics", {})
        metrics["deterministic_route_latency_ms"] = meta["route_latency_ms"]
        metrics["llm_rounds"] = 0
        if env.get("steps"):
            metrics.setdefault("time_to_first_action_ms", meta["route_latency_ms"])
    return env
