"""Deterministic weather shortcut for clear weather questions."""

from __future__ import annotations

import re
from datetime import date

from app.agent import progress
from app.db import database
from app.tools import registry

_WEATHER_SIGNAL = re.compile(
    r"(天氣|下雨|降雨|幾度|溫度|氣溫|帶傘|雨傘|會不會冷|會冷嗎|會熱嗎|週末|周末|適合出門|出門嗎|出門好嗎)"
)
# Stripped LONGEST first. In the written order 「幫我查」 came off 「幫我查一下今天的
# 天氣」 before 「查一下」 could, leaving 「一下」 — which was then looked up as a place:
# 「我找不到「一下」這個地點」.
_LEAD_INS = tuple(sorted(
    ("幫我查一下", "幫我看一下", "幫我查", "查一下", "查", "看一下",
     "幫我看", "請問", "告訴我"),
    key=len, reverse=True))
# What is left after the weather words must still be a PLACE. These are adverbs.
_NOT_A_PLACE = ("一下", "一點", "一些", "一下子", "那邊", "這邊", "吧", "了",
                # A verb left over is how the question was asked, not where: 「看天氣」
                # left 「看」, sent to the geocoder, and the owner, whose default region
                # is set, was asked 「你說的是哪一區呢？」 (2026-10-15).
                "看", "查", "問", "看看", "查查", "想知道", "知道", "告訴", "說", "報", "播")
_WEATHER_PHRASES = (
    "會不會下雨", "會下雨嗎", "可能下雨嗎", "需要帶雨傘嗎", "需要帶傘嗎",
    "要不要帶雨傘", "要不要帶傘", "降雨機率", "天氣如何", "天氣怎麼樣",
    "天氣", "下雨", "降雨", "幾度", "溫度", "氣溫", "雨傘", "帶傘",
    "會不會冷", "會冷嗎", "會熱嗎", "適合出門嗎", "適合出門", "出門好嗎",
    "出門嗎",
)


# A weather question with a condition or a second step is not a weather question.
# 「查一下明天台北會不會下雨，如果會下雨就提醒我明天早上七點帶傘」 was answered in one
# second as the weather of 「台北如果會就提醒我早上七點」, and the reminder the whole
# sentence was for was never considered. The loop has the weather tool and can
# decide; this shortcut can only read.
_COMPOUND = re.compile(r"如果|的話|就(?:提醒|幫|叫|跟|設|寄|傳|排)|然後|接著|再幫|並且|順便|"
                       r"提醒我|幫我(?:設|排|記|寄|傳|寫|做)")


_ALSO_ASKS_RE = re.compile(r"和|跟|還有|以及|與|及|、|空氣|紫外線|花粉|穿|適合|路況|交通|潮汐|地震")


def _day_offset(text: str) -> int:
    if "後天" in (text or ""):
        return 2
    if "明天" in (text or ""):
        return 1
    return 0


def _weekend_offsets() -> tuple[int, int]:
    weekday = date.today().weekday()
    saturday = (5 - weekday) % 7
    sunday = (6 - weekday) % 7
    return saturday, sunday


def _wanted_offsets(text: str) -> tuple[int, ...]:
    t = text or ""
    if "週末" in t or "周末" in t:
        return _weekend_offsets()
    return (_day_offset(t),)


# 「用Google查一下今天的天氣」 left 「用Google」 as the place and the reply was 「我找不到
# 「用Google」這個地點」. Naming the tool to look it up with is not naming a place.
_HOW_TO_LOOK_RE = re.compile(
    r"^(?:幫我|請|麻煩)?(?:用|透過|使用|上)\s*"
    r"(?:google|谷歌|gemini|openai|chatgpt|網路|網頁|瀏覽器|氣象局|中央氣象署|app|App|APP)\s*",
    re.I)


