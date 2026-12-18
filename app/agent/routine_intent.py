"""Detect owner standing-order requests.

This deterministic preflight recognizes create/list/disable requests for daily
or standing routines. It only stores scheduling intent; due routines later run
through the same agent path and safety gates as ordinary chat.
"""

from __future__ import annotations

import re
from typing import Any


# A ONE-TIME time is not a standing routine. 「提醒」 alone is a create cue, so
# 「幫我排一個明天早上九點的提醒」 became 「每天 09:00」 — a daily job whose instruction
# was the request itself, 「排一個明天的提醒」. Nothing schedules a single future
# reminder today, so the honest outcome is to decline and let the loop say so, not to
# quietly create a recurring task the user never asked for.
_ONE_OFF_RE = re.compile(
    r"明天|明日|後天|大後天|今天|今晚|待會|等一下|等等|稍後"
    r"|下(?:週|周|星期|禮拜)|這(?:週|周|星期|禮拜)[一二三四五六日天]"
    r"|[0-9]{1,2}\s*月\s*[0-9]{1,2}\s*[日號]"
    # 十月一日 is the same date as 10月1日; it was booked for tomorrow.
    r"|(?:[0-9]{1,2}|[一二三四五六七八九十]{1,3})\s*月\s*(?:[0-9]{1,2}|[一二三四五六七八九十]{1,3})\s*[日號]"
    # A written date is a date however it is punctuated: 2026/8/24 and 2026-08-24 were
    # both booked as daily jobs because only the 月/日 form was recognised.
    r"|[0-9]{4}\s*[/\-.]\s*[0-9]{1,2}\s*[/\-.]\s*[0-9]{1,2}"
    r"|(?<![0-9])[0-9]{1,2}\s*/\s*[0-9]{1,2}(?![0-9])")


# 「短一點」「快一點」「晚一點」 mean a bit shorter / faster / later, not one o'clock:
# 「幫我記住：以後回答我短一點」 was booked for 01:00. A numeral hour right after a word
# of degree (or after 有, as in 有一點) is not a time of day.
# 早 / 晚 are only degree words in 早一點 / 晚一點 themselves: 傍晚六點 and 今晚八點 are
# times, so they are excluded only when they stand alone before 一點.
_NOT_AN_HOUR = (r"(?!(?<=[短快慢大小多少長高低好輕重簡細淡濃熱冷甜鹹辣暗亮有])一點)"
                r"(?!(?<=^[早晚])一點)(?!(?<=[^傍今昨明隔當][早晚])一點)")


# Minutes are written with two digits: 16:9 / 9:16 / 4:3 are a video's shape, and
# 「幫我做一支…橫式影片（16:9）」 was booked as a 6 pm reminder (2026-10-26).
_CLOCK_RE = re.compile(
    r"\d{1,2}\s*[:：]\s*\d{2}(?!\d)"
    r"|(?:上午|早上|下午|晚上|中午)?\s*" + _NOT_AN_HOUR + r"[0-9一二兩三四五六七八九十]{1,3}\s*點")


def names_a_clock_time(text: str) -> bool:
    """A time of day is actually written here.

    extract_time cannot answer this - it returns 09:00 for a message with no time
    at all, which is a sensible default for a routine and useless as a test.
    """
    return bool(_CLOCK_RE.search(text or ""))


def names_a_relative_time(text: str) -> bool:
    """五分鐘後 / 兩個小時後 name one moment as surely as a clock does.

    Neither the date words nor the clock pattern matched them, so they fell
    through to the daily branch: 「五分鐘後提醒我」 became a standing 09:00 job.
    """
    from app.agent import one_off_time

    # 三天後 / 兩週後 / 兩個月後 name one moment too, and 「三天後提醒我回王先生」 - the
    # archetypal follow-up - was booked as a DAILY 09:00 job because only minutes and
    # hours counted here.
    return one_off_time.names_a_relative(text or "") or one_off_time.names_a_span(text or "")


def names_a_one_off_time(text: str) -> bool:
    """A single moment rather than a recurring schedule.

    Also any day the one-off reader itself understands: 「下個月5號提醒我繳信用卡費」 was
    read by one_off_time (the month-relative day) but not by this list, so it was asked
    「大概多久之後？」 (five-jobs benchmark, 2026-11-15). Callers check for a repeat
    (每月…) first."""
    if _ONE_OFF_RE.search(text or ""):
        return True
    from app.agent import one_off_time

    return one_off_time.names_a_day(text or "")


# 「幫我記一下」 is how people ask for a reminder without using the word 提醒.
# 「幫我記一下 明天下午三點要跟王先生看那間」 was answered 「沒問題，已經幫你記下來了！」
# with no tool call and nothing scheduled. Only counts WITH a time: without one it is
# a note, and 小言 has no notebook - saying so is better than pretending.
_CREATE_CUES = ("每天", "每日", "每早", "每晚", "每週", "每周", "每星期", "每禮拜",
                "每月", "每個月", "例行", "排程", "定時", "固定", "提醒",
                "記一下", "記得", "記住")
_NOTE_CUES_RE = re.compile(r"記一下|記得|記住")
_STOP_CUES = ("不用", "取消", "停用", "停止", "刪除", "關掉", "不要", "不做")
_LIST_CUES = ("有哪些", "列出", "查看", "查詢", "看一下", "顯示", "清單")
_ROUTINE_NOUNS = ("排程", "例行", "定時任務", "提醒任務", "任務", "晨報")
_ASSIST_CUES = (
    "提醒", "跟我說", "告訴我", "播報", "整理", "查", "搜尋", "打開",
    "開啟", "讀取", "看", "匯出", "幫我", "叫我",
    # 「每週一早上九點給我社群成效報告」 was not booked (2026-11-05).
    "給我", "報告", "發一篇", "發文",
)
_COMMAND_HEAD = 30

# A period word is a schedule only when it says WHEN the request happens. 「每月開銷的
# Excel」 and 「我每天只有40分鐘」 say what the sheet is about and how long the person has;
# both were booked as jobs that ran by themselves at 09:00 every day.
_PERIOD_WORDS = ("每天", "每日", "每早", "每晚", "每週", "每周", "每星期", "每禮拜", "每月", "每個月")
_PERIOD_GOVERNS_RE = re.compile(
    r"(?:每天|每日|每早|每晚|每(?:週|周|星期|禮拜)|每個?月)\s*"
    r"(?:(?:早上|上午|中午|下午|晚上|傍晚|凌晨|半夜|睡前|起床後?|下班後?|上班前|一早)\s*)?"
    r"(?:都\s*)?(?:要\s*)?"
    r"(?:幫我|幫忙|提醒|叫我|通知|跟我|給我|自動|定時|準時|固定|報|播|唸|念|執行|備份|寄|傳|"
    r"發給|檢查|整理|查|搜尋|跑|打開|開啟|關掉|看一下|告訴我|說)")


_WEEK_OR_MONTH_RE = re.compile(r"每(?:週|周|星期|禮拜)|每個?月")
_DAILY_WORD_RE = re.compile(r"每天|每日|每早|每晚")


