"""How much 小言 does on a social platform, kept across restarts: the volume limits.

Owner, 2026-11-15: 「要讓小言可以經營網路上的社群 要可以回覆留言按讚 … 操作不能太快 會讓使用者帳號
被封鎖」 (the owner's Threads account had been suspended once, 2026-11-06). What a platform
limits is HOW MANY likes and comments come from one account in an hour and a day.

So each like and each reply / comment / post (a press of the platform's commit button)
is counted per platform, on disk; before the next one:
* the hour's and the day's allowance is checked (`LIMITS`) - over it, the action is
  refused with when it can go on, and the work done so far is kept;
* a fixed minimum interval since the last one of the same kind is kept (`MIN_GAP`).

Fixed numbers, on purpose (owner, M9-B, 2026-11-16): an even, predictable rate limit, not
random 「human」 gaps or breaks meant to look like a person. The numbers are below what is
commonly said to be safe (platforms publish no limits; community guides put Instagram at
roughly 60 likes and 20-30 comments an hour for an established account).
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Optional

from app import paths

LIMITS = {                       # (per hour, per day), per platform
    "like": (30, 150),
    "reply": (12, 60),
}
MIN_GAP = {"like": 10.0, "reply": 60.0}   # seconds between two of the same kind
KEEP_S = 26 * 3600

_LOCK = threading.Lock()


def _path() -> Path:
    return Path(paths.DATA_ROOT) / "social" / "actions.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save(data: dict) -> None:
    try:
        from app.files import atomic

        atomic.write_text(_path(), json.dumps(data, ensure_ascii=False))
    except Exception:  # noqa: BLE001 - counting is never worth a failed action
        pass


def platform_of(host: str) -> str:
    h = (host or "").lower()
    for name, hosts in (("facebook", ("facebook.com", "fb.com")), ("instagram", ("instagram.com",)),
                        ("threads", ("threads.net", "threads.com")), ("x", ("x.com", "twitter.com")),
                        ("tiktok", ("tiktok.com",)), ("linkedin", ("linkedin.com",))):
        if any(h == x or h.endswith("." + x) for x in hosts):
            return name
    return h


def counts(platform: str, kind: str, now: Optional[float] = None) -> tuple[int, int]:
    """(this hour, today) for a platform and kind."""
    now = time.time() if now is None else now
    times = [t for t in (_load().get(platform, {}).get(kind) or []) if now - t <= KEEP_S]
    return sum(1 for t in times if now - t <= 3600), sum(1 for t in times if now - t <= 24 * 3600)


def check(platform: str, kind: str, now: Optional[float] = None) -> Optional[dict]:
    """A refusal when the hour's or the day's allowance is used up; None to go on."""
    if kind not in LIMITS or not platform:
        return None
    now = time.time() if now is None else now
    hour, day = counts(platform, kind, now)
    per_hour, per_day = LIMITS[kind]
    word = {"like": "按讚", "reply": "留言回覆"}[kind]
    if day >= per_day:
        return {"success": False, "error_type": "social_daily_limit",
                "error_message": (f"今天在這個平台已經{word} {day} 次，到了每天的上限。為了不讓帳號被平台當成自動程式限制，"
                                  "今天先到這裡，明天再繼續；已經做好的都保留著。"),
                "retry_after_min": 24 * 60}
    if hour >= per_hour:
        times = sorted(t for t in (_load().get(platform, {}).get(kind) or []) if now - t <= 3600)
        wait = max(1, int((3600 - (now - times[0])) / 60) + 1) if times else 60
        return {"success": False, "error_type": "social_hourly_limit",
                "error_message": (f"這一個小時已經{word} {hour} 次，先休息一下，大約 {wait} 分鐘後再繼續，"
                                  "免得帳號被平台限制；已經做好的都保留著。"),
                "retry_after_min": wait}
    return None


def wait_before(platform: str, kind: str, *, now: Optional[float] = None) -> float:
    """Seconds still to wait for the fixed minimum interval since the last one of its kind."""
    if kind not in MIN_GAP or not platform:
        return 0.0
    now = time.time() if now is None else now
    last = max((_load().get(platform, {}).get(kind) or [0.0]))
    return max(0.0, MIN_GAP[kind] - (now - last))


def note(platform: str, kind: str, now: Optional[float] = None) -> None:
    if kind not in LIMITS or not platform:
        return
    now = time.time() if now is None else now
    with _LOCK:
        data = _load()
        kinds = data.setdefault(platform, {})
        kinds[kind] = [t for t in (kinds.get(kind) or []) if now - t <= KEEP_S] + [now]
        _save(data)


def today(platform: str = "") -> dict:
    """What was done today, per platform and kind (for the owner and the model)."""
    now = time.time()
    out = {}
    for name, kinds in _load().items():
        if platform and name != platform:
            continue
        out[name] = {k: counts(name, k, now)[1] for k in kinds}
    return out


def reset() -> None:
    """Nothing is kept in memory any more (the counts are on disk); kept for callers."""
    return None