def _location(text: str) -> str:
    t = _HOW_TO_LOOK_RE.sub("", (text or "").strip())
    if not _WEATHER_SIGNAL.search(t):
        return ""
    loc = t
    # In Chinese the place comes BEFORE the weather words (台中天氣、台北會不會下雨); what
    # follows them is how it was asked - 「明天台中天氣狀況如合」 (如何 mistyped) was looked up
    # as the place 「台中狀況如合」 and the owner was asked where (accuracy benchmark,
    # 2026-11-09). The words after are a place only when nothing comes before (「天氣 台中」); a second ask after them
    # (「高雄天氣和空氣品質」) keeps the whole sentence, so the route still hands it over.
    first = min((m for m in (t.find(p) for p in _WEATHER_PHRASES) if m >= 0), default=-1)
    if first > 0 and _cleaned(t[:first]) and not _ALSO_ASKS_RE.search(t[first:]):
        loc = t[:first]
    for p in _LEAD_INS:
        loc = loc.replace(p, "")
    for marker in ("今天", "明天", "後天", "週末", "周末", "現在", "目前", "這個", "這週", "這周", "這"):
        loc = loc.replace(marker, "")
    for phrase in _WEATHER_PHRASES:
        loc = loc.replace(phrase, "")
    loc = re.sub(r"(?:會不會|可能|需要|要不要|如何|怎麼樣|怎樣|嗎|呢|啊|呀)$", "", loc)
    loc = re.sub(r"[，,。？?！!\s]+", "", loc).strip()
    # 「查台北的天氣」剝掉天氣詞後留下「台北的」,那個尾綴會原封不動送進地理編碼。
    loc = re.sub(r"(?:的|之)$", "", loc).strip()
    if loc in _NOT_A_PLACE or len(loc) < 2:
        loc = ""                          # no Taiwan place name is one character
    if loc:
        return loc[:24]
    return _home_region()


def _cleaned(prefix: str) -> str:
    """What is left of the words before the weather words once lead-ins and day words go."""
    for p in _LEAD_INS:
        prefix = prefix.replace(p, "")
    for marker in ("今天", "明天", "後天", "週末", "周末", "現在", "目前", "這個", "這週", "這周", "這"):
        prefix = prefix.replace(marker, "")
    prefix = re.sub(r"[，,。？?！!\s]+|(?:的|之)$", "", prefix)
    return "" if prefix in _NOT_A_PLACE or len(prefix) < 2 else prefix


def _home_region() -> str:
    return str(database.get_setting("user_default_region", "") or "").strip()[:24]


# Asked when the weather question names no place and 小言 does not know where the owner
# lives: 「看天氣」 was answered with Taipei's weather, a guess said as a fact (2026-10-15).
WHERE_QUESTION = ("要查哪裡的天氣？跟我說縣市或鄉鎮就好，例如「台中北屯」。"
                  "想讓我記住的話，說「我住○○」，之後問天氣就不用再說地方。")


def _day_label(offset: int) -> str:
    if offset <= 2:
        return ("今天", "明天", "後天")[offset]
    target = date.fromordinal(date.today().toordinal() + offset)
    return ("週一", "週二", "週三", "週四", "週五", "週六", "週日")[target.weekday()]


def _day_summary(days: list, *, location: str, offset: int, fallback: str) -> str:
    if len(days) <= offset:
        return fallback
    row = days[offset] or {}
    label = _day_label(offset)
    ds = str(row.get("date") or "")
    try:
        year, month, day = (int(part) for part in ds.split("-"))
        date_label = f"{month}/{day}"
        date(year, month, day)
    except (TypeError, ValueError):
        date_label = ds
    prefix = f"{location}{label}"
    if date_label:
        prefix += f"（{date_label}）"
    # Said the way a person tells it (owner, 2026-11-10: 「回復對話口語化一點 不要太像
    # 機器人」): it read 「桃園楊梅明天（11/11）：陰，16.7–23.9°C，降雨機率 22%。」
    sky = str(row.get("condition") or "").strip()
    sky = {"陰": "陰天", "晴": "晴天", "雨": "會下雨"}.get(sky, sky)
    said = prefix + (sky if sky else "的預報")
    low, high = _whole_degrees(row.get("temp_min")), _whole_degrees(row.get("temp_max"))
    if low and high:
        said += f"，{low} 度左右" if low == high else f"，大概 {low} 到 {high} 度"
    rain = row.get("rain_prob")
    if rain is None or rain == "":
        return said + "。"
    said += f"，降雨機率 {rain}%"
    try:
        chance = float(rain)
    except (TypeError, ValueError):
        return said + "。"
    return said + ("，出門記得帶傘。" if chance >= 70 else "，帶把傘比較保險。" if chance >= 40 else "。")


