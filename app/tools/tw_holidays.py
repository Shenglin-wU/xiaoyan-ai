"""tw_holidays - Taiwan's official days off, from the government's own working calendar.

The model answered 「下一個連假」 from news articles and missed a long weekend that was in
the calendar (app.agent.tw_calendar has the story). This answers it from the calendar the
Directorate-General of Personnel Administration publishes.
"""

from __future__ import annotations

import datetime as dt

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _md(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d.month}/{d.day}（{'一二三四五六日'[d.weekday()]}）"


def _today() -> dt.date:
    from app.agent import calendar_facts

    return calendar_facts.today()


def _holidays(payload: dict) -> ToolResult:
    from app.agent import tw_calendar

    kind = str(payload.get("kind") or "next_long_weekend")
    today = _today()
    if kind == "day":
        try:
            when = dt.date.fromisoformat(str(payload.get("date") or today.isoformat()))
        except ValueError:
            return results.fail("bad_date", "日期要寫成 2026-12-25 這種格式（先用 calendar_info 算好）。")
        info = tw_calendar.day(when)
        if info is None:
            return results.fail("calendar_unavailable", f"{when.year} 年的官方辦公日曆還沒公布或讀不到。")
        if info["makeup_workday"]:
            text = f"{_md(info['date'])}是補班日，要上班。"
        elif info["off"] and not info["note"] and when.weekday() >= 5:
            text = f"{_md(info['date'])}是一般週末，照常放假，不用補班。"
        elif info["off"]:
            text = f"{_md(info['date'])}放假" + (f"（{info['note']}）" if info["note"] else "") + "。"
        else:
            text = f"{_md(info['date'])}是一般上班日。"
        return results.ok(text, {"day": info, "answer_ready": True, "answer_text": text},
                          executed=True, verified=True, verification_evidence=["dgpa_calendar"])
    if kind == "year":
        year = int(payload.get("year") or today.year)
        found = tw_calendar.holidays_of(year)
        if not found:
            return results.fail("calendar_unavailable", f"{year} 年的官方辦公日曆還沒公布或讀不到。")
        lines = "、".join(f"{_md(h['date'])}{h['note']}" for h in found)
        text = f"{year} 年官方放假的日子（不含一般週末）共 {len(found)} 天：{lines}。"
        return results.ok(text, {"year": year, "holidays": found}, executed=True, verified=True,
                          verification_evidence=["dgpa_calendar"])
    # On the last day of a long weekend 「下一個連假」 means the one after it too.
    runs = tw_calendar.long_weekends(today, count=max(2, int(payload.get("count") or 3)))
    if not runs:
        return results.fail("calendar_unavailable", "官方辦公日曆讀不到，沒辦法確定下一個連假。")
    parts = []
    for r in runs:
        names = "、".join(r["holidays"])
        now = dt.date.fromisoformat(r["first"]) <= today
        parts.append(f"{'現在就在連假中：' if now else ''}{_md(r['first'])}～{_md(r['last'])}"
                     f"連休 {r['days']} 天" + (f"（{names}）" if names else ""))
    text = "接下來的連假：" + "；".join(parts) + "。（行政院人事行政總處辦公日曆；民間公司依勞資約定）"
    return results.ok(text, {"long_weekends": runs, "answer_ready": True, "answer_text": text},
                      executed=True, verified=True, verification_evidence=["dgpa_calendar"])


register(ToolSpec(
    name="tw_holidays",
    description=("台灣官方放假日（行政院人事行政總處辦公日曆）：kind=next_long_weekend 接下來的連假"
                 "（預設，含正在放的）、day 某天放不放假或是不是補班（date 寫 2026-12-25）、"
                 "year 某年所有國定假日。問連假、放假、補班、國定假日一律用這個，不要上網查新聞。"),
    parameters_schema={"type": "object", "properties": {
        "kind": {"type": "string", "description": "next_long_weekend / day / year"},
        "date": {"type": "string", "description": "kind=day 時的日期，2026-12-25"},
        "year": {"type": "integer", "description": "kind=year 時的西元年"},
        "count": {"type": "integer", "description": "列幾個連假（預設 3）"}}},
    handler=_holidays, capability=lambda: True,
    payload_mapper=lambda a: {k: a.get(k) for k in ("kind", "date", "year", "count")},
    risk_level="low", state=STABLE, has_integration_test=True, domain="research",
    capability_category="query",
))