def _period_schedules_the_request(text: str) -> bool:
    """Is a period word in this sentence the request's schedule rather than a description?"""
    t = text or ""
    if not any(word in t for word in _PERIOD_WORDS):
        return False
    # 「每週一」/「每個月一號」 name a day; 「每天晚上十點」 names a moment. Either is a time.
    if weekly_day(t) is not None or monthly_day(t) is not None or names_a_clock_time(t):
        return True
    return bool(_PERIOD_GOVERNS_RE.search(t))


_RECURRENCE_RE = re.compile(r"每天|每日|每早|每晚|每週|每周|每星期|每禮拜|每個?月|每一?年|例行|固定|"
                            r"平日|工作日|上班日|每個?週末|每個?周末")


_WEEKDAYS = {"一": 0, "1": 0, "二": 1, "2": 1, "三": 2, "3": 2, "四": 3, "4": 3,
             "五": 4, "5": 4, "六": 5, "6": 5, "日": 6, "天": 6, "7": 6}
# 「每個禮拜一」 says it with 個 (2026-11-05: booked as a one-off).
_WEEKLY_RE = re.compile(r"每\s*(?:個\s*)?(?:週|周|星期|禮拜)\s*([一二三四五六日天1-7])")
_MONTHLY_RE = re.compile(r"每\s*(?:個)?\s*月\s*(?:的)?\s*([0-9]{1,2}|[一二兩三四五六七八九十]{1,3})\s*[號號日]?")


def weekly_day(text: str) -> int | None:
    """0 = Monday. None when no weekday is named."""
    m = _WEEKLY_RE.search(text or "")
    return _WEEKDAYS.get(m.group(1)) if m else None


# Several days a week: 「每週一三五」「每週一、三、五」「每週一到五」, 平日 / 工作日, 每個週末.
# 「每週一三五早上八點提醒我運動」 was booked for Mondays only and 「平日早上七點叫我起床」
# once (2026-11-09).
_DAY_CHARS = "一二三四五六日天1-7"
_WEEKLY_MULTI_RE = re.compile(
    r"每\s*(?:個\s*)?(?:週|周|星期|禮拜)\s*([" + _DAY_CHARS + r"](?:\s*(?:[、,，和跟及與]|到|至|-|~)?\s*"
    r"(?:週|周|星期|禮拜)?\s*[" + _DAY_CHARS + r"])*)")
_WORKDAYS_RE = re.compile(r"平日|工作日|上班日|每個?(?:週|周|星期|禮拜)間")
_WEEKENDS_RE = re.compile(r"每\s*(?:個)?\s*(?:週|周)末|每\s*(?:個)?\s*(?:星期|禮拜)六(?:、|和|跟)?(?:星期|禮拜)?[日天]")


def weekly_span(text: str) -> tuple[list[int], int, int]:
    """(weekdays named for a repeat, start, end of the words that named them).
    A day character right before 點 / 時 / : is the hour: 「每週一三點」 is Monday at three,
    not Monday and Wednesday at nine."""
    t = text or ""
    for rx, days in ((_WORKDAYS_RE, [0, 1, 2, 3, 4]), (_WEEKENDS_RE, [5, 6])):
        m = rx.search(t)
        if m:
            return days, m.start(), m.end()
    m = _WEEKLY_MULTI_RE.search(t)
    if not m:
        return [], -1, -1
    spec, end = m.group(1), m.end()
    if len(spec) > 1 and re.match(r"\s*(?:點|時|[:：])", t[end:]):
        spec, end = spec[:-1].rstrip("、,，和跟及與到至-~ "), end - 1
    return _days_of(spec), m.start(), end


def weekly_days(text: str) -> list[int]:
    """Every weekday named for a repeat, in order (0 = Monday); [] when none."""
    return weekly_span(text)[0]


def _days_of(spec: str) -> list[int]:
    tokens = re.findall(r"[" + _DAY_CHARS + r"]|到|至|-|~", spec)
    days: list[int] = []
    for i, tok in enumerate(tokens):
        if tok in ("到", "至", "-", "~") and days and i + 1 < len(tokens) and tokens[i + 1] in _WEEKDAYS:
            end = _WEEKDAYS[tokens[i + 1]]
            days += list(range(days[-1] + 1, end + 1)) if end > days[-1] else []
        elif tok in _WEEKDAYS and _WEEKDAYS[tok] not in days:
            days.append(_WEEKDAYS[tok])
    return days


# 「每年3月5日」: once a year (store.create_yearly).
_YEARLY_RE = re.compile(r"每\s*一?\s*年\s*(?:的)?\s*([0-9]{1,2}|[一二兩三四五六七八九十]{1,3})\s*月\s*"
                        r"([0-9]{1,2}|[一二兩三四五六七八九十]{1,3})\s*[日號]?")


def yearly_date(text: str) -> tuple[int, int] | None:
    m = _YEARLY_RE.search(text or "")
    if not m:
        return None
    month, day = (int(x) if x.isdigit() else (_zh_num(x) or 0) for x in m.groups())
    return (month, day) if 1 <= month <= 12 and 1 <= day <= 31 else None


# 「每月最後一天」「每個月底」: the 31st, which the store turns into each month's last day.
_MONTH_LAST_DAY_RE = re.compile(r"每\s*(?:個)?\s*月\s*(?:的)?\s*(?:最後一天|最後一日|月底|底)")


def monthly_day(text: str) -> int | None:
    """The day of the month, 1-31. None when none is named."""
    if _MONTH_LAST_DAY_RE.search(text or ""):
        return 31
    m = _MONTHLY_RE.search(text or "")
    if not m:
        return None
    raw = m.group(1)
    day = int(raw) if raw.isdigit() else (_zh_num(raw) or 0)
    return day if 1 <= day <= 31 else None


def _names_recurrence(text: str) -> bool:
    """An explicit repeat beats a date word: 「從明天開始每天…」 is a routine."""
    return bool(_RECURRENCE_RE.search(text or ""))


_CONDITIONAL_RE = re.compile(r"如果|假如|要是|的話|萬一|若是")


_ASKS_HOW_RE = re.compile(
    r"(?:怎麼用|怎麼使用|如何使用|如何用|要怎麼用|怎麼設定?|如何設定|是什麼|什麼意思|"
    r"怎麼操作|怎麼運作|有什麼用|能做什麼|可以做什麼)(?:呢|啊|嗎)?[?？。!！]*$")
_MEMORY_CUE_RE = re.compile(r"記住|記得")
# 「幫我記住：以後回答我短一點」 is a way to answer from now on. It has no 是, so it was
# not a memory statement, and it was booked as a reminder at 01:00 titled 「以後回答我短」.
_STANDING_INSTRUCTION_RE = re.compile(r"以後|從現在開始|從今以後|往後|每次都|一律|不要再")
_ASKS_TO_BE_REMINDED_RE = re.compile(r"提醒|叫我|通知我|跟我說一聲")


