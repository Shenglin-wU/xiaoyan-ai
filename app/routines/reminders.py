"""Book a reminder from a task and a time said the way people say it.

The routine skill books reminders straight from a sentence. What it cannot do is
decide first: 「查一下明天會不會下雨，如果會就提醒我七點帶傘」 has to look at the
forecast and THEN book, and the agent loop had no way to book anything at all.
This is that way, sharing the routine intent parser for the time and the same
stored shape as every other reminder (「提醒我：帶傘」), so it fires the same way.
"""

from __future__ import annotations

from typing import Any

from app.routines import store


def store_repeating(intent: dict[str, Any], common: dict[str, Any]) -> list[dict[str, Any]]:
    """The routines a classified repeating request makes: one per day and per time
    (「每週一三五早上八點」 → three, 「每天早上八點和晚上八點」 → two, 「每年3月5日」 → one yearly).
    The ONE place both the fixed route and reminder_create store them; [] for other kinds."""
    kind = intent.get("kind")
    made: list[dict[str, Any]] = []
    for clock in intent.get("times_local") or [intent.get("time_local", "09:00")]:
        if kind == "create_daily":
            made.append(store.create_daily(time_local=clock, **common))
        elif kind == "create_weekly":
            for weekday in intent.get("weekdays") or [int(intent.get("weekday", 0))]:
                made.append(store.create_weekly(weekday=int(weekday), time_local=clock, **common))
        elif kind == "create_monthly":
            made.append(store.create_monthly(day_of_month=int(intent.get("day_of_month", 1)),
                                             time_local=clock, **common))
        elif kind == "create_yearly":
            made.append(store.create_yearly(month=int(intent.get("month", 1)), day=int(intent.get("day", 1)),
                                            time_local=clock, **common))
    return made


def book(task: str, when: str) -> dict[str, Any]:
    """{ok, kind, routine} or {ok: False, reason}."""
    from app.agent import routine_intent

    task = (task or "").strip(" 。.!！")
    when = (when or "").strip()
    if not task or not when:
        return {"ok": False, "reason": "missing_task_or_time"}
    # The sentence parser books 「提醒我帶傘」 with no time as DAILY 09:00. Fine for a
    # person who said 每天; not for a tool handed 「某個時候」 - that is no time at all.
    if not (routine_intent.names_a_clock_time(when) or routine_intent.names_a_one_off_time(when)
            or routine_intent.names_a_relative_time(when) or routine_intent._names_recurrence(when)):
        return {"ok": False, "reason": "time_not_understood"}
    intent = routine_intent.classify(f"{when}提醒我{task}")
    kind = intent.get("kind")
    common = {"title": task[:40], "instruction": f"提醒我：{task}",
              "requires_confirmation": False, "auto_run_allowed": True}
    try:
        if kind == "create_once":
            made = [store.create_once(run_at=intent["run_at"], **common)]
        else:
            made = store_repeating(intent, common)
        if not made:
            return {"ok": False, "reason": intent.get("reason") or "time_not_understood"}
    except ValueError:
        return {"ok": False, "reason": "time_in_the_past"}
    return {"ok": True, "kind": kind, "routine": made[0], "routines": made}


def _local(at_utc_naive: str):
    """A stored next_run_at (UTC, no zone) as the owner's local time."""
    from datetime import datetime, timezone

    from app.agent import one_off_time

    when = datetime.fromisoformat(str(at_utc_naive))
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(one_off_time._tz(one_off_time.DEFAULT_TZ))


def find_one_off(task: str = "") -> dict[str, Any] | None:
    """The waiting one-off reminder meant: the newest whose title holds the words, or the
    newest of all when no words are given."""
    rows = [r for r in store.list_routines() if r.get("enabled", True) and r.get("schedule_type") == "once"]
    words = (task or "").strip(" 。.!！「」")
    if words:
        rows = [r for r in rows if words in str(r.get("title") or "") or str(r.get("title") or "") in words]
    rows.sort(key=lambda r: str(r.get("created_at") or ""))
    return rows[-1] if rows else None


def move(task: str, when: str) -> dict[str, Any]:
    """Move a waiting one-off reminder to another time - never a second reminder beside
    it (「明天下午三點提醒我交報告」 then 「改成四點」 left one at three AND one at four, and
    the reply said it was moved; accuracy benchmark, 2026-11-07). A clock alone keeps the
    reminder's day, as the calendar does. {ok, before, routine} or {ok: False, reason}."""
    from datetime import datetime

    from app.agent import one_off_time, routine_intent

    old = find_one_off(task)
    if old is None:
        return {"ok": False, "reason": "no_reminder"}
    when = (when or "").strip()
    before = _local(old["next_run_at"])
    now = datetime.now(before.tzinfo)
    names_day = routine_intent.names_a_one_off_time(when) or routine_intent.names_a_relative_time(when)
    if routine_intent.names_a_clock_time(when) and not names_day:
        hh, mm = routine_intent.extract_time(f"{when}提醒我").split(":")
        hour = int(hh)
        # 「改成四點」 next to an afternoon reminder means 16:00, not 04:00.
        if hour < 12 and before.hour >= 12 and not any(w in when for w in ("早上", "上午", "凌晨", "清晨")):
            hour += 12
        at = before.replace(hour=hour, minute=int(mm), second=0, microsecond=0)
    else:
        got = one_off_time.resolve(when, now=now)
        at = got.get("at")
        if at is None:
            return {"ok": False, "reason": got.get("reason") or "time_not_understood"}
    if at <= now:
        return {"ok": False, "reason": "time_in_the_past"}
    try:
        new = store.create_once(title=old["title"], instruction=old["instruction"], run_at=at,
                                requires_confirmation=bool(old.get("requires_confirmation")),
                                auto_run_allowed=bool(old.get("auto_run_allowed", True)))
    except ValueError:
        return {"ok": False, "reason": "time_in_the_past"}
    if new.get("id") != old.get("id"):
        store.disable(int(old["id"]))
    still = store.get_routine(int(old["id"])) or {}
    moved = store.get_routine(int(new["id"])) or {}
    if still.get("enabled") and new.get("id") != old.get("id"):
        return {"ok": False, "reason": "old_not_removed"}
    return {"ok": bool(moved.get("enabled")), "before": before, "after": at, "routine": moved,
            "reason": "" if moved.get("enabled") else "not_stored"}
