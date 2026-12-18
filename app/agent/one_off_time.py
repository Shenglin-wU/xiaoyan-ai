"""Resolve a one-time instant from ordinary Chinese.

Standing routines have worked for a while; a single future reminder had no
mechanism at all. 「明天早上九點提醒我看謄本」 was declined by
``routine_intent`` with reason ``one_off_not_a_routine`` — correctly, because
booking it as a daily job would have fired every morning forever — and then
nothing picked it up. The scheduler, the store and the ``schedule_type``
column were all already there. What was missing is this: turning 明天早上九點
into an actual instant.

Pure and offline. The clock half is delegated to ``routine_intent.extract_time``
so there is one place that knows 下午兩點半 means 14:30. This module only adds
the day.

Deliberately conservative: 等一下 / 待會 name no amount and no clock, so they
resolve to nothing and the caller asks. Guessing ten minutes would be inventing
the user's intent, and a reminder that arrives at the wrong time is worse than a
question.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Optional

DEFAULT_TZ = "Asia/Taipei"

_DAY_OFFSETS: tuple[tuple[str, int], ...] = (
    ("大後天", 3), ("後天", 2), ("明天", 1), ("明日", 1), ("明早", 1), ("明晚", 1),
    ("今天", 0), ("今晚", 0), ("今日", 0), ("稍晚", 0),
)

_WEEKDAYS = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}

# 「一個半小時後」 was 30 minutes and 「1.5小時後」 five hours (2026-11-09): the amount takes a
# decimal and a 「個半」 (group 2) on top of the whole number.
_REL_RE = re.compile(
    r"(?:大概|大約|約|差不多|再)?\s*"
    r"(\d{1,3}(?:\.\d+)?|[一兩二三四五六七八九十]{1,3}|半)\s*(?:個)?\s*(半)?\s*"
    r"(分鐘|分|小時|鐘頭)\s*"
    r"(?:後|之後|以後|左右|上下)")
# The same amount with an approximator in FRONT and nothing behind: 「大概十分鐘」.
# 「大約 2 分鐘的影片」 is how long a thing is, not when: followed by 的 / 長 it is a length.
_REL_APPROX_RE = re.compile(
    r"(?:大概|大約|約|差不多|再)\s*"
    r"(\d{1,3}(?:\.\d+)?|[一兩二三四五六七八九十]{1,3}|半)\s*(?:個)?\s*(半)?\s*"
    r"(分鐘|分|小時|鐘頭)(?!\s*(?:的|長|左右的|多的|以內|內))")

# A span counted forward from today: 三天後 / 兩週後 / 下個月. 個月 must be tried before
# the bare 月 so 「兩個月後」 is not read as two months of nothing.
_SPAN_RE = re.compile(
    r"(\d{1,3}|[一兩二三四五六七八九十]{1,3})\s*(個月|月|天|日|週|周|星期|禮拜)\s*(?:後|之後|以後)"
    r"|下\s*(1)\s*?(個月)")

_MD_RE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日號]?")
# 「十月一日早上八點」 was booked for tomorrow at 08:00: only Arabic digits were read as a
# date, so the day fell through to 「a bare clock, the next time it comes round」.
_ZH_MD_RE = re.compile(
    r"(\d{1,2}|[一二三四五六七八九十]{1,3})\s*月\s*(\d{1,2}|[一二三四五六七八九十]{1,3})\s*[日號]")
# A year first: 西元 (4 digits) or 民國 (「115/12/1」, 「民國99/1/5」 - 西元 - 1911). 「115/12/1 15:00」
# was not a date to this parser, and the bare clock took over: booked for TOMORROW at 15:00
# (2026-11-09).
_YMD_RE = re.compile(r"(?:(?:中華)?民國\s*(\d{1,3})|(\d{3,4}))\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})")
# Something that looks like a date which no rule read - never dropped in favour of the clock.
_DATE_LEFT_RE = re.compile(r"\d+\s*[/\-.]\s*\d+(?!\s*[點時:：分\d])|\d+\s*年|\d+\s*月\s*\d+")
_SLASH_RE = re.compile(r"(?<![0-9/])(\d{1,2})\s*/\s*(\d{1,2})(?![0-9/])")
# 下下 / 上 / 上上 were missing: 「下下週三」 was read as 下週三 and 「上週五」 as this week's.
_WEEK_RE = re.compile(r"(下下下|下下|下|上上|上|這|本)?\s*(?:個)?\s*(?:週|周|星期|禮拜)\s*([一二三四五六日天])")
_WEEK_OFFSET = {"下下下": 3, "下下": 2, "下": 1, "這": 0, "本": 0, "上": -1, "上上": -2}
# 「下個月5號」 named no month number, so no date at all.
_MONTH_DAY_RE = re.compile(
    r"(這個月|本月|下個月|下下個月|上個月)\s*(\d{1,2}|[一二三四五六七八九十]{1,3})\s*(?:號|日)")
_MONTH_OFFSET = {"這個月": 0, "本月": 0, "下個月": 1, "下下個月": 2, "上個月": -1}
_MONTH_EDGE_RE = re.compile(r"(這個|本|下下個|下個)?\s*(?:月\s*)?月(底|初|中)|(年底)")
_EDGE_MONTHS = {"這個": 0, "本": 0, "下個": 1, "下下個": 2}

_VAGUE = ("等一下", "等等", "待會", "等會", "稍後", "晚點", "過一會")


def _tz(name: str):
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name or DEFAULT_TZ)
    except Exception:  # noqa: BLE001 - a missing tzdata must not break scheduling
        from datetime import timezone

        return timezone(timedelta(hours=8))


def _zh_amount(token: str) -> Optional[float]:
    from app.agent import zh_numbers

    t = (token or "").strip()
    if t == "半":
        return 0.5
    if re.fullmatch(r"\d+\.\d+", t):
        return float(t)
    n = zh_numbers.to_int(t)
    return float(n) if n is not None else None


def _relative(text: str, now: datetime) -> Optional[datetime]:
    m = _REL_RE.search(text) or _REL_APPROX_RE.search(text)
    if not m:
        return None
    amount = _zh_amount(m.group(1))
    if amount is None or amount <= 0:
        return None
    if m.group(2) and m.group(1) != "半":
        amount += 0.5                                  # 一個半小時
    unit = m.group(3)
    minutes = amount * 60 if ("小時" in unit or "鐘頭" in unit) else amount
    return now + timedelta(minutes=minutes)


_NORMALISE = (("今晚", "今天晚上"), ("明晚", "明天晚上"),
              ("明早", "明天早上"), ("今早", "今天早上"))


def _normalise(text: str) -> str:
    """Put the period next to the hour so the clock parser can see it.

    今晚八點 resolved to 08:00 and was then reported as already past: the clock
    parser looks for 晚上 immediately before the hour, and 今晚 does not match it.
    """
    out = str(text or "")
    for word, expanded in _NORMALISE:
        out = out.replace(word, expanded)
    # A range starts at its first time: 「下午2-4點」 was booked at 04:00, 「早上9-11點」 at
    # 11:00 and 「下午2:00-4:00」 at 02:00 - the clock reader took the number nearest 點
    # (2026-11-09). The end is the caller's own field (calendar `end`).
    out = _CLOCK_RANGE_RE.sub(lambda m: m.group(1) + (":" + m.group(2) if m.group(2) else "點"), out)
    return out


_CLOCK_RANGE_RE = re.compile(
    r"(?<![\d/\-.])(\d{1,2})(?::(\d{2}))?\s*[-~～—–到至]\s*\d{1,2}(?::\d{2}\s*(?:點|時)?|\s*(?:點|時))")


def _day_start(text: str, now: datetime) -> tuple[Optional[datetime], str]:
    """The calendar day the user named, as midnight local, and the words that said so.

    The caller removes those words before reading the clock: 這週三十點 had its 三
    counted twice, once as the weekday and once as the hour, giving 30 o'clock.
    """
    ymd = _YMD_RE.search(text)
    if ymd:
        year = int(ymd.group(2)) if ymd.group(2) else int(ymd.group(1)) + 1911
        if year < 1000:
            year += 1911
        try:
            return (now.replace(year=year, month=int(ymd.group(3)),
                                day=int(ymd.group(4)), hour=0, minute=0,
                                second=0, microsecond=0), ymd.group(0))
        except ValueError:
            return None, ""
    mday = _MONTH_DAY_RE.search(text)
    if mday:
        from app.agent import zh_numbers

        day = zh_numbers.to_int(mday.group(2))
        first = _add_months(now.replace(day=1), _MONTH_OFFSET[mday.group(1)])
        try:
            return (first.replace(day=day, hour=0, minute=0, second=0, microsecond=0),
                    mday.group(0))
        except (ValueError, TypeError):
            return None, ""
    edge = _MONTH_EDGE_RE.search(text)
    if edge:
        # 「月底下午三點」 was booked for tomorrow: 月底 / 月初 / 月中 were no day at all.
        def _edge_day(months: int) -> datetime:
            first = _add_months(now.replace(day=1), months)
            if edge.group(3):
                return now.replace(month=12, day=31)
            if edge.group(2) == "初":
                return first
            if edge.group(2) == "中":
                return first.replace(day=15)
            return _add_months(first, 1) - timedelta(days=1)

        named = edge.group(1)
        day = _edge_day(_EDGE_MONTHS.get(named or "", 0))
        if day.date() < now.date() and not named and not edge.group(3):
            day = _edge_day(1)                   # 「月初」 said on the 9th: next month's
        day = day.replace(hour=0, minute=0, second=0, microsecond=0)
        if day.date() >= now.date():
            return day, edge.group(0)
    md = _MD_RE.search(text) or _ZH_MD_RE.search(text) or _SLASH_RE.search(text)
    if md:
        from app.agent import zh_numbers

        month, day = zh_numbers.to_int(md.group(1)), zh_numbers.to_int(md.group(2))
        if month is None or day is None:
            return None, ""
        for year in (now.year, now.year + 1):
            try:
                candidate = now.replace(year=year, month=month, day=day, hour=0,
                                        minute=0, second=0, microsecond=0)
            except ValueError:
                return None, ""
            # A date already past this year means next year: 「1月5日」 said in December.
            if candidate.date() >= now.date():
                return candidate, md.group(0)
        return None, ""
    wk = _WEEK_RE.search(text)
    if wk:
        # Weeks are anchored on Monday, not counted forward from today. 下週三 said on a
        # Thursday is the Wednesday of next week; counting six days ahead and then
        # adding another seven landed a fortnight out.
        monday = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0)
        if wk.group(1) is None:
            # A bare 「週三」 is the coming one: said on a Sunday it was this week's,
            # already past, so 「週三提醒我」 could not be booked at all.
            day = monday + timedelta(days=_WEEKDAYS[wk.group(2)])
            if day.date() < now.date():
                day += timedelta(days=7)
            return day, wk.group(0)
        week = _WEEK_OFFSET[wk.group(1)]
        return (monday + timedelta(days=week * 7 + _WEEKDAYS[wk.group(2)]), wk.group(0))
    for word, offset in _DAY_OFFSETS:
        if word in text:
            base = now + timedelta(days=offset)
            return base.replace(hour=0, minute=0, second=0, microsecond=0), word
    # 「三天後提醒我回王先生」 — the archetypal follow-up — was booked as a DAILY 09:00
    # routine, because only 分鐘 and 小時 counted as a relative time and 三天後 is not in
    # the date-word list. So were 兩週後 and 下個月. This is a calendar-day offset rather
    # than exact arithmetic on purpose: 「三天後提醒我」 means that day at a sensible hour,
    # and the caller then applies whatever clock was named (09:00 when none was).
    span = _SPAN_RE.search(text)
    if span:
        amount = _zh_amount(span.group(1))
        if amount and amount > 0:
            unit = span.group(2)
            if "月" in unit:
                base = _add_months(now, int(amount))
            elif any(w in unit for w in ("週", "周", "星期", "禮拜")):
                base = now + timedelta(weeks=amount)
            else:
                base = now + timedelta(days=amount)
            return base.replace(hour=0, minute=0, second=0, microsecond=0), span.group(0)
    return None, ""


def names_a_day(text: str) -> bool:
    """A calendar day this reader understands (下個月5號, 月底, 下週三, 12/5, 115/12/1…)."""
    try:
        return _day_start(_normalise(text or ""), datetime.now(_tz(DEFAULT_TZ)))[0] is not None
    except Exception:  # noqa: BLE001 - an unreadable day is no day
        return False


def names_a_relative(text: str) -> bool:
    """五分鐘後 / 大概十分鐘 / 十分鐘左右 — an amount of time from now.

    Public so routine_intent stops reaching into _REL_RE: it held one of the two
    patterns, so 「大概十分鐘提醒我」 resolved to a real instant here and was
    still booked as a DAILY job there.
    """
    body = _normalise(text or "")
    return bool(_REL_RE.search(body) or _REL_APPROX_RE.search(body))


def names_a_span(text: str) -> bool:
    """Does the text count a span forward from today? 三天後 / 兩週後 / 兩個月後.

    routine_intent asks this so there is ONE place that knows what a span looks
    like: it had its own idea of a relative time (minutes and hours only), and a
    follow-up three days out fell through to a daily standing order.
    """
    return bool(_SPAN_RE.search(_normalise(text or "")))


def _add_months(moment: datetime, months: int) -> datetime:
    """Same day next month, or that month's last day when it is shorter."""
    import calendar

    month_index = moment.month - 1 + months
    year = moment.year + month_index // 12
    month = month_index % 12 + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