_PERIOD_NAMES_THE_DOCUMENT_RE = re.compile(
    r"(?:做|製作|建立|整理|寫|弄|產生|設計|規劃)\s*(?:一)?\s*(?:份|個|張|套)?\s*"
    r"每(?:日|天|週|周|月|季|年)\s*(?:的)?\s*[^，,。\s]{0,6}"
    r"(?:表|報告|報表|計畫|計劃|清單|預算|摘要|紀錄|記錄|檢討|總結|帳)")
_THEN_REMIND_RE = re.compile(r"(?:然後|接著|順便|之後再|再)\s*(?:幫我)?\s*(?:提醒|叫我|通知我)")
_FIRST_JOB_RE = re.compile(r"查|看一下|找|搜|寫|算|整理|翻譯|列出|讀|寄|傳|打開|開啟|下載|做一")


_TIME_FROM_CONTEXT_RE = re.compile(
    r"前一天|前一晚|前兩天|前幾天|那天|當天|那一天|到時候|那之前|之前一天|前一個小時|前一小時|"
    r"提早一天|提前一天|前一週|前一個禮拜|開始前|出發前|之前提醒")


def _does_something_first(text: str) -> bool:
    """Another job comes before 「然後提醒我」 in the same sentence."""
    m = _THEN_REMIND_RE.search(text or "")
    return bool(m and _FIRST_JOB_RE.search(text[:m.start()]))


def is_memory_statement(text: str) -> bool:
    """「記住 X 是 Y」: a fact for the memory, not a time to be reminded at."""
    t = text or ""
    m = _MEMORY_CUE_RE.search(t)
    if not m or _ASKS_TO_BE_REMINDED_RE.search(t) or _names_recurrence(t):
        return False
    rest = t[m.end():]
    return "是" in rest or bool(_STANDING_INSTRUCTION_RE.search(rest))


_REMINDS_SOMEONE_ELSE_RE = re.compile(
    r"提醒(?!我|一下我|自己)(?:一下)?(?:她|他|它|妳|你們|他們|她們|大家|全家|老婆|老公|太太|先生|"
    r"媽媽?|爸爸?|兒子|女兒|小孩|孩子|同事|老闆|主管|客戶|朋友|家人|阿嬤|阿公|奶奶|爺爺|外婆|外公|"
    r"[A-Za-z一-鿿]{1,3}(?:先生|小姐|太太|經理|老師|主任|醫生))"
    r"|(?:傳|寄|發|回)(?:個|一下|一則|一封)?\s*(?:LINE|line|賴|訊息|簡訊|mail|email|信)\s*給")


# An address is not a time: 「打開 http://127.0.0.1:12118/compose 這個發文頁，幫我發一篇…」
# read 「1:12」 as a clock and booked a reminder for 13:12 (2026-10-19). Web addresses,
# IPs, hosts with a port and Windows paths are set aside before anything is parsed and
# put back, unchanged, wherever the sentence is kept.
_ADDRESS_RE = re.compile(
    r"(?:https?|ftp|file)://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+"
    r"|\bwww\.[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+"
    r"|\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?[A-Za-z0-9\-._~/?#=&%]*"
    r"|\blocalhost(?::\d+)?[A-Za-z0-9\-._~/?#=&%]*"
    r"|\b[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+:\d+[A-Za-z0-9\-._~/?#=&%]*"
    r"|\b[A-Za-z]:\\[^\s，。、「」]*", re.IGNORECASE)
_PLACEHOLDERS = "甲乙丙丁戊己庚辛壬癸"


# A helper asked for by what it is (小幫手 / 助手 / 助理 / 專員 / 隊友), or one already made
# named with what it should do (「讓信箱管家…」).
# Making one: 小幫手 by name, or a making verb aimed at an assistant. 請 / 找 / 叫 a
# person, 職責 and 交棒 alone are ordinary words: 「每天早上九點提醒我請助理整理報表」
# and 「明天下午三點提醒我要找專員簽約」 were refused as helpers (review, 2026-11-07).
_HELPER_RE = re.compile(r"小幫手|(?:建立|新增|設|做|弄|安排|一個|一位).{0,8}(?:助手|助理|專員|隊友|管家)"
                        r"|(?:助手|助理|專員|隊友)「")
_REMINDS_ME_RE = re.compile(r"提醒我|叫我|通知我")


def asks_for_a_helper(text: str) -> bool:
    t = text or ""
    if "小幫手" not in t and _REMINDS_ME_RE.search(t):
        return False                    # a reminder that mentions an assistant is a reminder
    if _HELPER_RE.search(t):
        return True
    try:
        from app.routines import helpers

        return any(h["name"] in t for h in helpers.all_helpers())
    except Exception:  # noqa: BLE001 - no helper store is no helper
        return False


def classify(text: str) -> dict[str, Any]:
    """Asked 41-48 times with the same sentence in one turn (the reminder skill's
    precondition, the complexity ladder): inside a turn it is read once (turn_memo).
    Each caller gets its own copy."""
    import copy

    from app.agent import turn_memo

    return copy.deepcopy(turn_memo.once("routine_intent", text, lambda: _classify_whole(text)))


def _classify_whole(text: str) -> dict[str, Any]:
    # 「每個禮拜一」「每個星期五」 are 每禮拜一 / 每星期五 said with 個: every rule below
    # spells the period without it, and the weekly report was booked once (2026-11-05).
    t = re.sub(r"每\s*個\s*(?=週|周|星期|禮拜)", "每", (text or "").strip())
    if not t:
        return {"kind": None}
    found = _ADDRESS_RE.findall(t)
    if found and len(found) <= len(_PLACEHOLDERS):
        marks = {f"〔{_PLACEHOLDERS[i]}〕": a for i, a in enumerate(found)}
        masked = t
        for mark, address in marks.items():
            masked = masked.replace(address, mark, 1)
        out = _classify(masked)

        def back(value):
            if isinstance(value, str):
                for mark, address in marks.items():
                    value = value.replace(mark, address)
            return value

        return _with_something_to_do({k: back(v) for k, v in out.items()})
    return _with_something_to_do(_classify(t))


# What is left of a reminder once the time and the cue words are gone, when nothing was
# named: 「明天晚上七點提醒我」 was booked as 「例行任務」, 「以7點準時提醒我」 as 「以準時提醒我」
# (replay of the owner's requests, 2026-11-07). A time alone is an alarm (「十分鐘後叫我」 is
# booked on purpose): it is named for what it is.
_NOTHING_NAMED_RE = re.compile(r"^(?:例行任務|以|在|於|準時|按時|到時|到時候|的時候|時|一下|再|就|喔|哦|啊|吧|了|，|,|。|\s)*"
                               r"(?:提醒我|提醒|叫我|通知我)?(?:一下|喔|哦|啊|吧|了|，|,|。|\s)*$")


def _with_something_to_do(out: dict[str, Any]) -> dict[str, Any]:
    if str(out.get("kind") or "").startswith("create") and _NOTHING_NAMED_RE.match(str(out.get("title") or "")):
        return {**out, "title": "時間到了"}
    return out


