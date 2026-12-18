"""Time-range honesty (通用鐵則,不只新聞).

When the user names a time range (今天/最新/這週/近期…), 小言 must return ONLY data inside
that range. If there is nothing in range, it says so honestly and offers to widen — it must
NEVER pad with older data dressed up as 「今天」. Presenting a January article as 「today's
news」 is a lie about TIME, even if the content is real.

Pure + offline-testable. `parse` classifies the window; `directive` is the loop hint for
query types we can't filter deterministically (stock/weather/general); `is_widen_yes`
reads the user's answer to 「要不要找近期的?」.
"""

from __future__ import annotations

from typing import Any

# strict = don't pad outside the window; loose = a soft window (近期/最近).
_TODAY = ("今天", "今日", "當天", "今早", "今晚", "本日", "今天的")
_LATEST = ("最新", "即時", "現在最新", "剛剛", "剛出")
_WEEK = ("這週", "本週", "這星期", "這禮拜", "一週內", "七天內", "這一週")
_MONTH = ("這個月", "本月", "這一個月", "一個月內", "30天內")
_NEAR = ("近期", "最近", "這幾天", "近日", "最近幾天", "近來")
# Forward (future) references — a TARGET date, not a lookback window. For weather/forecast.
_TOMORROW = ("明天", "明日", "隔天")
_DAY_AFTER = ("後天", "後日")
_WEEKEND = ("這週末", "這個週末", "本週末", "週末", "禮拜六", "禮拜日", "星期六", "星期日")

WIDEN_DAYS = 14          # what 「找近期的」 widens to


def _has(text: str, words) -> bool:
    low = (text or "")
    return any(w in low for w in words)


def parse(text: str) -> dict[str, Any]:
    """Return {requested, days, label, strict, kind}. days=None when no range is named.

    「今天」/「最新」 use a 2-day window (today + yesterday), NOT a hard 24h: timezones and
    pubDate boundaries mean a genuinely-today article can read as ~30h old, and over-
    filtering真實的今天新聞 is worse (變笨) than including yesterday. It still blocks
    obviously-old padding (last week / months ago)."""
    t = text or ""
    # Future/target dates first (明天/後天/週末): these are a forecast target, NOT a lookback —
    # days=None (no news age-filter); directive() turns day_offset/weekend into the explicit date.
    if _has(t, _TOMORROW):
        return _r(True, None, "明天", "future", True, day_offset=1)
    if _has(t, _DAY_AFTER):
        return _r(True, None, "後天", "future", True, day_offset=2)
    if _has(t, _WEEKEND):
        return _r(True, None, "這週末", "future", True, weekend=True)
    if _has(t, _TODAY):
        return _r(True, 2, "今天", "today", True)
    if _has(t, _LATEST):
        return _r(True, 2, "最新", "latest", True)
    if _has(t, _WEEK):
        return _r(True, 7, "這週", "week", True)
    if _has(t, _MONTH):
        return _r(True, 31, "這個月", "month", True)
    if _has(t, _NEAR):
        return _r(True, WIDEN_DAYS, "近期", "near", False)
    return _r(False, None, "", "none", False)


def _r(requested: bool, days, label: str, kind: str, strict: bool,
       *, day_offset=None, weekend: bool = False) -> dict[str, Any]:
    return {"requested": requested, "days": days, "label": label,
            "kind": kind, "strict": strict, "day_offset": day_offset, "weekend": weekend}


def default_today() -> dict[str, Any]:
    """The DEFAULT range for a news query when the user named none: today (預設今天). News
    means today's news unless the user explicitly asks for a wider/older range."""
    return _r(True, 2, "今天", "today", True)


def directive(scope: dict | None) -> str:
    """Loop hint for query types we can't date-filter ourselves (stock/weather/general):
    only report data in range; if none, say so honestly; never pass older data off as
    『今天』。Empty when no range was named."""
    s = scope or {}
    if not s.get("requested"):
        return ""
    label = s.get("label", "")
    # Future/target date (明天/後天/週末): resolve to the EXPLICIT date so the model searches
    # and answers for THAT day — fixes 「問明天卻答今天」(time_scope 之前不認明天).
    off = s.get("day_offset")
    if off or s.get("weekend"):
        import datetime as _dt
        now = _dt.datetime.now()
        wk = ("一", "二", "三", "四", "五", "六", "日")
        if s.get("weekend"):
            sat = now + _dt.timedelta(days=(5 - now.weekday()) % 7)
            sun = sat + _dt.timedelta(days=1)
            span = (f"{sat.year}年{sat.month}月{sat.day}日(星期六)與"
                    f"{sun.month}月{sun.day}日(星期日)")
            return (f"\n【時間範圍】使用者問的是「這週末」，也就是 {span}，不是今天。"
                    "搜尋詞、工具參數與回答都要鎖定這兩天的預報/資料;不要回今天的;查不到就老實說。")
        tgt = now + _dt.timedelta(days=int(off))
        ds = f"{tgt.year}年{tgt.month}月{tgt.day}日 星期{wk[tgt.weekday()]}"
        return (f"\n【時間範圍】使用者問的是「{label}」，也就是 {ds}，不是今天。搜尋詞、工具參數與回答都"
                f"必須鎖定 {ds} 這一天;不要回今天或別天的資料;真的查不到那天就老實說查不到。")
    return (f"\n【時間範圍誠實】使用者指定了時間範圍「{label}」。只回報屬於「{label}」的真實資料;"
            f"若查不到「{label}」範圍內的,就老實說「{label}沒有找到相關資料,要不要我找近期的?」,"
            f"絕對不要拿較舊的資料假裝是「{label}」的——那等於在時間上騙人。")


# Short AFFIRMATIVE answers to 「要不要找近期的?」. Deliberately NOT 「找」/「幫我找」: those are
# verbs in ANY news request (「幫我找財經新聞10則」), so a substring match would swallow a brand-new
# search as a widen-yes. 「近期」 still covers 「找近期的」.
_WIDEN_YES = ("好", "要", "近期", "放寬", "可以", "麻煩", "都行", "嗯", "ok")
_WIDEN_NO = ("不用", "不要", "算了", "沒關係", "不找", "夠了")


def is_widen_yes(text: str) -> bool:
    """The user's answer to 「要不要找近期的?」 means yes (widen). A SHORT affirmative — a message
    that re-states a topic/count (「幫我找財經新聞10則」) is a NEW request, not a yes."""
    import re as _re

    t = _re.sub(r"[\s，。！？,.!?~～啊呀喔哦吧啦耶]+", "", (text or "").strip().lower())
    if not t:
        return False
    if any(w in t for w in _WIDEN_NO):       # NO first (不要/不用 contain 要/用)
        return False
    # Short, as the docstring always said: 「幫我寫一封信給老師說我明天要請假」 and 「可以幫我
    # 算一下 3 加 5 嗎」 contain 要 / 可以 and were answered with the old topic's news.
    if len(t) > 8 or not any(w in t for w in _WIDEN_YES):
        return False
    # And little else: 「好想睡覺」 begins with 好 and is not an answer.
    rest = t
    for w in sorted(_WIDEN_YES + ("幫我", "你", "找", "的", "了", "一下", "都", "吧", "沒問題", "好的"),
                    key=len, reverse=True):
        rest = rest.replace(w, "")
    return len(rest) <= 1
