"""The first greeting of the day is answered with the day.

「早安」 got 「早安！我隨時候命，今天有什麼任務要交給我嗎？」 - polite, and empty. An
assistant that knows where you live and what you booked says what the day holds:
the weather there and the reminders still to come. Only when the owner greets first
(nothing is pushed), once a day, before 14:00, and only with facts it actually has -
no home region known means no weather, nothing booked means nothing said about it.
The sentence is then said in 小言's own words by natural_reply, facts checked.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

TAIPEI = timezone(timedelta(hours=8))
LAST_BRIEF_KEY = "daily_brief_last_date"
BRIEF_BEFORE_HOUR = 14


def local_hour() -> int:
    return datetime.now(TAIPEI).hour


def enabled() -> bool:
    """On unless XIAOYAN_DAILY_BRIEF=0 (the offline suite sets it: no network there)."""
    return os.environ.get("XIAOYAN_DAILY_BRIEF", "1").strip() not in ("0", "false", "off")


def _weather_line(region: str) -> str:
    """Today's weather as the person reads it - the tool's own summary is written for
    the model (several days, and 「請依使用者問的日期回答」), so the weather route's
    one-day sentence is used."""
    from app.agent import weather_direct
    from app.tools import registry

    try:
        res = registry.dispatch("weather", {"location": region, "days": 1})
    except Exception:  # noqa: BLE001 - a brief without weather is still a brief
        return ""
    days = (getattr(res, "data", None) or {}).get("days") or []
    if not getattr(res, "success", False) or not days:
        return ""
    return weather_direct._day_summary(days, location=region, offset=0, fallback="")


def _todays_reminders(now: datetime) -> list[str]:
    from app.routines import store

    lines = []
    try:
        rows = store.list_routines()
    except Exception:  # noqa: BLE001
        return []
    for row in rows:
        raw = row.get("next_run_at")
        if not raw or not row.get("enabled", True):
            continue
        try:
            when = datetime.fromisoformat(raw)
        except ValueError:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        local = when.astimezone(TAIPEI)
        if local.date() == now.date() and local >= now:
            lines.append(f"{local:%H:%M} {row.get('title') or '提醒'}")
    return sorted(lines)[:4]


def brief(greeting: str, *, now: Optional[datetime] = None,
          get_setting: Optional[Callable[[str, str], str]] = None,
          set_setting: Optional[Callable[[str, str], None]] = None,
          weather: Optional[Callable[[str], str]] = None,
          reminders: Optional[Callable[[datetime], list[str]]] = None) -> Optional[str]:
    """The greeting plus what today holds, or None (not the first greeting today, too
    late in the day, switched off, or nothing worth saying)."""
    from app.db import database

    get_setting = get_setting or (lambda k, d: database.get_setting(k, d))
    set_setting = set_setting or (lambda k, v: database.set_setting(k, v))
    now = now or datetime.now(TAIPEI)
    if now.hour >= BRIEF_BEFORE_HOUR or "晚安" in (greeting or ""):
        return None
    today = now.date().isoformat()
    if str(get_setting(LAST_BRIEF_KEY, "") or "") == today:
        return None
    region = str(get_setting("user_default_region", "") or "").strip()
    weather_text = (weather or _weather_line)(region) if region else ""
    booked = (reminders or _todays_reminders)(now)
    if not weather_text and not booked:
        return None
    set_setting(LAST_BRIEF_KEY, today)
    parts = [greeting.rstrip("。！!") + "！"]
    if weather_text:
        parts.append(weather_text)
    if booked:
        parts.append(f"今天還有 {len(booked)} 個提醒：" + "、".join(booked) + "。")
    return "".join(parts)
