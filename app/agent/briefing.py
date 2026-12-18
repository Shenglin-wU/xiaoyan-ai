"""Today at a glance: what a morning briefing is made of, gathered in one go.

「給我晨報」 used to be three or four separate tool calls the model had to think of
(weather, calendar, a stock it remembered) and it never had a way to see the
reminders booked for today or what has to be paid this week - so a briefing could
not mention them. This gathers every section at once, each from the owner's own
data or a real source, in parallel and bounded in time:

  date       the day, weekday and lunar date (computed here)
  weather    the owner's region (the region they told 小言), else a named default
  schedule   today's calendar events, and the first of tomorrow morning's
  reminders  routines that still fire today
  payments   events and reminders in the next 7 days that are about paying
             something (繳費, 卡費, 房租, 保費…) - only from what the owner booked
  news       top headlines, when the feed answers in time

A section that could not be read says so (`status`); it is never filled in.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

DEFAULT_REGION = "台北"
SECTION_SECONDS = 6.0
PAYMENT_DAYS = 7

# What paying for something is called; 「費」 alone would catch 免費 and 浪費.
_PAYMENT_RE = re.compile(r"繳|帳單|卡費|房租|租金|貸款|保費|稅|水費|電費|瓦斯費|學費|管理費|月費|年費|會費"
                         r"|信用卡|扣款|付款|匯款|分期")

_TAIPEI = timezone(timedelta(hours=8))


def _now() -> datetime:
    return datetime.now(_TAIPEI)


def _local(value: str) -> Optional[datetime]:
    """A routine's next_run_at is stored as UTC without a zone."""
    if not value:
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(_TAIPEI)


def region() -> tuple[str, str]:
    """(region, where it came from): the owner's own, or the default named as such."""
    try:
        from app.db import database

        own = str(database.get_setting("user_default_region", None) or "").strip()
    except Exception:  # noqa: BLE001 - no settings store: the default, said so
        own = ""
    return (own, "owner") if own else (DEFAULT_REGION, "default")


# ── sections ────────────────────────────────────────────────────────────────

def date_section(now: datetime) -> dict:
    from app.agent import lunar_calendar

    day = now.date()
    return {"status": "ok", "date": day.isoformat(), "weekday": "星期" + "一二三四五六日"[day.weekday()],
            "time": now.strftime("%H:%M"), "lunar": lunar_calendar.describe(day) or ""}


def weather_section(place: str) -> dict:
    from app.research import weather as wx

    res = wx.lookup(place, days=2)
    if not res.get("ok"):
        return {"status": "unavailable", "reason": str(res.get("error") or "source_unreachable")}
    days = res.get("days") or []
    if not days:
        return {"status": "unavailable", "reason": "no_forecast"}
    d = days[0]
    return {"status": "ok", "location": res.get("location") or place, "condition": d.get("condition", ""),
            "temp_min": d.get("temp_min"), "temp_max": d.get("temp_max"), "rain_prob": d.get("rain_prob"),
            "tomorrow": ({"condition": days[1].get("condition", ""), "temp_min": days[1].get("temp_min"),
                          "temp_max": days[1].get("temp_max"), "rain_prob": days[1].get("rain_prob")}
                         if len(days) > 1 else None)}


def schedule_section(now: datetime) -> dict:
    from app.routines import calendar_events as ce

    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    events = ce.between(start, start + timedelta(days=1))
    morning = ce.between(start + timedelta(days=1), start + timedelta(days=1, hours=12))
    return {"status": "ok", "today": [_event(e, now) for e in events],
            "tomorrow_morning": [_event(e, now) for e in morning[:2]]}


def _event(e: dict, now: datetime) -> dict:
    from app.routines import calendar_events as ce

    at = ce._at(e["start"])
    return {"title": e.get("title", ""), "start": at.strftime("%H:%M"), "all_day": bool(e.get("all_day")),
            "location": e.get("location") or "", "past": at < now and not e.get("all_day"),
            "text": ce.describe(e)}


def reminders_section(now: datetime) -> dict:
    from app.routines import store

    end = now.replace(hour=23, minute=59, second=59)
    out = []
    for r in store.list_routines():
        at = _local(r.get("next_run_at") or "")
        if at is not None and now <= at <= end:
            out.append({"title": r.get("title") or r.get("instruction", "")[:30], "time": at.strftime("%H:%M"),
                        "repeats": r.get("schedule_type") != "once"})
    return {"status": "ok", "items": sorted(out, key=lambda x: x["time"])}


def payments_section(now: datetime) -> dict:
    """Paying something in the next week, from what the owner booked themselves."""
    from app.routines import calendar_events as ce
    from app.routines import store

    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    stop = start + timedelta(days=PAYMENT_DAYS + 1)
    out = []
    for e in ce.between(start, stop):
        if _PAYMENT_RE.search(e.get("title") or ""):
            at = ce._at(e["start"])
            out.append({"title": e["title"], "date": at.date().isoformat(), "days_left": (at.date() - start.date()).days,
                        "from": "calendar"})
    for r in store.list_routines():
        at = _local(r.get("next_run_at") or "")
        text = f"{r.get('title') or ''} {r.get('instruction') or ''}"
        if at is not None and start <= at < stop and _PAYMENT_RE.search(text):
            out.append({"title": r.get("title") or r.get("instruction", "")[:30], "date": at.date().isoformat(),
                        "days_left": (at.date() - start.date()).days, "from": "reminder"})
    return {"status": "ok", "items": sorted(out, key=lambda x: x["date"])}


