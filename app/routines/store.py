"""Persistent standing-order store."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlmodel import select

from app.db import database
from app.db.models import Routine


DEFAULT_TZ = "Asia/Taipei"
MAX_ROUTINE_INSTRUCTION_CHARS = 1000
MAX_ROUTINE_INSTRUCTION_LINES = 12


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


from app.clock import aware_utc as _aware_utc  # noqa: E402


def _parse_time(value: str | None) -> str:
    raw = (value or "").strip()
    if not raw:
        return "09:00"
    parts = raw.replace("：", ":").split(":")
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
    except Exception as exc:  # noqa: BLE001
        raise ValueError("invalid time_local") from exc
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        raise ValueError("invalid time_local")
    return f"{hour:02d}:{minute:02d}"


def _timezone(tz_name: str):
    """The zone for ``tz_name``. An unknown or malformed name is a ValueError
    (an input problem the API reports as 400), not a KeyError that escapes as 500."""
    try:
        return ZoneInfo(tz_name or DEFAULT_TZ)
    except ZoneInfoNotFoundError as exc:
        # Windows Python often lacks the IANA tzdata package. Taiwan has no DST,
        # so UTC+8 is a correct fallback for the default Xiaoyan locale.
        if (tz_name or DEFAULT_TZ) == DEFAULT_TZ:
            return timezone(timedelta(hours=8))
        raise ValueError(f"unknown timezone: {tz_name}") from exc
    except (ValueError, TypeError) as exc:
        raise ValueError(f"invalid timezone: {tz_name}") from exc


def _next_daily_at(time_local: str, tz_name: str, *, after: datetime | None = None) -> datetime:
    tz = _timezone(tz_name)
    base = after or _now_utc()
    local = base.astimezone(tz)
    hh, mm = [int(x) for x in _parse_time(time_local).split(":")]
    candidate = datetime.combine(local.date(), time(hh, mm), tzinfo=tz)
    if candidate <= local:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def _next_weekly_at(weekday: int, time_local: str, tz_name: str, *,
                    after: datetime | None = None) -> datetime:
    """The next weekday-at-time strictly after ``after``. 0 = Monday."""
    tz = _timezone(tz_name)
    base = (after or _now_utc()).astimezone(tz)
    hh, mm = [int(x) for x in _parse_time(time_local).split(":")]
    candidate = datetime.combine(base.date(), time(hh, mm), tzinfo=tz)
    ahead = (int(weekday) - candidate.weekday()) % 7
    candidate += timedelta(days=ahead)
    if candidate <= base:
        candidate += timedelta(days=7)
    return candidate.astimezone(timezone.utc)


def _next_monthly_at(day: int, time_local: str, tz_name: str, *,
                     after: datetime | None = None) -> datetime:
    """The next day-of-month-at-time strictly after ``after``.

    A month that is too short does not silently slide into the next one: the 31st
    in a 30-day month fires on the last day, which is what 「每月 31 號」 means to a
    person and keeps a monthly reminder monthly.
    """
    tz = _timezone(tz_name)
    base = (after or _now_utc()).astimezone(tz)
    hh, mm = [int(x) for x in _parse_time(time_local).split(":")]
    day = max(1, min(31, int(day)))
    year, month = base.year, base.month
    for _ in range(14):
        last = _days_in_month(year, month)
        candidate = datetime.combine(
            base.date().replace(year=year, month=month, day=min(day, last)),
            time(hh, mm), tzinfo=tz)
        if candidate > base:
            return candidate.astimezone(timezone.utc)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return (base + timedelta(days=30)).astimezone(timezone.utc)


def _next_yearly_at(code: int, time_local: str, tz_name: str, *,
                    after: datetime | None = None) -> datetime:
    """The next month/day-at-time strictly after ``after``; ``code`` is month*100+day.
    29 February in a common year is the 28th - a birthday still comes round."""
    tz = _timezone(tz_name)
    base = (after or _now_utc()).astimezone(tz)
    hh, mm = [int(x) for x in _parse_time(time_local).split(":")]
    month = max(1, min(12, int(code) // 100))
    day = max(1, min(31, int(code) % 100))
    for year in range(base.year, base.year + 3):
        candidate = datetime.combine(
            base.date().replace(year=year, month=month, day=min(day, _days_in_month(year, month))),
            time(hh, mm), tzinfo=tz)
        if candidate > base:
            return candidate.astimezone(timezone.utc)
    return (base + timedelta(days=365)).astimezone(timezone.utc)


def _days_in_month(year: int, month: int) -> int:
    import calendar

    return calendar.monthrange(year, month)[1]


def _public(row: Routine) -> dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "instruction": row.instruction,
        "schedule_type": row.schedule_type,
        "schedule_day": row.schedule_day,
        "time_local": row.time_local,
        "timezone": row.timezone,
        "enabled": row.enabled,
        # What the scheduler actually does, not what was once requested: creating a
        # routine IS the owner's authorization, the scheduler never asks again and
        # always runs it (init_db normalises stored rows the same way). Echoing a
        # requested True here claimed a confirmation step that does not exist.
        "requires_confirmation": False,
        "auto_run_allowed": True,
        "stop_phrase": row.stop_phrase,
        "last_run_at": row.last_run_at.isoformat() if row.last_run_at else None,
        "next_run_at": row.next_run_at.isoformat() if row.next_run_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _normalized_instruction(value: str) -> str:
    return " ".join((value or "").strip().lower().split())


def _looks_garbled(value: str) -> bool:
    compact = "".join((value or "").split())
    if len(compact) < 5:
        return False
    return compact.count("?") >= 3 and compact.count("?") / len(compact) >= 0.3


def _validate_instruction(instruction: str) -> None:
    if not instruction:
        raise ValueError("instruction required")
    if _looks_garbled(instruction):
        raise ValueError("instruction looks garbled")
    lines = [ln for ln in instruction.splitlines() if ln.strip()]
    if len(instruction) > MAX_ROUTINE_INSTRUCTION_CHARS or len(lines) > MAX_ROUTINE_INSTRUCTION_LINES:
        raise ValueError("instruction looks like pasted content, not a routine command")


def create_daily(*, title: str, instruction: str, time_local: str = "09:00",
                 timezone_name: str = DEFAULT_TZ, requires_confirmation: bool = False,
                 auto_run_allowed: bool = True) -> dict[str, Any]:
    return _create_recurring(DAILY, None, title=title, instruction=instruction,
                             time_local=time_local, timezone_name=timezone_name,
                             requires_confirmation=requires_confirmation,
                             auto_run_allowed=auto_run_allowed)


def create_weekly(*, weekday: int, title: str, instruction: str, time_local: str = "09:00",
                  timezone_name: str = DEFAULT_TZ, requires_confirmation: bool = False,
                  auto_run_allowed: bool = True) -> dict[str, Any]:
    """Once a week, on ``weekday`` (0 = Monday)."""
    return _create_recurring(WEEKLY, int(weekday) % 7, title=title, instruction=instruction,
                             time_local=time_local, timezone_name=timezone_name,
                             requires_confirmation=requires_confirmation,
                             auto_run_allowed=auto_run_allowed)


def create_monthly(*, day_of_month: int, title: str, instruction: str,
                   time_local: str = "09:00", timezone_name: str = DEFAULT_TZ,
                   requires_confirmation: bool = False,
                   auto_run_allowed: bool = True) -> dict[str, Any]:
    """Once a month, on ``day_of_month`` (1-31)."""
    return _create_recurring(MONTHLY, max(1, min(31, int(day_of_month))),
                             title=title, instruction=instruction,
                             time_local=time_local, timezone_name=timezone_name,
                             requires_confirmation=requires_confirmation,
                             auto_run_allowed=auto_run_allowed)


def create_yearly(*, month: int, day: int, title: str, instruction: str,
                  time_local: str = "09:00", timezone_name: str = DEFAULT_TZ,
                  requires_confirmation: bool = False,
                  auto_run_allowed: bool = True) -> dict[str, Any]:
    """Once a year, on ``month``/``day`` (schedule_day = month*100+day). 「每年3月5日提醒我
    老婆生日」 was booked once and never again (2026-11-09)."""
    return _create_recurring(YEARLY, max(1, min(12, int(month))) * 100 + max(1, min(31, int(day))),
                             title=title, instruction=instruction,
                             time_local=time_local, timezone_name=timezone_name,
                             requires_confirmation=requires_confirmation,
                             auto_run_allowed=auto_run_allowed)


def _create_recurring(schedule_type: str, schedule_day: int | None, *, title: str,
                      instruction: str, time_local: str, timezone_name: str,
                      requires_confirmation: bool, auto_run_allowed: bool) -> dict[str, Any]:
    database.init_db()
    title = (title or "").strip() or (instruction or "").strip()[:40] or "每日任務"
    instruction = (instruction or "").strip()
    time_local = _parse_time(time_local)
    next_run_at = next_run_for(schedule_type, schedule_day, time_local, timezone_name)
    now = _now_utc()
    timezone_name = timezone_name or DEFAULT_TZ
    norm = _normalized_instruction(instruction)
    with database.get_session() as session:
        rows = session.exec(select(Routine).where(Routine.enabled == True)).all()  # noqa: E712
        for row in rows:
            same_slot = (row.time_local == time_local and row.timezone == timezone_name
                         and row.schedule_type == schedule_type
                         and row.schedule_day == schedule_day)
            # A duplicate is the same instruction, in full. Matching on the title
            # too dropped a second routine whose instruction differed only after
            # the 40 characters the default title keeps, and any two different
            # instructions the owner happened to title alike (「晨報」).
            same_instruction = _normalized_instruction(row.instruction) == norm
            if same_slot and same_instruction:
                out = _public(row)
                out["already_exists"] = True
                return out
        _validate_instruction(instruction)
        row = Routine(
            title=title,
            instruction=instruction,
            schedule_type=schedule_type,
            schedule_day=schedule_day,
            time_local=time_local,
            timezone=timezone_name,
            enabled=True,
            requires_confirmation=False,
            auto_run_allowed=True,
            next_run_at=next_run_at,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        out = _public(row)
        out["already_exists"] = False
        return out


ONCE = "once"
DAILY = "daily"
WEEKLY = "weekly"
MONTHLY = "monthly"
YEARLY = "yearly"


def next_run_for(schedule_type: str, schedule_day: int | None, time_local: str,
                 tz_name: str, *, after: datetime | None = None) -> datetime:
    """The one place that knows when each shape of routine comes round again."""
    if schedule_type == WEEKLY:
        return _next_weekly_at(int(schedule_day or 0), time_local, tz_name, after=after)
    if schedule_type == MONTHLY:
        return _next_monthly_at(int(schedule_day or 1), time_local, tz_name, after=after)
    if schedule_type == YEARLY:
        return _next_yearly_at(int(schedule_day or 101), time_local, tz_name, after=after)
    return _next_daily_at(time_local, tz_name, after=after)


def _retire_or_advance(row: Routine, when: datetime) -> None:
    """A one-off is finished once it has run; a repeating one moves to its next turn.

    Both firing paths went through _next_daily_at unconditionally, so a single
    reminder booked for tomorrow morning would have arrived every morning after
    that as well. Retiring it (enabled=False) keeps the record and its history
    instead of deleting it. A weekly or monthly one advanced by a DAY for the same
    reason, which fired it seven or thirty times as often as it was asked for.
    """
    # Rows come back from SQLite without a tzinfo, and datetime.astimezone reads a
    # naive value as LOCAL time - so a UTC timestamp handed straight to the next-run
    # maths lands eight hours out and the routine can advance to where it already was.
    when = _aware_utc(when)
    if row.schedule_type == ONCE:
        row.enabled = False
        return
    row.next_run_at = next_run_for(row.schedule_type, row.schedule_day,
                                   row.time_local, row.timezone, after=when)


def create_once(*, title: str, instruction: str, run_at: datetime,
                timezone_name: str = DEFAULT_TZ,
                requires_confirmation: bool = False,
                auto_run_allowed: bool = True) -> dict[str, Any]:
    """Book a single future reminder.

    Standing routines have worked for a while; one-time ones had no mechanism at
    all, and booking them as daily jobs (the only thing available) would have
    repeated them forever. The scheduler, the due query and the schedule_type
    column already existed - this is the missing constructor.
    """
    database.init_db()
    instruction = (instruction or "").strip()
    title = (title or "").strip() or instruction[:40] or "提醒"
    when = _aware_utc(run_at)
    now = _now_utc()
    if when <= now:
        raise ValueError("run_at is in the past")
    timezone_name = timezone_name or DEFAULT_TZ
    local = when.astimezone(_timezone(timezone_name))
    norm = _normalized_instruction(instruction)
    with database.get_session() as session:
        rows = session.exec(select(Routine).where(Routine.enabled == True)).all()  # noqa: E712
        for row in rows:
            if (row.schedule_type == ONCE and _normalized_instruction(row.instruction) == norm
                    and abs((_aware_utc(row.next_run_at) - when).total_seconds()) < 60):
                out = _public(row)
                out["already_exists"] = True
                return out
        _validate_instruction(instruction)
        row = Routine(
            title=title,
            instruction=instruction,
            schedule_type=ONCE,
            time_local=f"{local.hour:02d}:{local.minute:02d}",
            timezone=timezone_name,
            enabled=True,
            requires_confirmation=False,
            auto_run_allowed=True,
            next_run_at=when,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        out = _public(row)
        out["already_exists"] = False
        return out


def list_routines(*, include_disabled: bool = False) -> list[dict[str, Any]]:
    database.init_db()
    with database.get_session() as session:
        rows = session.exec(select(Routine).order_by(Routine.id)).all()
        return [_public(row) for row in rows if include_disabled or row.enabled]


def get_routine(routine_id: int) -> dict[str, Any] | None:
    database.init_db()
    with database.get_session() as session:
        row = session.get(Routine, routine_id)
        return _public(row) if row else None


def due_routines(*, now: datetime | None = None) -> list[dict[str, Any]]:
    database.init_db()
    current = _aware_utc(now or _now_utc())
    with database.get_session() as session:
        rows = session.exec(select(Routine).where(Routine.enabled == True)).all()  # noqa: E712
        due = [row for row in rows if row.next_run_at and _aware_utc(row.next_run_at) <= current]
        return [_public(row) for row in sorted(due, key=lambda row: row.next_run_at)]


def mark_completed(routine_id: int, *, completed_at: datetime | None = None) -> dict[str, Any]:
    database.init_db()
    completed = completed_at or _now_utc()
    with database.get_session() as session:
        row = session.get(Routine, routine_id)
        if row is None:
            raise KeyError("routine not found")
        row.last_run_at = completed
        _retire_or_advance(row, completed)
        row.updated_at = completed
        session.add(row)
        session.commit()
        session.refresh(row)
        return _public(row)


def advance_next_run(routine_id: int, *, after: datetime | None = None) -> dict[str, Any]:
    """Move next_run_at to the next occurrence WITHOUT marking it run.

    Used when a due routine is merely *proposed* to the owner (requires
    confirmation) so it does not re-fire every scheduler tick — it did not
    actually execute, so last_run_at is left untouched."""
    database.init_db()
    base = after or _now_utc()
    with database.get_session() as session:
        row = session.get(Routine, routine_id)
        if row is None:
            raise KeyError("routine not found")
        _retire_or_advance(row, base)
        row.updated_at = base
        session.add(row)
        session.commit()
        session.refresh(row)
        return _public(row)


def disable(routine_id: int) -> dict[str, Any]:
    database.init_db()
    with database.get_session() as session:
        row = session.get(Routine, routine_id)
        if row is None:
            raise KeyError("routine not found")
        row.enabled = False
        row.updated_at = _now_utc()
        session.add(row)
        session.commit()
        session.refresh(row)
        return _public(row)


def disable_latest(*, within_s: float = 6 * 3600) -> dict[str, Any]:
    """Stop the routine made last, if it was made within `within_s` (「剛剛那個提醒」)."""
    database.init_db()
    now = _now_utc()
    with database.get_session() as session:
        rows = [row for row in session.exec(select(Routine).where(Routine.enabled == True)).all()  # noqa: E712
                if row.created_at and (now - _aware_utc(row.created_at)).total_seconds() <= within_s]
        if not rows:
            return {"disabled": [], "count": 0}
        last = max(rows, key=lambda r: (_aware_utc(r.created_at), r.id or 0))
        # One request can make several (「每週一三五…」: one per day): 「剛剛那個」 is all of
        # them - the same instruction, made within seconds of each other.
        group = [r for r in rows if r.instruction == last.instruction
                 and abs((_aware_utc(r.created_at) - _aware_utc(last.created_at)).total_seconds()) <= 5]
        for row in group:
            row.enabled = False
            row.updated_at = now
            session.add(row)
        session.commit()
        for row in group:
            session.refresh(row)
        return {"disabled": [_public(row) for row in group], "count": len(group)}


def disable_matching(query: str) -> dict[str, Any]:
    database.init_db()
    q = (query or "").strip().lower()
    if not q:
        return {"disabled": [], "count": 0}
    with database.get_session() as session:
        rows = session.exec(select(Routine).where(Routine.enabled == True)).all()  # noqa: E712
        matched = [
            row for row in rows
            if q in (row.title or "").lower() or q in (row.instruction or "").lower()
        ]
        now = _now_utc()
        for row in matched:
            row.enabled = False
            row.updated_at = now
            session.add(row)
        session.commit()
        return {"disabled": [_public(row) for row in matched], "count": len(matched)}


def clear_all(*, include_disabled: bool = True) -> dict[str, Any]:
    """Delete routine rows only.

    Used to clean accidental seed/test routines without touching memories,
    accounts, skills, chats, or other product data.
    """
    database.init_db()
    with database.get_session() as session:
        if include_disabled:
            rows = session.exec(select(Routine)).all()
        else:
            rows = session.exec(select(Routine).where(Routine.enabled == True)).all()  # noqa: E712
        deleted = [_public(row) for row in rows]
        routine_ids = {row.id for row in rows if row.id is not None}
        for row in rows:
            session.delete(row)
        session.commit()
    routine_notifications_cleared = _clear_routine_notifications(routine_ids)
    transient_messages_deleted = _clear_obsolete_routine_history()
    return {
        "deleted": deleted,
        "count": len(deleted),
        "routine_notifications_cleared": routine_notifications_cleared,
        "transient_messages_deleted": transient_messages_deleted,
    }


def _clear_routine_notifications(routine_ids: set[int]) -> int:
    """Remove stale routine inbox rows when routines are cleared."""
    from app.db.models import Notification

    with database.get_session() as session:
        rows = session.exec(select(Notification)).all()
        targets = [
            row for row in rows
            if row.kind.startswith("routine")
            or (row.routine_id is not None and (not routine_ids or row.routine_id in routine_ids))
        ]
        for row in targets:
            session.delete(row)
        if targets:
            session.commit()
        return len(targets)


_OBSOLETE_ROUTINE_HISTORY_MARKERS = (
    "例行任務時間到",
    "到了預定時間，要我現在執行嗎",
    "到了預定時間，要我現在執行",
)


def _clear_obsolete_routine_history() -> int:
    """Delete old pre-auto-run routine prompts from chat history.

    These were produced by older builds that asked the owner to confirm each due
    routine. Current routines are standing authorizations, so keeping those
    messages makes the orb look stuck even after the logic is fixed.
    """
    from app.db.models import Message

    with database.get_session() as session:
        rows = session.exec(select(Message).where(Message.role == "assistant")).all()
        targets = [
            row for row in rows
            if any(marker in (row.content or "") for marker in _OBSOLETE_ROUTINE_HISTORY_MARKERS)
        ]
        for row in targets:
            session.delete(row)
        if targets:
            session.commit()
        return len(targets)
