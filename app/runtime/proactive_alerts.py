"""Proactive alerts the owner switched on: 小言 looks ahead without being asked.

The scheduler only ran routines the owner had booked; nothing looked at tomorrow on
their behalf. With 「開啟主動提醒」 each evening (19:00-21:00, once) it reads tomorrow's
forecast where the owner lives, and when rain is likely it books a 07:30 reminder to
take an umbrella and says so - the reminder is a normal one, cancelled with 「帶傘不用
做」. Off by default; 「關閉主動提醒」 turns it off. Facts only: no home region known,
no forecast - nothing is said or booked.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

TAIPEI = timezone(timedelta(hours=8))
SETTING = "proactive_alerts"
LAST_RAIN_CHECK = "proactive_rain_checked_date"
EVENING = (19, 21)
RAIN_AT = 60

_ON_RE = re.compile(r"(?:開啟|打開|啟用|開|要)\s*(?:主動|自動)\s*(?:提醒|通知|關心)")
_OFF_RE = re.compile(r"(?:關閉|關掉|停用|關|不要)\s*(?:主動|自動)\s*(?:提醒|通知|關心)")


def enabled() -> bool:
    from app.db import database

    return bool(database.get_setting(SETTING, False))


def command(message: str) -> Optional[str]:
    """'on' / 'off' when the owner switches proactive alerts, else None."""
    text = (message or "").strip()
    if len(text) > 20:
        return None
    if _OFF_RE.search(text):
        return "off"
    if _ON_RE.search(text):
        return "on"
    return None


def switch(state: str) -> str:
    """Apply 'on'/'off' and say what that means, with the facts it depends on."""
    from app.db import database

    on = state == "on"
    database.set_setting(SETTING, on)
    if not on:
        return "主動提醒關掉了，之後不會自己幫你排帶傘提醒。"
    region = str(database.get_setting("user_default_region", "") or "").strip()
    if not region:
        return ("主動提醒開了。不過我還不知道你住哪裡，跟我說「我住在…」之後，"
                "每天傍晚我就會看隔天的天氣，會下雨就幫你排早上 7:30 的帶傘提醒。")
    return (f"主動提醒開了。每天傍晚我會看明天{region}的天氣，"
            "降雨機率高就幫你排早上 7:30 的帶傘提醒，再跟你說一聲。")


def _forecast(region: str) -> list:
    from app.tools import registry

    res = registry.dispatch("weather", {"location": region, "days": 2})
    return list(((getattr(res, "data", None) or {}).get("days") or [])) if getattr(res, "success", False) else []


def _book(task: str) -> bool:
    from app.routines import reminders

    return bool(reminders.book(task, "明天早上七點半").get("ok"))


def _tell(message: str) -> None:
    from app.runtime import notifications

    notifications.add("proactive", "明天可能下雨", message)
    try:
        from app.orb import voice_out
        from app.voice import runtime as voice_runtime

        if voice_runtime.server_may_speak():
            voice_runtime.wait_until_owner_is_quiet()
            voice_out.speak(message, after_current=True)
    except Exception:  # noqa: BLE001 - the notification stands even when nothing speaks
        pass


def evening_rain(now: Optional[datetime] = None, *,
                 forecast: Optional[Callable[[str], list]] = None,
                 book: Optional[Callable[[str], bool]] = None,
                 tell: Optional[Callable[[str], None]] = None) -> Optional[str]:
    """Check tomorrow once each evening; book and announce an umbrella reminder when
    rain is likely. Returns what was said, or None."""
    from app.db import database

    if not enabled():
        return None
    now = (now or datetime.now(TAIPEI)).astimezone(TAIPEI)
    if not (EVENING[0] <= now.hour < EVENING[1]):
        return None
    today = now.date().isoformat()
    if str(database.get_setting(LAST_RAIN_CHECK, "") or "") == today:
        return None
    region = str(database.get_setting("user_default_region", "") or "").strip()
    if not region:
        return None
    days = (forecast or _forecast)(region)
    if len(days) < 2:
        return None                                    # no forecast: asked again next tick
    # Once an evening, rain or not - marked only once a forecast came back: marked
    # before, a network failure at 19:00 skipped that evening's check.
    database.set_setting(LAST_RAIN_CHECK, today)
    tomorrow = days[1] or {}
    try:
        chance = int(float(tomorrow.get("rain_prob")))
    except (TypeError, ValueError):
        return None
    if chance < RAIN_AT:
        return None
    # Titled plainly so 「帶傘不用做」 - the words the message tells the owner to use -
    # finds it by name.
    if not (book or _book)("帶傘"):
        return None
    message = (f"明天{region}降雨機率 {chance}%（{tomorrow.get('condition') or '可能下雨'}），"
               "我排好明早 7:30 提醒你帶傘了；不需要的話說「帶傘不用做」。")
    (tell or _tell)(message)
    return message