def _classify(t: str) -> dict[str, Any]:
    # A skill's NAME can contain 例行任務 - 「幫我安裝行程與例行任務管家」 was booked as a
    # daily 09:00 job called 「安裝行程與任務管家」. Installing a capability is not
    # scheduling one.
    from app.agent import completion_claim

    if completion_claim.asks_to_install_a_skill(t):
        return {"kind": None, "reason": "skill_install_not_a_routine"}
    # 「這個網頁有貨就通知我」「每小時看一下這頁有沒有降價」: a page watcher (watch_page),
    # compared locally, not a routine that would run the whole agent every hour.
    from app.routines import watchers

    if watchers.asks_to_watch(t):
        return {"kind": None, "reason": "watch_a_page_not_a_routine"}
    # 「每天幫我的粉專發布一篇…」「幫我經營 FB 粉專…」: a standing social assignment
    # (app/assignments), never a second booking beside it.
    from app.assignments import intent as _assignment_intent

    if _assignment_intent.hands_over(t):
        return {"kind": None, "reason": "standing_assignment_not_a_routine"}
    # 「幫我建立一個叫信箱管家的小幫手，每天早上八點…」 is a named helper with a duty and
    # a memory of its runs (helper_create), not a bare daily routine (2026-11-06).
    if asks_for_a_helper(t):
        return {"kind": None, "reason": "named_helper_not_a_routine"}
    # 「把下班提醒這個技能刪掉」 was booked as a DAILY 09:00 reminder named after itself:
    # the skill's name contains 提醒, and 刪掉 is not a stop cue here. Managing a skill
    # is not scheduling anything.
    if "技能" in t and re.search(r"刪|移除|拿掉|停用|關掉|卸載|安裝|改名|教你|學", t):
        return {"kind": None, "reason": "skill_management_not_a_routine"}
    # An appointment is not a reminder: 「下週三下午三點跟王經理開會，幫我排進行程，
    # 前30分鐘提醒我」 was booked as a 15:00 reminder titled with the whole sentence.
    # The calendar tools store the meeting and book the reminder 30 minutes before.
    if _NAMES_THE_CALENDAR_RE.search(t):
        return {"kind": None, "reason": "calendar_event"}
    # 「如果明天會下雨就提醒我帶傘」 is a decision first and a reminder second. Booking
    # it here would remind every time, rain or not; the loop can look, then decide,
    # then book with reminder_create.
    if _CONDITIONAL_RE.search(t):
        return {"kind": None, "reason": "conditional_reminder"}
    # 「查一下明天天氣，然後提醒我早上七點帶傘」 is two jobs. Booked here, the weather was
    # never looked up and the reminder read 「查一下天氣，然後提醒我帶傘」. The loop can
    # do the first part and book the second with reminder_create.
    if _does_something_first(t):
        return {"kind": None, "reason": "compound_request"}
    # A reminder 小言 books is for the OWNER. 「幫我傳LINE給老婆提醒她明天早上八點帶孩子
    # 去打疫苗」 was booked as the owner's 08:00 reminder and the message was never sent:
    # 提醒 followed by someone else is what the message to them says.
    if _REMINDS_SOMEONE_ELSE_RE.search(t):
        return {"kind": None, "reason": "reminds_someone_else"}
    # 「幫我做一份每月預算表 Excel」 was booked as a recurring job: 每月 there says what
    # kind of sheet it is, not when to make it. A period word that sits between 「做一份」
    # and a document noun names the document; the request is to make one, now.
    if _PERIOD_NAMES_THE_DOCUMENT_RE.search(t) and not names_a_clock_time(t):
        return {"kind": None, "reason": "period_names_the_document"}
    # 「好啊，前一天晚上提醒我」 answers an offer about a dentist visit the day after
    # tomorrow. The time is relative to what was said before, which this parser cannot
    # see, so it asked 「大概多久之後？」 and titled the reminder 「好啊，前一天晚上提醒我」.
    # Such a request belongs to the model, which has the conversation.
    if _TIME_FROM_CONTEXT_RE.search(t):
        return {"kind": None, "reason": "time_depends_on_context"}
    # 「提醒功能怎麼用」 asks about the feature. It was booked as a reminder with no
    # time, asked 「大概多久之後？」, and a later 「晚上九點」 booked 「功能怎麼用」.
    if _ASKS_HOW_RE.search(t):
        return {"kind": None, "reason": "question_about_the_feature"}
    # 「幫我記住我老婆生日是 3 月 15 日」 is a fact to keep. It was booked as a one-off
    # reminder titled 「我老婆生日是」, because 記住 is a create cue and 3 月 15 日 a
    # date. Remembering is the memory's job; it is a reminder only when the sentence
    # also asks to be reminded.
    if is_memory_statement(t):
        return {"kind": None, "reason": "memory_statement_not_a_reminder"}
    # A stop word beside the name of a routine that exists is a request to stop it.
    # 「交週報 不用做」 - the very phrasing the routine list tells people to use - named
    # no 排程/例行 noun and was not recognised; 「把交週報那個提醒取消」 searched for
    # 「把交週報那個」 and found nothing.
    named = _existing_routine_named_in(t) if any(cue in t for cue in _STOP_CUES) else ""
    if named and _stops_the_named_routine(t, named):
        return {"kind": "disable", "query": named}
    if _is_disable(t):
        query = _cleanup_stop_query(t)
        # 「把剛剛那個提醒取消」 (2026-10-25) searched for a routine named 「剛剛」 and found
        # none, two seconds after the reminder was made. Pointing back at the one just
        # made, with nothing else named, means that one.
        if _POINTS_AT_THE_LAST_RE.fullmatch(query or "") and _NAMES_A_ROUTINE_RE.search(t):
            return {"kind": "disable", "query": "", "latest": True}
        return {"kind": "disable", "query": query}
    if is_list_query(t):
        return {"kind": "list"}
    # A time with no repeat named is ONE moment. 「下午三點提醒我打電話給客戶」
    # was booked as a DAILY job at 15:00 - a standing order the user never asked
    # for, firing every afternoon forever. Every phrasing that must stay daily says
    # so out loud (每天/每週), so requiring that is safe and matches what people mean.
    if _is_create(t) and not _names_recurrence(t) \
            and (names_a_one_off_time(t) or names_a_clock_time(t)
                 or names_a_relative_time(t)):
        # Said once, for one moment. Declining was right - booking it daily would
        # have fired every afternoon forever - but nothing else picked it up, so a
        # single reminder simply could not be made. It can now.
        from app.agent import one_off_time

        when = one_off_time.resolve(t)
        if when['at'] is not None:
            return {
                'kind': 'create_once',
                'run_at': when['at'],
                # The moment actually booked. extract_time reads 「半小時後」 as its 09:00
                # default and a bare 三點 as 03:00, so the two could disagree.
                'time_local': when['at'].strftime('%H:%M'),
                'instruction': _cleanup_instruction(t),
                'title': _title_from_text(t),
                'requires_confirmation': False,
                'auto_run_allowed': True,
            }
        return {'kind': None, 'reason': when['reason']}
    # A 記 cue carries no schedule of its own. 「幫我記一下這個電話 0912345678」 became a
    # DAILY job at 09:00 - a note is not a routine, and 小言 has no notebook.
    if _NOTE_CUES_RE.search(t) and not _names_recurrence(t) \
            and not (names_a_clock_time(t) or names_a_one_off_time(t)
                     or names_a_relative_time(t)):
        return {"kind": None, "reason": "note_without_a_time"}
    # 「每週一提醒我開會」 was booked as a DAILY 09:00 job, and 「每個月一號繳房租」 too:
    # once-a-week and once-a-month requests fired seven and thirty times as often as
    # they were asked for. Both name their period out loud, so both are read here.
    if _is_create(t):
        times = [_as_people_mean_it(t, c) for c in extract_times(t)]
        clock = _as_people_mean_it(t, extract_time(t))
        yearly = yearly_date(t)
        if yearly is not None:
            return {
                "kind": "create_yearly",
                "month": yearly[0], "day": yearly[1],
                "time_local": clock,
                "instruction": _cleanup_instruction(t),
                "title": _title_from_text(t),
                "requires_confirmation": False,
                "auto_run_allowed": True,
            }
        days, a, b = weekly_span(t)
        weekday = days[0] if days else weekly_day(t)
        if weekday is not None:
            if days:
                # The clock is read without the words that named the days: 「每週一三點」.
                said = t[:a] + " " + t[b:]
                times = [_as_people_mean_it(t, c) for c in extract_times(said)]
                clock = _as_people_mean_it(t, extract_time(said))
            return {
                "kind": "create_weekly",
                "weekday": weekday,
                "weekdays": days or [weekday],
                "times_local": times if len(times) > 1 else [],
                "time_local": clock,
                "instruction": _cleanup_instruction(t),
                "title": _title_from_text(t),
                "requires_confirmation": False,
                "auto_run_allowed": True,
            }
        day = monthly_day(t)
        if day is not None:
            return {
                "kind": "create_monthly",
                "day_of_month": day,
                "time_local": clock,
                "instruction": _cleanup_instruction(t),
                "title": _title_from_text(t),
                "requires_confirmation": False,
                "auto_run_allowed": True,
            }
        # Every day at 09:00 was the default for a request that named neither a time
        # nor a repeat - a standing order nobody asked for. Without 每天 it is asked
        # when instead (the same honest question as 「待會提醒我」).
        if not _names_recurrence(t):
            return {"kind": None, "reason": "vague_time"}
        # 「每月幫我整理發票」 names a month but no day, and became a DAILY job - thirty
        # runs for every one asked for. Which day is asked, not guessed.
        # Not 「vague_time」: that question asks how many minutes from now.
        if _WEEK_OR_MONTH_RE.search(t) and not _DAILY_WORD_RE.search(t):
            return {"kind": None, "reason": "period_without_a_day"}
        return {
            "kind": "create_daily",
            "times_local": times if len(times) > 1 else [],
            "time_local": clock,
            "instruction": _cleanup_instruction(t),
            "title": _title_from_text(t),
            "requires_confirmation": False,
            "auto_run_allowed": True,
        }
    return {"kind": None}