def _whole_degrees(value) -> str:
    """A forecast temperature as people say it: a whole number (「17 度」, not 16.7°C)."""
    try:
        return str(int(round(float(value))))
    except (TypeError, ValueError):
        return ""


def _focused_summary(result, *, location: str, offsets: tuple[int, ...]) -> str:
    days = (result.data or {}).get("days") or []
    if not days:
        return result.summary
    lines = [_day_summary(days, location=location, offset=offset,
                          fallback=result.summary)
             for offset in dict.fromkeys(offsets)]
    return "\n".join(lines)


def maybe_handle(message: str, conversation_id: str) -> dict | None:
    if _COMPOUND.search(message or ""):
        return None
    # 「幫我把這句翻成英文：今天天氣很好」 is text to translate, not a weather question:
    # it came back 「我找不到「幫我把句翻成英文：很好」這個地點」. The material of a
    # transform request is content (the same rule freshness and understanding use).
    from app.agent import understanding as _understanding

    if _understanding._TRANSFORM_RE.search(message or ""):
        return None
    loc = _location(message)
    if not loc:
        if _WEATHER_SIGNAL.search(message or "") and not _home_region():
            from app.agent import router as _router

            if not _router._talked_recently(conversation_id):
                # Nothing in the sentence, no home region, nothing said lately: ask
                # rather than let the model pick a city.
                return {
                    "status": progress.NEEDS_USER_ATTENTION,
                    "friendly_message": WHERE_QUESTION,
                    "steps": [], "confirmation": None, "context_update": {},
                    "meta": {"reason": "weather_needs_place", "tool_loop": False},
                }
        return None
    # What is left after the weather words is only a place if it reads as one.
    # 「高雄天氣和空氣品質」 left 「高雄和空氣品質」 and the reply was 「我找不到這個地點」:
    # a second thing asked for (和 / 跟 / 還有 …) belongs to the loop.
    if _ALSO_ASKS_RE.search(loc):
        return None
    offsets = _wanted_offsets(message)
    days = max(3, max(offsets, default=0) + 1)
    result = registry.dispatch("weather", {"location": loc, "days": days})
    if not result.success:
        if result.error_type == "location_not_found":
            # The words were not a place after all; the model reads the whole sentence.
            return None
        if result.error_type == "weather_source_unreachable":
            # The forecast service did not answer. 「等一下再試」 ended the turn with nothing
            # (two cases of the accuracy benchmark, 2026-11-13, the service timing out all
            # afternoon) while the model, given the same turn, looks the weather up on the
            # web. The tool remembers the service is down, so the model's call does not wait.
            return None
        return {
            "status": progress.FAILED,
            "friendly_message": result.error_message or "天氣資料暫時查不到。",
            "steps": [{"tool": "weather", "success": False, "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "weather_direct_failed", "tool_loop": False},
        }
    if (result.data or {}).get("source") == "web_search":
        # What came back is search snippets with a note written for the model
        # (「請直接用這些資料回答…」), not a forecast to show: the model reads them.
        return None
    return {
        "status": progress.DONE,
        "friendly_message": _focused_summary(result, location=loc, offsets=offsets),
        # Report the same executed/verified/evidence triple as every other tool
        # step. Emitting `verified` alone left a step that claimed verification
        # with `executed: null` and no evidence — a shape the rest of the system
        # treats as a contradiction, and one a quality metric cannot read.
        "steps": [{"tool": "weather", "success": True,
                   "executed": result.executed, "verified": result.verified,
                   "verification_evidence": list(result.verification_evidence or [])}],
        "confirmation": None,
        "context_update": {},
        "meta": {"reason": "weather_direct", "tool_loop": False, "location": loc,
                 "day_offset": offsets[0] if len(offsets) == 1 else None,
                 "day_offsets": list(offsets)},
    }