# 「我明天下午兩點要跟王先生開會，提早 30 分鐘提醒我」 was booked for 14:00 - the
# meeting - not 13:30, the reminder. The lead time is read off first, the meeting time
# resolved from the rest, and the lead subtracted.
_LEAD_RE = re.compile(r"(?:提早|提前|早) *([0-9]{1,3}|[一兩二三四五六七八九十半]{1,3}) *(分鐘|分|小時|鐘頭)")
def _lead_amount(raw: str) -> float:
    """Minutes/hours of lead time; 0 when it is not a number."""
    return _zh_amount(raw) or 0.0


def lead_minutes(text: str) -> int:
    """How long before the event the reminder should come, in minutes (0 if not said)."""
    match = _LEAD_RE.search(text or "")
    if not match:
        return 0
    amount = _lead_amount(match.group(1))
    return int(round(amount * 60 if match.group(2) in ("小時", "鐘頭") else amount))


def resolve(text: str, *, now: Optional[datetime] = None,
            timezone_name: str = DEFAULT_TZ) -> dict[str, Any]:
    lead = lead_minutes(text)
    if not lead:
        return _resolve_event(text, now=now, timezone_name=timezone_name)
    result = _resolve_event(_LEAD_RE.sub(" ", text), now=now, timezone_name=timezone_name)
    if result.get("at") is None:
        return result
    at = result["at"] - timedelta(minutes=lead)
    current = now or datetime.now(at.tzinfo)
    if current.tzinfo is None:
        current = current.replace(tzinfo=at.tzinfo)
    if at <= current:
        return {"at": None, "reason": "in_the_past", "named_clock": result.get("named_clock")}
    return {**result, "at": at, "lead_minutes": lead}