# A question about what is booked. 「明天有什麼提醒嗎？」 matched none of the list cues,
# then read as a request (提醒 + 明天) and booked a reminder called 「有什麼提醒嗎？」 for
# 9 a.m. - asking what is scheduled scheduled something. The question shape is what
# tells it apart from 「提醒我查看信箱」, which must stay a request.
_ASKS_WHATS_BOOKED_RE = re.compile(
    r"(?:有什麼|有沒有|有哪些|還有|幾個|哪幾個)[^，。,]{0,4}(?:提醒|行程|排程|鬧鐘|待辦)[^，。,]{0,3}(?:嗎|呢|[?？]|$)"
    r"|(?:提醒|行程|排程|待辦)(?:有哪些|有什麼|有幾個|還有幾個)")


_NAMES_THE_CALENDAR_RE = re.compile(
    r"排進(?:行程|行事曆|日曆)|(?:加|記|放|寫)(?:到|進|入)(?:行程|行事曆|日曆)|行事曆|行程表|排(?:個|一下)?行程"
    r"|(?:有什麼|有哪些|有沒有|什麼)行程|行程(?:有哪些|有什麼)")


def is_list_query(text: str) -> bool:
    t = (text or "").strip()
    if not t or len(t) > 36:
        return False
    # 「我下週有什麼行程」 is the calendar's question (it lists the reminders too).
    if _NAMES_THE_CALENDAR_RE.search(t):
        return False
    if any(cue in t for cue in _STOP_CUES):
        return False
    if _ASKS_WHATS_BOOKED_RE.search(t):
        return True
    return any(noun in t for noun in _ROUTINE_NOUNS) and any(cue in t for cue in _LIST_CUES)


def _opens_with_a_remember_request(text: str) -> bool:
    """Does this message START by asking 小言 to remember something?"""
    from app.agent import user_memory

    match = user_memory._STORE_REQUEST_RE.search(text or "")
    return bool(match) and match.start() <= 4


def _is_disable(text: str) -> bool:
    t = text or ""
    if not any(cue in t for cue in _STOP_CUES):
        return False
    # 「提醒我不要忘記喝水」 is a reminder being asked for; its 不要 is the content.
    if _asks_to_be_reminded(t):
        return False
    # 「記住我平常都用 Excel 不用 Word」 was answered 「我沒有找到符合的例行任務」. 記住 is a
    # create cue and 不用 is a stop cue, so a thing to remember read as a routine to
    # switch off — the 不用 was part of the CONTENT, not a command about a routine.
    # A message that opens by asking to remember something, and never names a
    # routine, is not a routine command.
    if _opens_with_a_remember_request(t) and not any(noun in t for noun in _ROUTINE_NOUNS):
        return False
    return any(noun in t for noun in _ROUTINE_NOUNS + _CREATE_CUES)


def _asks_to_run_a_flow(text: str) -> bool:
    """「跑週報流程」 is a thing to do, so it can be the WHAT half of a routine.

    _ASSIST_CUES is a verb whitelist, and 跑 is not on it — for good reason, since
    「每天跑步三公里」 would otherwise be booked as a standing order. Naming a flow to
    run is unambiguous in a way a bare verb is not, so that is what is recognised
    here rather than the verb.
    """
    from app.agent import flow_intent

    try:
        return flow_intent.classify(text or "").get("kind") == flow_intent.RUN
    except Exception:  # noqa: BLE001 - a classifier hiccup must not decide the turn
        return False


# ── Command shape ────────────────────────────────────────────────────────────
# A schedule word plus a helper word anywhere used to book a permanent daily job:
# 「幫我寫一段每天提醒員工打卡的公告」 (a writing request), 「我每天早上八點都會幫我
# 女兒整理書包」 (a statement about the user's day) and 「我媽每天早上都提醒我吃早餐」
# (a statement about someone else) were all booked. A routine is created only when
# the sentence ASKS 小言 to remind or do something on a schedule.

