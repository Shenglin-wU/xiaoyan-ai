"""The owner's calendar: events with a time, a place, and an optional reminder before.

A reminder is not an appointment. 「下週三下午三點跟王經理開會，前30分鐘提醒我」 was
booked as a 15:00 reminder titled with the whole sentence; the meeting itself was
nowhere, and 「我下週有什麼行程」 could only list reminders. Here the meeting is an
event (start, end, place), its reminder is a separate one-off routine at 14:30 that
fires like every other reminder, and a list shows both. Kept as a small JSON file
under the data root; exported as .ics so it opens in Google Calendar, Outlook or a
phone.
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from app import paths

DEFAULT_MINUTES = 60
_LOCK = threading.Lock()


def _file() -> Path:
    folder = paths.DATA_ROOT / "calendar"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "events.json"


def _load() -> list[dict]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save(events: list[dict]) -> None:
    from app.files import atomic

    atomic.write_text(_file(), json.dumps(events, ensure_ascii=False, indent=1))


def _tz():
    from app.agent import one_off_time

    return one_off_time._tz(one_off_time.DEFAULT_TZ)


def _now() -> datetime:
    return datetime.now(_tz())


def _at(value: str) -> datetime:
    at = datetime.fromisoformat(value)
    return at if at.tzinfo else at.replace(tzinfo=_tz())


def parse_when(text: str, *, now: Optional[datetime] = None) -> dict:
    """{"at", "all_day"} from 「下週三下午三點」 / 「10月25日」 / 「2026-10-25 09:30」, or
    {"error": reason}."""
    from app.agent import one_off_time

    raw = (text or "").strip()
    if not raw:
        return {"error": "no_time"}
    try:                                       # an ISO time the model already worked out
        at = datetime.fromisoformat(raw.replace("/", "-"))
        at = at if at.tzinfo else at.replace(tzinfo=_tz())
        all_day = len(raw) <= 10
        return {"at": at, "all_day": all_day}
    except ValueError:
        pass
    got = one_off_time._resolve_event(raw, now=now)
    if got.get("at") is None:
        return {"error": got.get("reason") or "time_not_understood"}
    at = got["at"]
    if not got.get("named_clock"):
        at = at.replace(hour=0, minute=0)
        return {"at": at, "all_day": True}
    return {"at": at, "all_day": False}


def _overlaps(a_start: datetime, a_end: datetime, b: dict) -> bool:
    b_start = _at(b["start"])
    b_end = _at(b["end"]) if b.get("end") else b_start + timedelta(minutes=DEFAULT_MINUTES)
    return a_start < b_end and b_start < a_end


def add(*, title: str, when: str, end: str = "", minutes: Optional[float] = None,
        location: str = "", notes: str = "", remind_before: Optional[float] = None,
        now: Optional[datetime] = None) -> dict[str, Any]:
    """Store an event (and its reminder). {ok, event, conflicts, reminder} or {ok: False, reason}."""
    title = (title or "").strip(" 。")
    if not title:
        return {"ok": False, "reason": "no_title"}
    start = parse_when(when, now=now)
    if "error" in start:
        return {"ok": False, "reason": start["error"]}
    at, all_day = start["at"], start["all_day"]
    current = now or _now()
    if (at + timedelta(days=1) if all_day else at) <= current:
        return {"ok": False, "reason": "in_the_past"}
    if end:
        stop = parse_when(end, now=now)
        if "error" in stop:
            return {"ok": False, "reason": "end_" + stop["error"]}
        finish = stop["at"]
        if finish <= at and not stop["all_day"]:      # 「三點到五點」: only a clock was given
            finish = at.replace(hour=finish.hour, minute=finish.minute)
    else:
        finish = at + (timedelta(days=1) if all_day else timedelta(minutes=float(minutes or DEFAULT_MINUTES)))
    if finish <= at:
        return {"ok": False, "reason": "end_before_start"}
    with _LOCK:
        events = _load()
        conflicts = [e for e in events if not all_day and not e.get("all_day")
                     and _overlaps(at, finish, e)]
        event = {"id": uuid.uuid4().hex[:8], "title": title[:80], "start": at.isoformat(),
                 "end": finish.isoformat(), "all_day": all_day, "location": (location or "").strip()[:120],
                 "notes": (notes or "").strip()[:500], "created": current.isoformat(),
                 "reminder_id": None, "reminder_at": None}
        reminder = None
        if remind_before is not None and float(remind_before) >= 0:
            reminder = _book_reminder(event, at, float(remind_before), current)
            if reminder.get("id"):
                event["reminder_id"], event["reminder_at"] = reminder["id"], reminder["at"]
        events.append(event)
        events.sort(key=lambda e: e["start"])
        _save(events)
    return {"ok": True, "event": event, "conflicts": conflicts, "reminder": reminder}


def _book_reminder(event: dict, at: datetime, minutes: float, current: datetime) -> dict:
    from app.routines import store

    base = at.replace(hour=9, minute=0) if event["all_day"] else at
    ring = base - timedelta(minutes=minutes)
    if ring <= current:
        return {"skipped": "in_the_past", "at": ring.isoformat()}
    clock = "" if event["all_day"] else f"{at:%H:%M} "
    place = f"（{event['location']}）" if event["location"] else ""
    try:
        routine = store.create_once(run_at=ring, title=f"{clock}{event['title']}"[:40],
                                    instruction=f"提醒我：{clock}{event['title']}{place}",
                                    requires_confirmation=False, auto_run_allowed=True)
    except ValueError:
        return {"skipped": "in_the_past", "at": ring.isoformat()}
    return {"id": routine.get("id"), "at": ring.isoformat()}


def between(start: datetime, stop: datetime) -> list[dict]:
    """Events touching [start, stop), in time order."""
    out = []
    for e in _load():
        s = _at(e["start"])
        f = _at(e["end"]) if e.get("end") else s + timedelta(minutes=DEFAULT_MINUTES)
        if s < stop and f > start:
            out.append(e)
    return sorted(out, key=lambda e: e["start"])


def find(query: str = "", *, on_date: str = "") -> list[dict]:
    """Events whose title / place mention the words, optionally on one day."""
    words = [w for w in (query or "").replace("，", " ").split() if w]
    out = []
    for e in _load():
        text = f"{e['title']} {e.get('location', '')} {e.get('notes', '')}"
        if words and not all(w in text for w in words):
            continue
        if on_date and not e["start"].startswith(on_date):
            continue
        out.append(e)
    return sorted(out, key=lambda e: e["start"])


def update(event_id: str, *, when: str = "", end: str = "", minutes: Optional[float] = None,
           title: str = "", location: Optional[str] = None, notes: Optional[str] = None,
           remind_before: Optional[float] = None, now: Optional[datetime] = None) -> dict[str, Any]:
    """Change an event in place: 「改到四點」 keeps its length and moves its reminder
    with it; a new place or title changes only that. {ok, event, before, conflicts}."""
    from app.routines import store

    current = now or _now()
    with _LOCK:
        events = _load()
        hit = next((e for e in events if e["id"] == event_id), None)
        if hit is None:
            return {"ok": False, "reason": "not_found"}
        before = dict(hit)
        start, finish = _at(hit["start"]), _at(hit["end"]) if hit.get("end") else None
        length = (finish - start) if finish else timedelta(minutes=DEFAULT_MINUTES)
        if when:
            got = parse_when(when, now=current)
            if "error" in got:
                return {"ok": False, "reason": got["error"]}
            new = got["at"]
            if not _names_a_day(when):
                # 「改到四點」: a clock only - the same day, at four.
                start = start.replace(hour=new.hour, minute=new.minute)
                hit["all_day"] = False
            elif got["all_day"] and not hit.get("all_day"):
                # 「改到後天」: a day only - that day, at the same time.
                start = new.replace(hour=start.hour, minute=start.minute)
            else:
                start = new
                hit["all_day"] = bool(got["all_day"])
            if (start + timedelta(days=1) if hit.get("all_day") else start) <= current:
                return {"ok": False, "reason": "in_the_past"}
        if end:
            stop = parse_when(end, now=current)
            if "error" in stop:
                return {"ok": False, "reason": "end_" + stop["error"]}
            finish = start.replace(hour=stop["at"].hour, minute=stop["at"].minute)
        elif minutes:
            finish = start + timedelta(minutes=float(minutes))
        else:
            finish = start + (timedelta(days=1) if hit.get("all_day") else length)
        if finish <= start:
            return {"ok": False, "reason": "end_before_start"}
        hit["start"], hit["end"] = start.isoformat(), finish.isoformat()
        if title.strip():
            hit["title"] = title.strip(" 。")[:80]
        if location is not None:
            hit["location"] = location.strip()[:120]
        if notes is not None:
            hit["notes"] = notes.strip()[:500]
        # The reminder keeps its lead time unless a new one was asked for.
        lead = remind_before
        if lead is None and hit.get("reminder_at"):
            # Measured from the same base the reminder was booked from: an all-day
            # event is reminded from 09:00, not from its 00:00 start - measured from
            # midnight, 「the day before」 moved nine hours early and a same-day
            # reminder came out negative and was dropped.
            old_start = _at(before["start"])
            if before.get("all_day"):
                old_start = old_start.replace(hour=9, minute=0)
            lead = (old_start - _at(hit["reminder_at"])).total_seconds() / 60
        if hit.get("reminder_id"):
            try:
                store.disable(int(hit["reminder_id"]))
            except Exception:  # noqa: BLE001
                pass
            hit["reminder_id"] = hit["reminder_at"] = None
        reminder = None
        if lead is not None and float(lead) >= 0:
            reminder = _book_reminder(hit, start, float(lead), current)
            if reminder.get("id"):
                hit["reminder_id"], hit["reminder_at"] = reminder["id"], reminder["at"]
        others = [e for e in events if e["id"] != event_id]
        conflicts = [e for e in others if not hit.get("all_day") and not e.get("all_day")
                     and _overlaps(start, finish, e)]
        events.sort(key=lambda e: e["start"])
        _save(events)
    return {"ok": True, "event": hit, "before": before, "conflicts": conflicts, "reminder": reminder}


def _names_a_day(text: str) -> bool:
    import re

    return bool(re.search(r"今天|明天|後天|大後天|昨天|週|周|星期|禮拜|\d+\s*[月/\-]\s*\d+|\d{4}-\d{2}-\d{2}|號|日", text or ""))


def remove(event_id: str) -> Optional[dict]:
    """Take the event off the calendar and stop its reminder."""
    from app.routines import store

    with _LOCK:
        events = _load()
        hit = next((e for e in events if e["id"] == event_id), None)
        if hit is None:
            return None
        _save([e for e in events if e["id"] != event_id])
    if hit.get("reminder_id"):
        try:
            store.disable(int(hit["reminder_id"]))
        except Exception:  # noqa: BLE001 - a reminder already gone is fine
            pass
    return hit


def describe(event: dict) -> str:
    s = _at(event["start"])
    week = "一二三四五六日"[s.weekday()]
    if event.get("all_day"):
        when = f"{s.month}/{s.day}（{week}）整天"
    else:
        f = _at(event["end"]) if event.get("end") else s + timedelta(minutes=DEFAULT_MINUTES)
        when = f"{s.month}/{s.day}（{week}）{s:%H:%M}–{f:%H:%M}"
    place = f"，{event['location']}" if event.get("location") else ""
    return f"{when} {event['title']}{place}"


def to_ics(events: list[dict]) -> str:
    """An iCalendar file Google Calendar / Outlook / a phone can import."""
    def esc(text: str) -> str:
        return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    def utc(value: str) -> str:
        from datetime import timezone

        return _at(value).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Xiaoyan AI//Calendar//ZH-TW",
             "CALSCALE:GREGORIAN"]
    stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    for e in events:
        lines += ["BEGIN:VEVENT", f"UID:{e['id']}@xiaoyan.local", f"DTSTAMP:{stamp}",
                  f"SUMMARY:{esc(e['title'])}"]
        if e.get("all_day"):
            s = _at(e["start"])
            lines += [f"DTSTART;VALUE=DATE:{s:%Y%m%d}", f"DTEND;VALUE=DATE:{s + timedelta(days=1):%Y%m%d}"]
        else:
            lines += [f"DTSTART:{utc(e['start'])}", f"DTEND:{utc(e['end'] or e['start'])}"]
        if e.get("location"):
            lines.append(f"LOCATION:{esc(e['location'])}")
        if e.get("notes"):
            lines.append(f"DESCRIPTION:{esc(e['notes'])}")
        if e.get("reminder_at") and not e.get("all_day"):
            minutes = int((_at(e["start"]) - _at(e["reminder_at"])).total_seconds() // 60)
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{esc(e['title'])}",
                      f"TRIGGER:-PT{max(0, minutes)}M", "END:VALARM"]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