# 「三點提醒我收衣服」 said at one in the afternoon was booked for 03:00 the next
# morning: a bare hour was always read on the 24-hour clock. With no period word, a
# person means the next time that hour comes round on the 12-hour clock.
_PERIOD_WORDS_RE = re.compile(r"早上|上午|早晨|清晨|凌晨|中午|下午|傍晚|晚上|今晚|明晚|今早|明早|"
                              r"半夜|深夜|午夜|白天|夜裡")


def _twelve_hour(text: str, hour: int) -> bool:
    """The hour was said on the 12-hour clock with nothing saying which half."""
    return 1 <= hour <= 11 and not _PERIOD_WORDS_RE.search(text or "")


def _resolve_event(text: str, *, now: Optional[datetime] = None,
                   timezone_name: str = DEFAULT_TZ) -> dict[str, Any]:
    """Turn 「明天早上九點」 into an instant.

    Returns ``{"at", "reason", "named_clock"}``. ``at`` is timezone-aware local
    time, or None with a reason the caller can act on: ``vague_time`` (ask how
    long), ``no_time_named`` (not a scheduling request at all), ``in_the_past``
    (say so rather than firing immediately).
    """
    from app.agent import routine_intent

    t = _normalise(text)
    tz = _tz(timezone_name)
    current = (now.astimezone(tz) if now and now.tzinfo else
               (now.replace(tzinfo=tz) if now else datetime.now(tz)))

    rel = _relative(t, current)
    if rel is not None:
        return {"at": rel, "reason": "relative", "named_clock": True}

    day, day_words = _day_start(t, current)
    clock_text = t.replace(day_words, " ", 1) if day_words else t
    named_clock = routine_intent.names_a_clock_time(t) or bool(
        re.search(r"(早上|上午|中午|下午|晚上|今晚|明早|明晚)", t))
    if day is None:
        if any(v in t for v in _VAGUE):
            return {"at": None, "reason": "vague_time", "named_clock": False}
        if named_clock and _DATE_LEFT_RE.search(t):
            # A date was written and not understood: the next 15:00 is a guess at a
            # different day, booked without a word (「115/12/1 15:00」 → tomorrow).
            return {"at": None, "reason": "time_not_understood", "named_clock": True}
        if named_clock:
            # A bare clock with no day: the next time it comes round.
            hh, mm = routine_intent.extract_time(t).split(":")
            at = current.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
            if at <= current:
                at += timedelta(days=1)
            if _twelve_hour(t, int(hh)):
                later = current.replace(hour=int(hh) + 12, minute=int(mm), second=0, microsecond=0)
                if later <= current:
                    later += timedelta(days=1)
                # One to five with no period is the afternoon: 「三點提醒我收衣服」 said at
                # 15:40 took the nearest three o'clock and was booked for 03:00. Someone
                # who means the small hours says 凌晨. From six the nearest one is meant
                # (「七點叫我起床」 at night is the morning).
                at = later if int(hh) <= 5 else min(at, later)
            return {"at": at, "reason": "next_occurrence", "named_clock": True}
        return {"at": None, "reason": "no_time_named", "named_clock": False}

    hh, mm = routine_intent.extract_time(clock_text).split(":")
    # 「明天三點開會」 is the afternoon; 「明天七點」 the morning. With a day but no period,
    # one to six is read as the afternoon, the way people book things.
    if _twelve_hour(clock_text, int(hh)) and int(hh) <= 6:
        hh = str(int(hh) + 12)
    at = day.replace(hour=int(hh), minute=int(mm))
    if routine_intent.clock_rolls_to_next_day(clock_text):
        at += timedelta(days=1)            # 今天晚上12點 is 00:00 tomorrow
    if at <= current:
        return {"at": None, "reason": "in_the_past", "named_clock": named_clock}
    return {"at": at, "reason": "dated", "named_clock": named_clock}


_PERIODS = ((5, "凌晨"), (12, "早上"), (13, "中午"), (18, "下午"), (24, "晚上"))


def describe(at: datetime, *, now: Optional[datetime] = None) -> str:
    """Say the booked time back the way a person would.

    Reading 2026-09-04T09:00 back at the user is how a machine confirms; 「明天早上
    九點」 is how someone confirms they understood. Near days get their name, and
    anything further off gets its date, because 「下週五」 said three weeks out is
    the kind of thing that quietly books the wrong day.
    """
    current = now or datetime.now(at.tzinfo) if at.tzinfo else (now or datetime.now())
    days = (at.date() - current.date()).days
    period = next(name for limit, name in _PERIODS if at.hour < limit)
    hour = at.hour if at.hour <= 12 else at.hour - 12
    hour = 12 if hour == 0 else hour
    clock = f"{hour}點" + (f"{at.minute:02d}分" if at.minute else "")
    if days == 0:
        day = "今天"
    elif days == 1:
        day = "明天"
    elif days == 2:
        day = "後天"
    else:
        day = f"{at.month}月{at.day}日"
    return f"{day}{period}{clock}"