# Writing something whose subject happens to be a schedule: the verb that makes
# content comes before the schedule/remind words, and a content noun follows.
_WRITES_CONTENT_RE = re.compile(
    r"(?:寫|擬|撰寫|起草|草擬|做|製作|設計|編|產生|生成|想)(?:一|個|份|篇|段|張|則|封|些|幾)*"
    r"[^，。,.!?！？]{0,24}?"
    r"(?:公告|文案|通知|貼文|文章|郵件|信件|email|海報|標語|訊息|簡訊|告示|說明|範本|模板|"
    r"草稿|腳本|講稿|口號|布告|公文|短文|詩|歌詞|標題|提醒單|提醒卡)", re.I)
_SCHEDULE_WORD_RE = re.compile(r"每|例行|排程|定時|固定|提醒|記一下|記得|記住|\d{1,2}\s*[點:：]|"
                               + _NOT_AN_HOUR + r"[一二兩三四五六七八九十]點")
# A sentence about somebody (or about the user's own habits) rather than to 小言.
_THIRD_PARTY_OPENER_RE = re.compile(
    r"^(?:我(?:媽|爸|媽媽|爸爸|老婆|老公|太太|先生|女兒|兒子|女友|男友|家人|同事|老闆|主管|阿嬤|阿公|奶奶|爺爺|哥|姊|姐|弟|妹)"
    r"|他們?|她們?|老闆|主管|同事|我們公司|公司|學校|老師)")
_FIRST_PERSON_OPENER_RE = re.compile(r"^我(?:們)?(?!要|想|希望|需要|請|拜託|麻煩)")
# Asking 小言. 幫我 followed by a person is helping that person, not a request.
_FAMILY = (r"(?:女兒|兒子|老婆|老公|太太|先生|媽|爸|媽媽|爸爸|小孩|孩子|家人|同事|老闆|朋友|"
           r"阿嬤|阿公|奶奶|爺爺|哥|姊|姐|弟|妹)")
_ASKS_XIAOYAN_RE = re.compile(
    r"提醒我|叫我|通知我|跟我說|告訴我|提醒一下|小言|你|請|麻煩|拜託|"
    rf"幫我(?!{_FAMILY})|幫忙|設(?:一個|個)?(?:提醒|鬧鐘|排程)|排(?:一個|個)?(?:提醒|排程|進)")
# Clause start: the beginning of the sentence or right after a comma.
_CLAUSE_ASK_RE = re.compile(
    r"(?:^|[，,。；;]\s*)(?:那|就|也|再|請|麻煩)?(?:提醒我|叫我|通知我|幫我(?!" + _FAMILY
    + r")|請你|你|小言)")


def writes_content(text: str) -> bool:
    """「幫我寫一段每天提醒員工打卡的公告」: the schedule is the content's subject."""
    t = text or ""
    m = _WRITES_CONTENT_RE.search(t)
    if not m:
        return False
    first_schedule = _SCHEDULE_WORD_RE.search(t)
    return first_schedule is None or m.start() <= first_schedule.start()


def is_a_statement(text: str) -> bool:
    """A sentence about the user's day or someone else's habit, not a request."""
    t = (text or "").strip()
    t = re.sub(r"^(?:其實|對了|欸|嗯|話說)[，,\s]*", "", t)
    if _THIRD_PARTY_OPENER_RE.match(t):
        # 「我媽每天早上都提醒我吃早餐」 - 提醒我 belongs to 我媽. Only a request that
        # starts its own clause (「…，提醒我」) or addresses 小言 counts.
        return not _CLAUSE_ASK_RE.search(t)
    if _FIRST_PERSON_OPENER_RE.match(t):
        return not _ASKS_XIAOYAN_RE.search(t)
    return False


def _is_create(text: str) -> bool:
    t = text or ""
    if _looks_like_pasted(t):
        return False
    if writes_content(t) or is_a_statement(t):
        return False
    head = t[:_COMMAND_HEAD]
    has_schedule = (any(cue in head for cue in _CREATE_CUES if cue not in _PERIOD_WORDS)
                    or bool(re.search(r"\d{1,2}\s*點|\d{1,2}\s*[:：]\s*\d{2}(?!\d)", head))
                    or _period_schedules_the_request(t))
    # 「明早七點叫我起床」 / 「十分鐘後叫我」 named no create cue and went to the model.
    # 叫我 is a reminder only beside a time: 「以後叫我老闆」 is a name, not an alarm.
    if not has_schedule and "叫我" in head and (
            names_a_clock_time(t) or names_a_relative_time(t) or names_a_one_off_time(t)):
        has_schedule = True
    if not has_schedule:
        return False
    return (any(cue in t for cue in _ASSIST_CUES) or _asks_to_run_a_flow(t) or _posts_to_a_platform(t)
            or _names_a_taught_skill(t))


def _names_a_taught_skill(text: str) -> bool:
    """「每天早上九點做烤肉報名表」 where 烤肉報名表 is a skill the owner taught (a
    demonstration, 2026-11-07): the reply after teaching says that is how to book it."""
    try:
        from app.skills import runtime as skill_runtime

        return skill_runtime.triggered_skill(text) is not None
    except Exception:  # noqa: BLE001 - a broken skill folder must not break booking
        return False


def _posts_to_a_platform(text: str) -> bool:
    """「每天早上九點在脆發一篇房地產新聞」, 「每週一早上10點發一篇IG」: a post on a named
    platform is work 小言 does at that time. Only 「幫我…」 phrasings had been booked;
    these went to the model and nothing was scheduled (2026-10-19)."""
    from app.agent import publish_intent

    return bool(publish_intent.detect_platform(text)) and publish_intent.classify(text).get("level") in (
        publish_intent.PUBLISH, publish_intent.SCHEDULE)


# What follows 提醒我 decides who does the thing. 「提醒我看天氣」 is a briefing - 小言
# fetches the weather and says it. 「提醒我吃藥」 is something only the person can do,
# and it was booked as 「每天 08:00 我會直接執行：吃藥」: at eight the agent would have
# been handed 「吃藥」 to carry out, and nobody would have been reminded of anything.
_REMINDER_RE = re.compile(r"(?:提醒我|叫我|提醒) *(?:要|去|記得)? *(.+)$")
_FETCH_VERBS = ("看", "查", "聽", "讀", "念", "唸", "播", "報", "整理", "搜尋", "告訴我", "跟我說", "說")


def reminder_task(text: str) -> str:
    """The thing to be reminded of, or '' when 小言 is meant to fetch or do it."""
    match = _REMINDER_RE.search(text or "")
    if not match:
        return ""
    task = match.group(1).strip(" 。.!！~～")
    if not task or task.startswith(_FETCH_VERBS):
        return ""
    return task


def _looks_like_pasted(text: str) -> bool:
    return len([b for b in re.split(r"\n\s*\n", text or "") if b.strip()]) >= 2


def _zh_num(s: str) -> int | None:
    from app.agent import zh_numbers

    return zh_numbers.to_int(s)


