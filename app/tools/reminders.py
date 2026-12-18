"""reminder_create: let the agent book a reminder once it has decided one is needed."""

from __future__ import annotations

from app.routines import reminders
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_REASONS = {
    "missing_task_or_time": "要提醒什麼、什麼時候提醒？",
    "time_in_the_past": "那個時間已經過了，我沒有排。",
    "time_not_understood": "我看不懂這個時間，換個說法（例如「明天早上七點」「每天 08:00」）。",
}


# What the time parser calls a time that has already gone by. It was not in _REASONS,
# so 「今天早上八點」 said at ten was answered 「我看不懂這個時間」 - the time was
# understood perfectly; it had passed.
_PAST_REASONS = ("time_in_the_past", "in_the_past")
_VAGUE_REASONS = {"vague_time": "要多久之後提醒？跟我說個時間，例如「十分鐘後」「明天早上七點」。"}


def _available() -> bool:
    return True


def _next_occurrence(when: str) -> str:
    """「明天早上八點」 - the next time the named clock comes round - or "" when the words
    name no clock (a past DATE alone has no obvious next occurrence)."""
    from datetime import datetime, timedelta

    from app.agent import one_off_time, routine_intent

    if not routine_intent.names_a_clock_time(when):
        return ""
    try:
        hh, mm = routine_intent.extract_time(when).split(":")
        now = datetime.now(one_off_time._tz(one_off_time.DEFAULT_TZ))
        at = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
        while at <= now:
            at += timedelta(days=1)
        return one_off_time.describe(at, now=now)
    except Exception:  # noqa: BLE001 - an offer is a courtesy, never a failure
        return ""


def _past_message(when: str) -> str:
    offer = _next_occurrence(when)
    if offer:
        return f"「{when}」已經過了，我沒有排。要改成{offer}嗎？"
    return f"「{when}」已經過了，我沒有排。跟我說一個還沒到的時間就行。"


# 「明天晚上七點提醒我」 with nothing after it was booked as 「提醒事項」 while the reply
# asked what to remind of; the answer then booked a second one at the same time
# (owner's log, 2026-11-05). A placeholder is not a task: ask first, book once.
_PLACEHOLDER_TASKS = {"", "提醒", "提醒我", "提醒事項", "事項", "事情", "一件事", "某事", "某件事",
                      "待辦", "待辦事項", "要做的事", "任務", "行程", "那件事", "這件事", "通知"}


def _create(payload: dict) -> ToolResult:
    task = str(payload.get("task") or "").strip(" 　「」『』\"'，,。.！!？?")
    if task in _PLACEHOLDER_TASKS:
        return results.fail("missing_task", "要提醒你做什麼？說一下就幫你排（時間我記著了）。",
                            data={"when": str(payload.get("when") or "")})
    r = reminders.book(payload.get("task", ""), payload.get("when", ""))
    if not r.get("ok"):
        reason = r.get("reason", "time_not_understood")
        if reason in _PAST_REASONS:
            return results.fail("time_in_the_past", _past_message(str(payload.get("when") or "")))
        if reason in _VAGUE_REASONS:
            return results.fail(reason, _VAGUE_REASONS[reason])
        return results.fail(reason, _REASONS.get(reason, _REASONS["time_not_understood"]))
    routine = r["routine"]
    made = r.get("routines") or [routine]
    exists = all(m.get("already_exists") for m in made)
    summary = (f"這個提醒已經排過了：「{routine.get('title')}」。" if exists
               else f"已排好提醒：{payload.get('when')}「{routine.get('title')}」"
                    + (f"（共 {len(made)} 個時段）" if len(made) > 1 else "") + "。")
    return results.ok(summary, {"routine_id": routine.get("id"), "kind": r["kind"],
                                "next_run_at": str(routine.get("next_run_at") or ""),
                                "already_exists": exists},
                      executed=True, verified=bool(routine.get("id")),
                      verification_evidence=["routine_stored"])


def _map(args: dict) -> dict:
    return {"task": str(args.get("task") or ""), "when": str(args.get("when") or "")}


register(ToolSpec(
    name="reminder_create", capability_category="system",
    description="幫使用者排一個提醒，時間到了會通知並唸出來；用在帶傘、吃藥、繳費這類小事。"
                "要去哪裡、見誰、開會、看房、拜訪客戶這種行程用 calendar_add_event（它也能提醒）。"
                "還不知道要提醒什麼就先問，不要用「提醒事項」之類代替。when 用自然的說法，例如「明天早上七點」"
                "「每天 08:00」「每週一早上九點」「三十分鐘後」。常用在先查過資料、判斷需要之後才提醒，"
                "例如查了天氣發現會下雨才提醒帶傘；不需要提醒時就不要排。",
    parameters_schema={"type": "object", "required": ["task", "when"], "properties": {
        "task": {"type": "string", "description": "要提醒的事，例如「帶傘」"},
        "when": {"type": "string", "description": "什麼時候，例如「明天早上七點」"}}},
    handler=_create, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))


def _move(payload: dict) -> ToolResult:
    from app.agent import one_off_time

    r = reminders.move(payload.get("task", ""), payload.get("when", ""))
    if not r.get("ok"):
        reason = r.get("reason", "time_not_understood")
        said = {"no_reminder": "沒有找到還在等的那個提醒；要我新排一個嗎？",
                "time_in_the_past": "那個時間已經過了，我沒有改。",
                "old_not_removed": "新的時間排好了，但舊的提醒沒能拿掉，我先停下來，請看一下提醒清單。"}.get(
            reason, _REASONS["time_not_understood"])
        return results.fail(reason, said)
    title = r["routine"].get("title")
    summary = (f"已把「{title}」的提醒從{one_off_time.describe(r['before'])}改到"
               f"{one_off_time.describe(r['after'])}，原本那個時間的提醒拿掉了。")
    return results.ok(summary, {"routine_id": r["routine"].get("id"), "answer_ready": True,
                                "answer_text": summary},
                      executed=True, verified=True, verification_evidence=["old_disabled", "new_stored"])


register(ToolSpec(
    name="reminder_move", capability_category="system",
    description=("把已經排好、還沒響的提醒改到別的時間（「改成四點」「延到明天」「提早半小時」這類）。"
                 "改時間一定用這個，不要再用 reminder_create 新排一個——那會變成兩個提醒。"
                 "task 是那個提醒的事（可空白＝剛剛排的那個）；when 是新的時間，只說幾點就沿用原本那天。"
                 "行事曆裡的行程改時間用 calendar_update_event。"),
    parameters_schema={"type": "object", "required": ["when"], "properties": {
        "task": {"type": "string", "description": "要改的提醒的事，例如「交報告」（空白＝最近排的）"},
        "when": {"type": "string", "description": "新的時間，例如「四點」「明天早上九點」"}}},
    handler=_move, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))