def news_section() -> dict:
    from app.agent import news_research

    got = news_research.recent_news("", limit=5, timeout=int(SECTION_SECONDS - 1))
    items = [{"title": news_research.clean_headline(str(i.get("title") or ""), str(i.get("source") or "")),
              "source": str(i.get("source") or "")} for i in got.get("items") or []]
    items = [i for i in items if i["title"]]
    if not items:
        return {"status": "unavailable", "reason": str(got.get("reason") or "no_items")}
    return {"status": "ok", "items": items[:5]}


def _followups_section() -> dict:
    from app.agent import followups

    return followups.section()


def security_section() -> dict:
    """Only what needs saying: protection off, an old virus database, no scan for two weeks,
    or something caught in the last week (owner, 2026-11-03: the security butler)."""
    from app.system import defender

    if not defender.available():
        return {"status": "unavailable", "reason": "no_defender"}
    st = defender.status()
    caught = [t for t in defender.threats(days=7) if not t.get("in_backup")]
    return {"status": "ok", "problems": defender.problems(st),
            "caught": [f"{t['name']}（{t['status']}）" for t in caught[:3]]}


def gather(include: tuple = ("date", "weather", "schedule", "reminders", "payments", "news",
                             "followups", "security"), *,
           now: Optional[datetime] = None, place: str = "") -> dict:
    """Every asked-for section, read at the same time; a slow or broken source is
    reported as such and never holds the rest up beyond SECTION_SECONDS."""
    now = now or _now()
    where, source = (place, "asked") if place else region()
    jobs: dict[str, Callable[[], dict]] = {
        "date": lambda: date_section(now),
        "weather": lambda: weather_section(where),
        "schedule": lambda: schedule_section(now),
        "reminders": lambda: reminders_section(now),
        "payments": lambda: payments_section(now),
        "news": news_section,
        # Jobs left half done, long jobs worth keeping as a skill (app/agent/followups.py).
        "followups": _followups_section,
        "security": security_section,
    }
    out: dict[str, Any] = {"region": where, "region_source": source}
    wanted = [k for k in include if k in jobs]
    pool = ThreadPoolExecutor(max_workers=max(1, len(wanted)))
    try:
        futures = {k: pool.submit(jobs[k]) for k in wanted}
        for k, fut in futures.items():
            try:
                out[k] = fut.result(timeout=SECTION_SECONDS)
            except Exception as exc:  # noqa: BLE001 - one source down never sinks the briefing
                out[k] = {"status": "unavailable", "reason": type(exc).__name__}
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return out


def summary(found: dict) -> str:
    """The briefing as plain facts for the model to put in its own words."""
    lines = []
    d = found.get("date") or {}
    if d.get("status") == "ok":
        lines.append(f"今天 {d['date']}（{d['weekday']}{('，' + d['lunar']) if d.get('lunar') else ''}），現在 {d['time']}。")
    w = found.get("weather") or {}
    if w.get("status") == "ok":
        where = w.get("location") or found.get("region")
        note = "（使用者還沒告訴我住哪，這是預設地區；可以問他要不要記住所在地）" \
            if found.get("region_source") == "default" else ""
        lines.append(f"天氣・{where}{note}：{w['condition']}，{w['temp_min']}–{w['temp_max']}°C，"
                     f"降雨機率 {w['rain_prob']}%。")
    elif "weather" in found:
        lines.append("天氣：這次查不到（來源沒有回應），不要編。")
    s = found.get("schedule") or {}
    if s.get("status") == "ok":
        today = s.get("today") or []
        lines.append("今天行程：" + ("；".join(e["text"] + ("（已過）" if e["past"] else "") for e in today)
                                 if today else "沒有排行程。"))
        if s.get("tomorrow_morning"):
            lines.append("明天上午：" + "；".join(e["text"] for e in s["tomorrow_morning"]))
    r = found.get("reminders") or {}
    if r.get("status") == "ok":
        items = r.get("items") or []
        lines.append("今天還會提醒：" + ("；".join(f"{i['time']} {i['title']}" for i in items) if items else "沒有。"))
    p = found.get("payments") or {}
    if p.get("status") == "ok":
        items = p.get("items") or []
        lines.append(f"{PAYMENT_DAYS} 天內要繳的：" + (
            "；".join(f"{i['title']}（{'今天' if i['days_left'] == 0 else str(i['days_left']) + ' 天後'}）"
                     for i in items) if items else "行事曆和提醒裡沒有。"))
    n = found.get("news") or {}
    if n.get("status") == "ok":
        lines.append("頭條：" + "；".join(i["title"] for i in n["items"]))
    elif "news" in found:
        lines.append("新聞：這次讀不到頭條。")
    f = found.get("followups") or {}
    if f.get("status") == "ok":
        from app.agent import followups

        lines += followups.summary_lines(f)
    sec = found.get("security") or {}
    if sec.get("status") == "ok" and (sec.get("problems") or sec.get("caught")):
        lines.append("電腦安全（要提醒）：" + "；".join(list(sec.get("problems") or []) + (
            ["這一週防毒抓到：" + "、".join(sec["caught"])] if sec.get("caught") else [])))
    return "\n".join(lines)
