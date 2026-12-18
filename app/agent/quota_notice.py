"""What an ordinary person is told about a free AI key's daily allowance.

A free Gemini key has a small allowance per model per day; 小言 walks through the free
models as each one is spent. The person only ever saw the end of it - 「下午 3～4 點會
恢復」 - with no warning before and no exact time (2026-10-22). Here: the time it comes
back in Taiwan's clock, the message when everything is spent, and ONE heads-up a day
when only the last free models are left.
"""

from __future__ import annotations

import datetime as dt
from typing import Optional

TAIPEI = dt.timezone(dt.timedelta(hours=8))
HEADS_UP_KEY = "quota_heads_up_day"
GUIDE = "https://twfzai.com/guide/api-key#free-key"


def back_at(now: Optional[float] = None) -> str:
    """「今天下午 3:00」 / 「明天下午 4:00」: when the free allowance comes back."""
    from app.agent import model_availability

    reset = dt.datetime.fromtimestamp(model_availability.next_daily_reset(now), TAIPEI)
    today = dt.datetime.fromtimestamp(now, TAIPEI).date() if now is not None else dt.datetime.now(TAIPEI).date()
    day = "今天" if reset.date() == today else "明天" if reset.date() == today + dt.timedelta(days=1) else \
        f"{reset.month}/{reset.day}"
    hour = reset.hour
    part = "凌晨" if hour < 6 else "上午" if hour < 12 else "中午" if hour == 12 else "下午" if hour < 18 else "晚上"
    shown = hour if hour <= 12 else hour - 12
    return f"{day}{part} {shown}:{reset.minute:02d}"


def spent_message(now: Optional[float] = None) -> str:
    return (f"今天免費的 AI 額度用完了，{back_at(now)} 會恢復，到時候再跟我說就好。"
            f"想不受每天的限制，可以幫金鑰開啟付費（用多少付多少），做法在這裡：{GUIDE}")


def heads_up(now: Optional[float] = None) -> str:
    """Once a day, when at most two free models are left: a one-line warning, else ""."""
    from app.agent import model_availability, model_router
    from app.db import database

    chain = model_router.free_tier_chain("gemini")
    spent = [m for m in model_availability.spent_today("gemini") if m in chain]
    if not chain or not spent or len(chain) - len(spent) > 2:
        return ""
    today = (dt.datetime.fromtimestamp(now, TAIPEI) if now is not None else dt.datetime.now(TAIPEI)).date()
    if str(database.get_setting(HEADS_UP_KEY, "") or "") == today.isoformat():
        return ""
    database.set_setting(HEADS_UP_KEY, today.isoformat())
    return f"（提醒：今天免費的 AI 額度快用完了，{back_at(now)} 會重新補滿。）"