def extract_time(text: str) -> str:
    from app.agent import one_off_time

    # A range starts at its first time (「每天下午2-4點」 was 04:00), as for a one-off.
    t = one_off_time._normalise(text or "")
    # The period counts with a colon too: 「晚上8:30」 was booked at 08:30 and 「下午2:00」 at
    # 02:00 - a 「每天晚上8:30提醒我吃藥」 would ring in the morning (2026-11-09).
    m = _COLON_CLOCK_RE.search(t)
    if m:
        return _fmt(_hour_of_day(_period(m.group(1)), int(m.group(2))), int(m.group(3)))

    m = _HOUR_RE.search(t)
    if m:
        prefix = _period(m.group(1))
        hour = _zh_num(m.group(2))
        if hour is not None:
            minute_raw = (m.group(3) or "").replace("分", "").strip()
            minute = 30 if minute_raw == "半" else (_zh_num(minute_raw) or 0) if minute_raw else 0
            return _fmt(_hour_of_day(prefix, hour), minute)

    if "早上" in t or "上午" in t:
        return "09:00"
    if "中午" in t:
        return "12:00"
    if "下午" in t:
        return "15:00"
    if "晚上" in t:
        return "20:00"
    return "09:00"


# The period words people put before an hour. 凌晨 / 半夜 were missing, so
# 「明天凌晨12點半」 read as a bare 12點半 - half past noon.
# 今晚 / 明晚 / 今早 / 明早 were missing too: 「今晚八點提醒我倒垃圾」 was booked for 08:00.
_HOUR_RE = re.compile(
    r"(上午|早上|清晨|凌晨|半夜|深夜|下午|傍晚|晚上|中午|今晚|明晚|今早|明早)?\s*"
    + _NOT_AN_HOUR + r"([0-9一二兩三四五六七八九十]{1,3})\s*點\s*(半|[0-9一二兩三四五六七八九十]{1,3}\s*分?)?")
_COLON_CLOCK_RE = re.compile(
    r"(上午|早上|清晨|凌晨|半夜|深夜|下午|傍晚|晚上|中午|今晚|明晚|今早|明早)?\s*(\d{1,2})\s*[:：]\s*(\d{1,2})")
_NIGHT_PERIODS = ("晚上", "半夜", "深夜")
_PERIOD_ALIASES = {"今晚": "晚上", "明晚": "晚上", "今早": "早上", "明早": "早上"}


def _period(word: str) -> str:
    return _PERIOD_ALIASES.get(word or "", word or "")


def _hour_of_day(prefix: str, hour: int) -> int:
    """The 24-hour clock hour for 「<period> N 點」.

    晚上/半夜/深夜 12點 is midnight - 00:00 at the END of that evening - not noon, and
    凌晨 12點 is the 00 hour too (凌晨12點半 = 00:30). Which DAY a midnight falls on is
    `clock_rolls_to_next_day`'s question, not this one's."""
    if hour == 12 and prefix in _NIGHT_PERIODS + ("凌晨",):
        return 0
    if prefix in ("下午", "傍晚", "晚上") and hour < 12:
        return hour + 12
    if prefix in ("半夜", "深夜") and 6 <= hour < 12:
        return hour + 12                       # 深夜十一點 = 23:00
    if prefix == "中午" and hour < 11:
        return hour + 12
    return hour


def clock_rolls_to_next_day(text: str) -> bool:
    """True when the named clock is the midnight that ENDS the named day.

    「今天晚上12點」 is 00:00 tomorrow; booked on today's date it was already in the
    past (or, before the hour fix, noon). 凌晨12點 starts its day, so it does not roll."""
    m = _HOUR_RE.search(text or "")
    if not m or _period(m.group(1)) not in _NIGHT_PERIODS:
        return False
    return _zh_num(m.group(2)) == 12


_WAKING_RE = re.compile(r"起床|叫醒|醒來|叫我起來")


def _as_people_mean_it(text: str, clock: str) -> str:
    """One to five with no period is the afternoon, as for a one-off (one_off_time): 「每天三點
    提醒我喝水」 was booked at 03:00 every night (2026-11-09). Someone who means the small
    hours says 凌晨; waking up is the exception (「每天五點叫我起床」)."""
    from app.agent import one_off_time

    hh, mm = (int(x) for x in clock.split(":"))
    if 1 <= hh <= 5 and not one_off_time._PERIOD_WORDS_RE.search(text or "")             and not _WAKING_RE.search(text or ""):
        return _fmt(hh + 12, mm)
    return clock


def extract_times(text: str) -> list[str]:
    """Every clock time named, in order (「每天早上八點和晚上八點」 → 08:00, 20:00); a range
    counts once, at its start. [] when none is named."""
    from app.agent import one_off_time

    t = one_off_time._normalise(text or "")
    found: list[tuple[int, str]] = []
    for m in _COLON_CLOCK_RE.finditer(t):
        found.append((m.start(), _fmt(_hour_of_day(_period(m.group(1)), int(m.group(2))), int(m.group(3)))))
    taken = [(m.start(), m.end()) for m in _COLON_CLOCK_RE.finditer(t)]
    period = ""
    for m in _HOUR_RE.finditer(t):
        if any(a <= m.start() < b for a, b in taken):
            continue
        hour = _zh_num(m.group(2))
        if hour is None:
            continue
        # 「早上八點和十點」: a later hour with no period of its own keeps the last one.
        period = _period(m.group(1)) or period
        minute_raw = (m.group(3) or "").replace("分", "").strip()
        minute = 30 if minute_raw == "半" else (_zh_num(minute_raw) or 0) if minute_raw else 0
        found.append((m.start(), _fmt(_hour_of_day(period, hour), minute)))
    out: list[str] = []
    for _, clock in sorted(found):
        if clock not in out:
            out.append(clock)
    return out


def _fmt(hour: int, minute: int) -> str:
    hour = max(0, min(23, hour))
    minute = max(0, min(59, minute))
    return f"{hour:02d}:{minute:02d}"


# 「我要建立一個工作流：每天早上九點查天氣跟新聞給我」 was stored with its wrapper, so
# every morning the instruction handed to the agent began 「建立一個工作流」 - a request to
# make the routine again, not to do what it is for. The wrapper names the container.
_ROUTINE_WRAPPER_RE = re.compile(
    r"^(?:我要|我想|幫我|請|麻煩)?\s*(?:建立|新增|做|設定|設|開|加)\s*(?:一個|個)?\s*"
    r"(?:工作流程|工作流|例行任務|排程|流程|自動化|定時任務)\s*[：:，,、]?\s*")


def _cleanup_instruction(text: str) -> str:
    t = _ROUTINE_WRAPPER_RE.sub("", (text or "").strip())
    return re.sub(r"\s+", " ", t)


_POINTS_AT_THE_LAST_RE = re.compile(
    r"(?:剛剛|剛才|方才|上一個|前一個|最新|最近|剛設|剛剛設|剛才設|剛建立|剛剛建立|剛剛排|剛排)?"
    r"(?:的|那個|這個|那筆|這筆)?\s*")
_NAMES_A_ROUTINE_RE = re.compile(r"提醒|鬧鐘|任務|排程|例行")


def _cleanup_stop_query(text: str) -> str:
    t = text or ""
    for cue in _STOP_CUES:
        t = t.replace(cue, " ")
    for cue in _ROUTINE_NOUNS + _CREATE_CUES:
        t = t.replace(cue, " ")
    # The words around the name are not part of it: 把 / 將 / 那個 / 這個 / 的 / 了.
    t = re.sub(r"^\s*(?:請|幫我|麻煩)?\s*(?:把|將)", " ", t)
    t = re.sub(r"(?:那個|這個|那些|這些|的|了|吧|喔)(?=\s|$)", " ", t)
    return re.sub(r"\s+", " ", t).strip(" ，,。")


