"""Time-sensitive topics have an end date (Phase 3, freshness protection, owner 2026-11-16).

The M3-M4 simulation put an important news item on the sixth day after it appeared. The
owner asked NOT to guess importance from keywords (that is for a later AI test), but to
stop stale news from being scheduled or published. So:

  evergreen   never expires
  news        may go out until `news_expire_days` after the newest source's date
              (default 3); it must also have been SEEN AGAIN in a collection within
              `recheck_hours` (default 36) of being prepared or published - news nobody
              rechecked is uncertain and waits for the owner
  occasion    may go out until the day itself (a Christmas post after Christmas is wrong)

A news topic is SUPERSEDED when a newer item has joined its story since the draft was
written (the draft speaks from older sources).

Checked three times: when the calendar is planned (an expired topic takes no slot, a
locked slot whose topic expired is replaced and said), when a draft is prepared, and just
before it is published (an expired, superseded or unrechecked topic is held for review,
never published by itself). All rules; nothing here judges how important a story is.
"""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from typing import Any, Optional

DEFAULTS = {"news_expire_days": 3, "recheck_hours": 36}
FRESH, EXPIRED, SUPERSEDED, UNRECHECKED, UNDATED = "fresh", "expired", "superseded", "unrechecked", "undated"
STATUS_ZH = {FRESH: "還在時效內", EXPIRED: "過期", SUPERSEDED: "有更新的消息", UNRECHECKED: "太久沒有重新確認",
             UNDATED: "沒有日期，無法判斷時效"}


def rules(profile: Optional[dict]) -> dict[str, int]:
    p = profile or {}
    out = {}
    for k, v in DEFAULTS.items():
        try:
            out[k] = max(0, int(p.get(k) if p.get(k) is not None else v))
        except (TypeError, ValueError):
            out[k] = v
    return out


def last_day(kind: str, *, newest: str = "", occasion_date: str = "", expire_days: int = 3) -> Optional[str]:
    """The last date (ISO) this topic may go out; None for evergreen; '' when unknown."""
    if kind == "news":
        try:
            return (date.fromisoformat(newest) + timedelta(days=expire_days)).isoformat()
        except (TypeError, ValueError):
            return ""
    if kind == "occasion":
        return occasion_date or ""
    return None


def check(info: dict[str, Any], when: datetime, *, now: Optional[float] = None,
          recheck_hours: int = 36, newer_item: Optional[dict] = None) -> dict[str, Any]:
    """Is this topic still fit to go out at `when`? info: {kind, last_day, published_at,
    verified_at}. Returns {ok, status, status_zh, why}."""
    kind = info.get("kind")
    if kind not in ("news", "occasion"):
        return {"ok": True, "status": FRESH, "status_zh": STATUS_ZH[FRESH], "why": "常青內容，沒有時效"}
    last = info.get("last_day")
    if last == "":
        return _no(UNDATED, "沒有發布日期，無法確定還是不是最近的事")
    if last and when.date().isoformat() > last:
        what = "新聞" if kind == "news" else "節日"
        return _no(EXPIRED, f"{what}的時效到 {last[5:].replace('-', '/')} 為止，{when.strftime('%m/%d')} 已經過期"
                   + (f"（來源日期 {str(info.get('published_at'))[5:].replace('-', '/')}）" if info.get("published_at") else ""))
    if kind == "news":
        if newer_item:
            return _no(SUPERSEDED, f"同一件事有更新的消息：{str(newer_item.get('published_at'))[5:].replace('-', '/')}"
                       f"「{str(newer_item.get('title'))[:30]}」，草稿用的是比較舊的資料")
        seen = float(info.get("verified_at") or 0)
        ref = now if now is not None else time.time()
        if not seen or (ref - seen) > recheck_hours * 3600:
            hours = int((ref - seen) // 3600) if seen else None
            return _no(UNRECHECKED, f"這則消息 {hours} 小時沒有重新確認（超過 {recheck_hours} 小時就要你看過）"
                       if hours is not None else "這則消息沒有確認時間")
    return {"ok": True, "status": FRESH, "status_zh": STATUS_ZH[FRESH],
            "why": f"時效到 {str(last)[5:].replace('-', '/')}" if last else "在時效內"}


def _no(status: str, why: str) -> dict[str, Any]:
    return {"ok": False, "status": status, "status_zh": STATUS_ZH[status], "why": why}
