"""calendar_info — dates, weekdays, day counts and the lunar calendar, computed locally.

The model did calendar arithmetic in its head (「下下週三」 → 10/21, it was 10/14) or
searched the web for the lunar date. It now reasons about what the person means - a
wedding anniversary, 「中秋那天」, the day after a holiday - and asks this tool for the
facts. Honest: a phrase that names no date is reported as such, never guessed.
"""

from __future__ import annotations

import re

from app.agent import calendar_facts
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    return True


def _places(places: list[str]) -> ToolResult:
    """The time now in other places (world_time), Taiwan's difference included."""
    from app.agent import world_time

    found, unknown = [], []
    for place in places:
        info = world_time.now_in(place)
        (found.append(info) if info else unknown.append(place))
    if not found:
        return ToolResult(success=False, executed=True, verified=False, error_type="unknown_place",
                          summary=f"這些地方我在本機算不出時間：{'、'.join(unknown)}。",
                          data={"places": [], "unknown": unknown})
    lines = [f"{f['matched']}現在是 {f['local_time']}（{f['weekday']}"
             + ("，夏令時間" if f["daylight_saving"] else "") + f"），{f['relation']}"
             + (f"；{f['note']}" if f["note"] else "") for f in found]
    summary = "；".join(lines) + (f"。算不出的：{'、'.join(unknown)}" if unknown else "")
    # The time somewhere is the whole answer: a second model round only reworded it
    # (「現在美國紐約幾點」 took four rounds and 8 s, 2026-10-25).
    return results.ok(summary, {"places": found, "unknown": unknown,
                                "answer_ready": not unknown, "answer_text": summary + "。"},
                      executed=True,
                      verified=True, verification_evidence=["computed_locally_tz_database"])


def _calendar(payload: dict) -> ToolResult:
    on = calendar_facts.today()
    places = [str(p).strip() for p in (payload.get("places") or []) if str(p).strip()][:6]
    days = [str(d).strip() for d in (payload.get("days") or []) if str(d).strip()][:6]
    if places and not days:
        return _places(places)
    if not days:
        return results.fail("no_day", "沒有要查的日子（days 裡放「下週三」「12/31」「中秋」這類說法）。")
    found, unknown, years = [], [], []
    for phrase in days:
        day = calendar_facts.resolve(phrase, on)
        year = calendar_facts.year_facts(phrase) if day is None else None
        if year is not None:
            years.append(year)
        elif day is None:
            unknown.append(phrase)
        else:
            found.append({"phrase": phrase, **calendar_facts.describe(day, on)})
    if years and not found:
        # 「民國 115 年是西元幾年？」 asks about a year, not a day: answered, not 「算不出」.
        lines = [f"{y['phrase']}＝西元 {y['western']} 年＝民國 {y['roc']} 年（{y['zodiac']}年）" for y in years]
        summary = "；".join(lines) + (f"。算不出的：{'、'.join(unknown)}" if unknown else "")
        return results.ok(summary, {"years": years, "not_a_date": unknown, "answer_ready": not unknown,
                                    "answer_text": summary + "。"},
                          executed=True, verified=True, verification_evidence=["computed_locally"])
    data = {"today": calendar_facts.describe(on, on), "days": found, "not_a_date": unknown}
    if years:
        data["years"] = years
    if len(found) == 2:
        data["days_between"] = abs(found[1]["days_from_today"] - found[0]["days_from_today"])
    if not found:
        return ToolResult(success=False, summary=f"這些說法我算不出是哪一天：{'、'.join(unknown)}。",
                          executed=True, verified=False, error_type="not_a_date", data=data)
    lines = [f"{f['phrase']}＝{f['date']}（{f['weekday']}，距今天 {f['days_from_today']} 天"
             + (f"，{f['lunar']}" if f["lunar"] else "") + "）" for f in found]
    summary = "；".join(lines)
    if unknown:
        summary += f"。算不出的：{'、'.join(unknown)}"
    if not unknown and len(found) <= 2 and _asks_for_a_date():
        # The date is the whole answer (「2026 年 12 月 1 日是星期幾」 waited 42 s on a free key
        # for a second round that only reworded it, 2026-11-07).
        said = []
        for f in found:
            head = f"{f['date']}是{f['weekday']}" if f["phrase"] == f["date"] else                 f"{f['phrase']}是 {f['date']}，{f['weekday']}"
            ahead = f["days_from_today"]
            when = "就是今天" if ahead == 0 else (f"距今天還有 {ahead} 天" if ahead > 0 else f"已經過了 {-ahead} 天")
            said.append(head + f"（{when}" + (f"，{f['lunar']}" if f["lunar"] else "") + "）")
        if "days_between" in data:
            said.append(f"兩天相差 {data['days_between']} 天")
        data["answer_ready"] = True
        data["answer_text"] = "；".join(said) + "。"
    return results.ok(summary, data, executed=True, verified=True,
                      verification_evidence=["computed_locally"])


# Only when the owner ASKED for a date: the model also looks a day up on the way to doing
# something (「改成四點」 after a reminder looked up 「明天」), and that turn ended on
# 「明天是 2026-11-08」 with the reminder never moved (accuracy benchmark, 2026-11-07).
# A question mark alone is not one: 「我下週二有什麼行程？」 looked the date up and ended on
# 「下週二是 2026-11-17」 with the meeting just booked never listed (benchmark, 2026-11-09).
_ASKS_FOR_A_DATE_RE = re.compile(r"幾號|幾月幾|星期幾|禮拜幾|週幾|周幾|幾天|哪一?天|什麼時候|何時|是不是假日|放假嗎|"
                                 r"農曆|日期|是(?:今天|明天|後天)?(?:幾|哪)")
# What the owner asked ABOUT the day (its events, its weather…) is answered by another tool.
_ASKS_ABOUT_THE_DAY_RE = re.compile(r"行程|安排|約|會議|開會|提醒|天氣|待辦|要做什麼|有什麼事")


def _asks_for_a_date() -> bool:
    try:
        from app.agent import turn_context

        said = turn_context.owner_text() or ""
    except Exception:  # noqa: BLE001
        return False
    return bool(_ASKS_FOR_A_DATE_RE.search(said)) and not _ASKS_ABOUT_THE_DAY_RE.search(said)


def _map(args: dict) -> dict:
    days = args.get("days")
    if isinstance(days, str):
        days = [days]
    places = args.get("places")
    if isinstance(places, str):
        places = [places]
    return {"days": days or [], "places": places or []}


_SPECS = [
    ToolSpec(
        name="calendar_info",
        description=("在本機算日期：某個說法是哪一天、星期幾、距今天幾天、農曆幾月幾日。"
                     "days 放一到六個說法，例如「下下週三」「12/31」「3天後」「中秋」「聖誕節」"
                     "「下個月5號」「2027-01-01」；放兩個時也會給兩天相差幾天。"
                     "問日期、星期、倒數天數、農曆、節日都用這個，不要自己心算，也不用上網查。"
                     "問其他國家或城市現在幾點、時差：places 放地名（「紐約」「東京」「倫敦」），"
                     "夏令時間由本機時區資料算，不用上網查。"),
        parameters_schema={"type": "object", "properties": {
            "days": {"type": "array", "items": {"type": "string"},
                     "description": "要查的日子，每個一個說法"},
            "places": {"type": "array", "items": {"type": "string"},
                       "description": "要查現在幾點的地方（城市或國家），例如「紐約」「東京」"}}},
        handler=_calendar, capability=_available, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="analysis",
        capability_category="query",
    ),
]

for _spec in _SPECS:
    register(_spec)
