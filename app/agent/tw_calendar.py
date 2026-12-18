"""Taiwan's official working calendar: which days are off, which are make-up workdays.

「下一個連假是什麼時候」 (2026-10-25) was answered 「2027 元旦」 from news articles, while
the 12/25 行憲紀念日 long weekend (and the 10/26 補假 that very week) were in the
government's own calendar. The Directorate-General of Personnel Administration publishes
it on data.gov.tw (dataset 14718) as one CSV per ROC year: date, weekday, 是否放假
(2 = off, 0 = work), note. The file links are random, so the dataset's own API is read to
find them; each year is kept on disk and refreshed monthly, and an old copy is used when
the site cannot be reached - never a guessed holiday.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
from pathlib import Path
from typing import Optional

DATASET_API = "https://data.gov.tw/api/v2/rest/dataset/14718"
_NAME_RE = re.compile(r"^(\d{3})年中華民國政府行政機關辦公日曆表")
REFRESH_S = 30 * 86400
_MEMO: dict[int, dict] = {}


def _cache_file(year: int) -> Path:
    from app import paths

    folder = Path(paths.DATA_ROOT) / "tw_calendar"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{year}.json"


def _get(url: str, timeout: float = 20.0) -> bytes:
    import urllib.request

    from app.providers import http_client_factory

    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 XiaoyanAI"})
    with urllib.request.urlopen(req, timeout=timeout, context=http_client_factory.urllib_context()) as r:
        return r.read()


def _links() -> dict[int, str]:
    """ROC year -> CSV link, the last listed (newest revision) non-Google file per year."""
    data = json.loads(_get(DATASET_API).decode("utf-8"))
    out: dict[int, str] = {}
    for item in (data.get("result") or {}).get("distribution") or []:
        name = str(item.get("resourceDescription") or item.get("resourceName") or "")
        m = _NAME_RE.match(name)
        url = str(item.get("resourceDownloadUrl") or "")
        if m and url and "Google" not in name:
            out[int(m.group(1)) + 1911] = url
    return out


def parse_csv(raw: bytes) -> dict[str, dict]:
    """{'2026-12-25': {'off': True, 'note': '行憲紀念日'}, ...}"""
    for enc in ("utf-8-sig", "cp950", "big5"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("calendar_undecodable")
    days: dict[str, dict] = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.split(",")]
        if len(cells) < 3 or not re.fullmatch(r"\d{8}", cells[0]):
            continue
        d = cells[0]
        days[f"{d[:4]}-{d[4:6]}-{d[6:]}"] = {"off": cells[2] == "2",
                                             "note": cells[3] if len(cells) > 3 else ""}
    if len(days) < 360:
        raise ValueError("calendar_incomplete")
    return days


def year_days(year: int, *, fetch=None) -> Optional[dict[str, dict]]:
    """The official days of a year, or None when it is not published / not reachable."""
    if year in _MEMO and time.time() - _MEMO[year]["at"] < 3600:
        return _MEMO[year]["days"]
    cached = None
    try:
        cached = json.loads(_cache_file(year).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        cached = None
    if cached and time.time() - float(cached.get("fetched_at") or 0) < REFRESH_S:
        _MEMO[year] = {"at": time.time(), "days": cached["days"]}
        return cached["days"]
    try:
        get = fetch or _get
        link = (_links() if fetch is None else fetch("links")).get(year)
        if link:
            days = parse_csv(get(link))
            _cache_file(year).write_text(json.dumps({"fetched_at": time.time(), "days": days},
                                                    ensure_ascii=False), encoding="utf-8")
            _MEMO[year] = {"at": time.time(), "days": days}
            return days
    except Exception:  # noqa: BLE001 - the site down: an older copy beats no answer
        pass
    if cached:
        return cached["days"]
    return None


def day(date: dt.date) -> Optional[dict]:
    days = year_days(date.year)
    if not days:
        return None
    info = days.get(date.isoformat())
    if info is None:
        return None
    weekend = date.weekday() >= 5
    return {"date": date.isoformat(), "weekday": "一二三四五六日"[date.weekday()],
            "off": info["off"], "note": info["note"],
            "makeup_workday": weekend and not info["off"]}


def long_weekends(start: dt.date, *, count: int = 3, min_days: int = 3) -> list[dict]:
    """The next runs of `min_days`+ days off in a row from `start` (a run in progress
    counts), with the holidays that make them."""
    out: list[dict] = []
    # Asked on a Sunday of a long weekend: the run began before today and still counts.
    cur = start
    while (prev := day(cur - dt.timedelta(days=1))) and prev["off"] and (start - cur).days < 10:
        cur -= dt.timedelta(days=1)
    run: list[dict] = []
    limit = start + dt.timedelta(days=400)
    while cur <= limit and len(out) < count:
        info = day(cur)
        if info is None:
            break
        if info["off"]:
            run.append(info)
        else:
            if len(run) >= min_days:
                out.append(_run(run))
            run = []
        cur += dt.timedelta(days=1)
    if len(run) >= min_days and len(out) < count:
        out.append(_run(run))
    return out


def _run(run: list[dict]) -> dict:
    names = []
    for d in run:
        note = d["note"]
        if note and note not in ("補假", "補行上班") and note not in names:
            names.append(note)
    return {"first": run[0]["date"], "last": run[-1]["date"], "days": len(run), "holidays": names}


def holidays_of(year: int) -> list[dict]:
    days = year_days(year) or {}
    return [{"date": d, "note": v["note"]} for d, v in sorted(days.items())
            if v["off"] and v["note"]]