_HARD_STOP_CUES = ("取消", "停用", "停止", "刪除", "關掉")
_SOFT_STOP_CUES = ("不用", "不要", "不做")
# 「不用再提醒我」 stops; 「提醒我不要忘記喝水」 asks. The 不要 before 提醒我 is about the
# reminding, the 不要 after it is part of what to be reminded of.
_STOP_REMINDING_RE = re.compile(r"(?:不用|不要|別|不必)(?:再)?(?:提醒|叫)我")


def _asks_to_be_reminded(text: str) -> bool:
    t = text or ""
    if _STOP_REMINDING_RE.search(t) or any(cue in t for cue in _HARD_STOP_CUES):
        return False
    # Only a request to BE reminded. 記住 is left to _opens_with_a_remember_request:
    # in 「記住的那個任務不用做了」 it names which task, and the sentence is a stop.
    return bool(re.search(r"提醒我|叫我", t))


def _stops_the_named_routine(text: str, title: str) -> bool:
    """「交週報 不用做」 stops it; 「提醒我不要忘記喝水」 asks for a reminder about 喝水.

    A request to be reminded is never a stop. 取消／停用／刪除 stop from anywhere in
    the sentence; 不用／不要 only when they come after the routine's name, as a
    comment on it rather than part of what to remember.
    """
    t = text or ""
    if _asks_to_be_reminded(t):
        return False
    if any(cue in t for cue in _HARD_STOP_CUES) or _STOP_REMINDING_RE.search(t):
        return True
    after = t.split(title, 1)[1] if title in t else ""
    return any(cue in after for cue in _SOFT_STOP_CUES)


def _existing_routine_named_in(text: str) -> str:
    """The title of an enabled routine that this message names, or ''."""
    try:
        from app.routines import store

        titles = [str(r.get("title") or "").strip() for r in store.list_routines()
                  if r.get("enabled", True)]
    except Exception:  # noqa: BLE001 - a store hiccup must not decide the turn
        return ""
    named = [title for title in titles if len(title) >= 2 and title in (text or "")]
    return max(named, key=len) if named else ""


def _title_from_text(text: str) -> str:
    # The thing to be reminded of follows 提醒我 / 叫我: 「一個半小時後提醒我關火」 was titled
    # 「一個提醒我關火」 and 「月底下午三點提醒我繳房租」 「月底提醒我繳房租」 - this function strips
    # time words by its own patterns, which lag behind the time parser (2026-11-09). What
    # comes before 提醒我 is the when; only a time inside what follows still needs taking out.
    task = reminder_task(text)
    if len(task.strip()) >= 2:
        text = task
    t = _cleanup_instruction(text)
    t = _ROUTINE_WRAPPER_RE.sub("", t.strip())
    # 「那你明天早上提醒我帶傘」 was titled 「那你早上提醒我帶傘」.
    t = re.sub(r"^(?:那就|那麼|那)?\s*(?:你)?\s*(?=明天|後天|今天|今晚|提醒|每|下|這|[0-9一二兩三四五六七八九十])", "", t)
    t = re.sub(r"^(請你|幫我|小言[,，]?)", "", t).strip()
    # The lead time says WHEN to remind, not what: 「…開會，提早 30 分鐘提醒我」 was
    # titled with the whole clause and read back as the thing to be reminded of.
    t = re.sub(r"[，,]? *(?:提早|提前|早) *(?:[0-9]{1,3}|[一兩二三四五六七八九十半]{1,3}) *"
               r"(?:分鐘|分|小時|鐘頭)(?:提醒我|叫我|通知我|跟我說)?", "", t)
    t = re.sub(r"^我要", "", t).strip()
    t = re.sub(r"(大後天|後天|明天|明日|明早|明晚|今天|今晚|今日|稍後|等一下|待會)", "", t)
    t = _WEEKLY_MULTI_RE.sub("", t)
    t = _WEEKLY_RE.sub("", t)
    t = _YEARLY_RE.sub("", t)
    t = _MONTH_LAST_DAY_RE.sub("", t)
    t = _MONTHLY_RE.sub("", t)
    t = re.sub(r"平日|工作日|上班日|每\s*(?:個)?\s*(?:週|周)末|每一?年", "", t)
    t = re.sub(r"(下|這|本)?\s*(?:週|周|星期|禮拜)\s*[一二三四五六日天]", "", t)
    t = re.sub(r"(?:(?:中華)?民國\s*)?\d{2,4}\s*[/\-.]\s*\d{1,2}\s*[/\-.]\s*\d{1,2}"
               r"|(?:(?:中華)?民國\s*|西元\s*)?(?:\d{2,4}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*[日號]?", "", t)
    t = re.sub(r"(?:\d{1,3}(?:\.\d+)?|[0-9一兩二三四五六七八九十]{1,3}|半)\s*(?:個)?\s*(?:半)?\s*"
               r"(?:分鐘|分|小時|鐘頭|個月|月|天|日|週|周|星期|禮拜)"
               r"\s*(?:後|之後|以後)", "", t)
    t = re.sub(r"(?:這個|本|下下個|下個)?\s*(?:月\s*)?月(?:底|初|中)|年底", "", t)
    t = re.sub(r"(每天|每日|例行|排程|定時|固定)", "", t)
    # 凌晨 / 清晨 / 半夜 / 深夜 / 傍晚 were missing: 「明天凌晨一點提醒我」 was titled 「凌晨提醒我」.
    t = re.sub(r"(上午|早上|清晨|凌晨|半夜|深夜|下午|傍晚|晚上|中午)?\s*" + _NOT_AN_HOUR
               + r"[0-9一二兩三四五六七八九十]{1,3}\s*點\s*(半|[0-9一二兩三四五六七八九十]{1,3}\s*分?)?", "", t)
    t = re.sub(r"\d{1,2}\s*[:：]\s*\d{1,2}", "", t)
    t = re.sub(r"(記一下|記得|記住)", "", t)
    # Repeat until nothing more comes off: the cues sit in front of each other
    # («幫我記一下 明天下午三點要跟王先生…» left a leading 要 once the time was gone),
    # and a single pass in a fixed order can only strip whichever happened to be first.
    for _ in range(3):
        # 「幫我把那個報告的截止日期記一下」: 把 / 那個 lead the object, they are not it.
        # 「我要你每天早上十點幫我發最新的新聞」 was titled 「你幫我發最新的新聞」.
        stripped = re.sub(r"^(提醒我|提醒|叫醒我|叫我|通知我|你(?=幫我|要幫)|幫我|跟我說|告訴我|播報|我要|要|記|把|那個\s*|早上|上午|中午|下午|傍晚|晚上|凌晨)",
                          "", t).strip(" ，,。")
        if stripped == t:
            break
        t = stripped
    return (t or "例行任務")[:40]
