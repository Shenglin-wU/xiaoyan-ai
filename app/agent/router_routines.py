"""Router feature module: standing orders, one-off reminders, and the reminder list.

Extracted from `router.py` (god-file split, behavior-preserving; the code below was
moved byte for byte). `router.py` re-exports every name here, so existing callers and
tests using `router._resolve_routine_command` etc. keep working. Like router_news, this
module never imports `router.py` at import time: the two router services it needs,
`_save_message` and `_with_conv`, are late-bound shims below, which also keeps any
test that monkeypatches `router._save_message` in force.
"""

from __future__ import annotations

from app.agent import progress, routine_intent
from app.logging_setup import get_logger

logger = get_logger("app.agent.router")


def _save_message(conversation_id: str, role: str, content: str) -> None:
    from app.agent import router

    router._save_message(conversation_id, role, content)


def _with_conv(envelope: dict, conversation_id: str, understanding: dict | None = None) -> dict:
    from app.agent import router

    return router._with_conv(envelope, conversation_id, understanding)


_WEEKDAY_ZH = ("一", "二", "三", "四", "五", "六", "日")


def _routine_when(routine: dict) -> str:
    """How a routine's schedule is said out loud. One wording, used everywhere.

    A weekly job shown as 「每天 09:00」 reads as a standing order the owner never
    made - the same confusion the one-off listing was fixed for.
    """
    kind = routine.get("schedule_type") or "daily"
    at = routine.get("time_local", "")
    day = routine.get("schedule_day")
    if kind == "weekly" and day is not None:
        return f"每週{_WEEKDAY_ZH[int(day) % 7]} {at}"
    if kind == "monthly" and day is not None:
        # The 31st fires on each month's last day (store._next_monthly_at): said so.
        return f"每月最後一天 {at}" if int(day) == 31 else f"每月 {int(day)} 號 {at}"
    if kind == "yearly" and day is not None:
        return f"每年 {int(day) // 100} 月 {int(day) % 100} 日 {at}"
    return f"每天 {at}"


def _routines_when(made: list[dict]) -> str:
    """「每週一、三、五 08:00」 for the routines one request made."""
    first = made[0]
    clocks = []
    for m in made:
        if m.get("time_local") not in clocks:
            clocks.append(m.get("time_local"))
    if first.get("schedule_type") == "weekly":
        days = []
        for m in made:
            d = int(m.get("schedule_day") or 0) % 7
            if d not in days:
                days.append(d)
        named = "、".join(_WEEKDAY_ZH[d] for d in sorted(days))
        if sorted(days) == [0, 1, 2, 3, 4]:
            named = "一到五"
        return f"每週{named} {'、'.join(clocks)}"
    return _routine_when(first).rsplit(" ", 1)[0] + " " + "、".join(clocks)


def _is_reminder(message: str) -> bool:
    from app.agent import routine_intent

    return bool(routine_intent.reminder_task(message))


def _routine_instruction(intent: dict, message: str) -> str:
    """What the scheduler hands the agent when the routine fires.

    A reminder stores 「提醒我：吃藥」, the same shape one-off reminders already use,
    so at eight the agent reminds rather than being told to 「吃藥」 itself.
    """
    from app.agent import routine_intent

    task = routine_intent.reminder_task(message)
    if task:
        return f"提醒我：{intent.get('title') or task}"
    return intent.get("instruction", message)


_ASKED_DAYS = (("大後天", 3), ("後天", 2), ("明天", 1), ("今天", 0))


def _asked_day(message: str):
    """(date, label) for the day a question names - 今天 / 明天 / 後天 - else None."""
    from datetime import date, timedelta

    text = message or ""
    for word, offset in _ASKED_DAYS:
        if word in text:
            return date.today() + timedelta(days=offset), word
    # 「我下週一有什麼行程」 named a day the list above does not hold, and every task
    # on record was listed instead. Any day phrase the calendar module resolves counts.
    import re as _re

    from app.agent import calendar_facts

    m = _re.search(r"((?:下下|下|這|本|上)?(?:個)?(?:週|周|星期|禮拜)[一二三四五六日天]"
                   r"|\d{1,2}\s*[/月]\s*\d{1,2}\s*[日號]?|下個月\s*\d{1,2}\s*[號日])", text)
    if m:
        day = calendar_facts.resolve(m.group(1))
        if day is not None:
            return day, m.group(1)
    return None


# 「行程」 / 「日曆」 may mean the owner's Google Calendar, which 小言 cannot read; the
# list says so and offers to open that day there (browser_open_prefilled), so 「好」
# next turn has something to agree to.
def _calendar_offer(message: str, day=None) -> str:
    import re as _re

    if not _re.search(r"行程|行事曆|日曆|schedule", message or "", _re.I):
        return ""
    when = f"{day:%m/%d}" if day is not None else "那天"
    return (f"\n\n你 Google 日曆上的行程我這邊看不到內容；要的話我幫你在瀏覽器打開 {when} 的日曆。")


def _falls_on(task: dict, day) -> bool:
    """Does an enabled task fire on this local date? Daily ones fire every day; the
    rest are judged by their next run, stored in UTC."""
    from datetime import datetime, timezone

    if task.get("enabled") is False:
        return False
    if task.get("schedule_type") == "daily":
        return True
    raw = str(task.get("next_run_at") or "")
    if not raw:
        return False
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone().date() == day


def _said_lately(conversation_id: str, message: str) -> list[str]:
    """The owner's own words of the last few minutes in this conversation, newest first,
    without the sentence being handled now."""
    from app.agent import addressed
    from app.db import database
    from app.routines import posting

    try:
        rows = list(database.recent_messages(conversation_id, limit=10, include_time=True) or [])
    except Exception:  # noqa: BLE001 - no history is no context
        return []
    said = [str(r.get("content") or "") for r in reversed(rows)
            if r.get("role") == "user"
            and addressed._age_s(str(r.get("created_at") or "")) <= posting.SAID_LATELY_S]
    if said and said[0].strip() == (message or "").strip():
        said = said[1:]
    return said


def _instruction_for(intent: dict, message: str, post: dict) -> str:
    text = _routine_instruction(intent, message)
    if post.get("posts"):
        from app.routines import posting

        return posting.instruction_for(text, post["platform"], bool(post.get("from_context")))
    return text


def _note_booked(conversation_id: str, message: str, made: list[dict], post: dict, when: str) -> None:
    from app.routines import posting

    ids = [int(m["id"]) for m in made if m.get("id") is not None and not m.get("already_exists")]
    posting.note_booked(conversation_id, message, ids, post, when)


def _about_a_booked_post(conversation_id: str, message: str) -> dict | None:
    """The platform we asked for, or 「不用確認，直接發」 said of the routine just booked."""
    from app.routines import posting

    whole = posting.where_answer(conversation_id, message)
    if whole:
        _save_message(conversation_id, "user", message)
        return _resolve_routine_command(conversation_id, whole, _already_saved=True)
    line = posting.no_need_to_ask(conversation_id, message)
    if not line:
        return None
    _save_message(conversation_id, "user", message)
    _save_message(conversation_id, "assistant", line)
    return _with_conv({"status": progress.DONE, "friendly_message": line,
                       "steps": [], "confirmation": None, "context_update": {},
                       "meta": {"reason": "routine_posts_without_asking"}}, conversation_id)


def _resolve_routine_command(conversation_id: str, message: str, *,
                             _already_saved: bool = False) -> dict | None:
    """Create/disable standing orders from natural language.

    This is intentionally narrow: it only stores or disables routines. A due
    routine later runs through the same /api/chat agent path and safety gates.

    Paste-priority (a pasted-posts style-learning request is never a routine) now
    lives in the skill PRECONDITION (`routine_reminder._eligible`), so this executor
    only runs for messages the precondition already accepted — no in-executor guard,
    and no dependency on `_split_pasted_posts`' paragraph count (which a single-block
    paste defeats). See docs/skill_architecture_plan.md (coupling diagnosis).
    """
    # A fired reminder runs its own instruction back through this same path. When that
    # instruction still reads like a scheduling request, it books ANOTHER one - and a
    # one-off is not deduplicated once retired, so 「兩分鐘後提醒我喝水」 multiplied into
    # eight rows on a live machine, each firing and breeding the next. The scheduler is
    # executing a standing order here, never receiving a new one.
    from app.runtime import proactive

    if proactive.executing_routine():
        return None
    intent = routine_intent.classify(message)
    kind = intent.get("kind")
    if intent.get("reason") == "standing_assignment_not_a_routine":
        # Reached here with a sentence that hands a social account over (the platform the
        # owner just named was joined onto the booking sentence): the assignment engine's.
        from app.agent import assignment_route
        from app.assignments import intent as _assignment_intent

        return assignment_route.hand_over(conversation_id, message, _assignment_intent.platform_of(message),
                                          save_user=not _already_saved)
    if not kind:
        # 「待會提醒我倒垃圾」 names no amount and no clock, so nothing can be booked -
        # and falling through let the model answer 「沒問題，待會提醒你倒垃圾」 with no
        # reminder behind it. A promise nothing keeps is the failure this project
        # exists to avoid; ask the one question instead.
        if intent.get("reason") == "vague_time":
            _save_message(conversation_id, "user", message)
            task = routine_intent._title_from_text(message) or "這件事"
            msg = (f"大概多久之後？跟我說個時間或幾分鐘後（例如「半小時後」、「三點」），"
                   f"我就把「{task}」排進去。現在還沒排。")
            _remember_pending_reminder(conversation_id, task, message, question=msg)
            _save_message(conversation_id, "assistant", msg)
            return _with_conv({"status": progress.DONE, "friendly_message": msg,
                               "steps": [], "confirmation": None, "context_update": {},
                               "meta": {"reason": "one_off_time_unclear"}},
                              conversation_id)
        answered = _complete_pending_reminder(conversation_id, message)
        if answered is not None:
            return answered
        return _about_a_booked_post(conversation_id, message)
    from app.routines import store as routine_store

    if not _already_saved:
        _save_message(conversation_id, "user", message)
    post = {"posts": False, "platform": "", "from_context": False}
    if kind in ("create_daily", "create_weekly", "create_monthly", "create_yearly") \
            and not _is_reminder(message):
        from app.routines import posting

        post = posting.target(message, _said_lately(conversation_id, message))
        if post["posts"] and not post["platform"]:
            # A post with nowhere to go is not booked: at its time it could only ask,
            # and nobody is there to answer.
            msg = posting.ask_where(conversation_id, message)
            _save_message(conversation_id, "assistant", msg)
            return _with_conv({"status": progress.DONE, "friendly_message": msg,
                               "steps": [], "confirmation": None, "context_update": {},
                               "meta": {"reason": "routine_post_needs_platform"}},
                              conversation_id)
        if post["posts"] and post["platform"]:
            # A repeating job that posts to a social platform is a standing assignment: the
            # assignment engine keeps its account, its authorisation, its record of what went
            # out. No routine is booked beside it (Phase 3, 2026-12-09).
            from app.agent import assignment_route

            handed = assignment_route.hand_over(conversation_id, message, post["platform"])
            if handed is not None:
                return handed
        for routine_id in posting.half_sentence_ids(conversation_id, message):
            try:
                routine_store.disable(routine_id)
            except Exception:  # noqa: BLE001 - one already gone is gone
                logger.debug("could not take back the half sentence's routine", exc_info=True)
    if kind == "create_once":
        # A single future reminder. The scheduler retires it after it fires, so it
        # never becomes the standing order the user did not ask for.
        when = intent["run_at"]
        try:
            # Store the task, not the sentence that scheduled it: when this fires, the
            # agent is asked to remind about 喝水, not to re-read 「兩分鐘後提醒我喝水」.
            task = intent.get("title", "") or intent.get("instruction", message)
            r = routine_store.create_once(
                title=intent.get("title", ""),
                instruction=f"提醒我：{task}",
                run_at=when,
                requires_confirmation=bool(intent.get("requires_confirmation", False)),
                auto_run_allowed=bool(intent.get("auto_run_allowed", True)),
            )
        except ValueError:
            msg = ("那個時間已經過了，我沒排。跟我說一個還沒到的時間，或者要不要改成明天同一個時間？")
            _save_message(conversation_id, "assistant", msg)
            return _with_conv({"status": progress.DONE, "friendly_message": msg,
                               "steps": [], "confirmation": None, "context_update": {},
                               "meta": {"reason": "one_off_in_the_past"}},
                              conversation_id)
        from app.agent import one_off_time

        stamp = one_off_time.describe(when)
        if r.get("already_exists"):
            msg = f"這個提醒已經排了：{stamp}「{r['title']}」。"
        else:
            msg = (f"好，{stamp}我會提醒你：{r['title']}。這是一次性的，這一次之後就結束，"
                   f"不會每天這個時間再響。不想要了就說「{r['title']}不用做」。")
        _save_message(conversation_id, "assistant", msg)
        return _with_conv({"status": progress.DONE, "friendly_message": msg,
                           "steps": [], "confirmation": None, "context_update": {},
                           "meta": {"reason": "one_off_exists" if r.get("already_exists")
                                    else "one_off_created", "routine": r}},
                          conversation_id)
    if kind in ("create_weekly", "create_monthly", "create_yearly"):
        # Once a week and once a month used to fall into the daily branch, so a
        # 「每週一」 request fired every day. They keep their own period now. Several days
        # or times are one routine each: 「每週一三五早上八點」 was booked for Mondays only
        # (2026-11-09).
        common = dict(title=intent.get("title", ""), instruction=_instruction_for(intent, message, post),
                      requires_confirmation=bool(intent.get("requires_confirmation", False)),
                      auto_run_allowed=bool(intent.get("auto_run_allowed", True)))
        from app.routines import reminders as _reminders

        made = _reminders.store_repeating(intent, common)
        r = made[0]
        when = _routines_when(made)
        _note_booked(conversation_id, message, made, post, when)
        if all(m.get("already_exists") for m in made):
            msg = f"這個例行任務已經存在：{when}「{r['title']}」。"
        elif post["posts"]:
            from app.routines import posting

            msg = posting.booked_line(when, post["platform"], r["title"],
                                      "不是每天，只有" + when.rsplit(" ", 1)[0] + "。")
        else:
            verb = "我會提醒你" if _is_reminder(message) else "我會直接執行"
            not_daily = "不是每天，只有" + when.rsplit(" ", 1)[0] + "。"
            msg = (f"記住了。{when}{verb}：{r['title']}。{not_daily}"
                   f"要停用時說「{r['title']} 不用做」就行。")
        _save_message(conversation_id, "assistant", msg)
        return _with_conv({"status": progress.DONE, "friendly_message": msg,
                           "steps": [], "confirmation": None, "context_update": {},
                           "meta": {"reason": "routine_exists" if all(m.get("already_exists") for m in made)
                                    else "routine_created", "routine": r, "routines": made}},
                          conversation_id)
    if kind == "create_daily":
        # 「每天早上八點和晚上八點提醒我吃藥」: a routine per time (it was 08:00 only).
        from app.routines import reminders as _reminders

        made = _reminders.store_repeating(intent, dict(
            title=intent.get("title", ""), instruction=_instruction_for(intent, message, post),
            requires_confirmation=bool(intent.get("requires_confirmation", False)),
            auto_run_allowed=bool(intent.get("auto_run_allowed", True))))
        _note_booked(conversation_id, message, made, post,
                     "每天 " + "、".join(m["time_local"] for m in made))
        r = dict(made[0])
        if len(made) > 1:
            r["time_local"] = "、".join(m["time_local"] for m in made)
            r["already_exists"] = all(m.get("already_exists") for m in made)
        if r.get("already_exists"):
            msg = (f"這個例行任務已經存在：每天 {r['time_local']}「{r['title']}」。\n\n"
                   + (f"到點後我會提醒你；要停用時說「{r['title']} 不用做」就行。" if _is_reminder(message)
                      else f"到點後我會直接執行，不會再二次確認；要停用時說「{r['title']} 不用做」就行。"))
        elif _is_reminder(message):
            msg = (f"好，每天 {r['time_local']} 我會提醒你：{r['title']}。"
                   f"要停用時說「{r['title']} 不用做」就行。")
        elif post["posts"]:
            from app.routines import posting

            msg = posting.booked_line(f"每天 {r['time_local']}", post["platform"], r["title"])
        else:
            msg = (f"記住了。每天 {r['time_local']} 我會直接執行：{r['title']}。\n\n"
                   "不會再二次確認；如果任務內真的涉及發布、刪除、付款等高風險動作，安全層仍會在真正執行前停下來。"
                   f" 要停用時說「{r['title']} 不用做」就行。")
        _save_message(conversation_id, "assistant", msg)
        return _with_conv({"status": progress.DONE, "friendly_message": msg,
                           "steps": [], "confirmation": None, "context_update": {},
                           "meta": {"reason": "routine_exists" if r.get("already_exists") else "routine_created",
                                    "routine": r}},
                          conversation_id)
    if kind == "list":
        tasks = routine_store.list_routines()
        asked = _asked_day(message)
        if asked is not None:
            # 「明天有什麼提醒嗎？」 was answered with every task on record, dated
            # January to March. The question named a day; answer for that day.
            day, label = asked
            todays = [t for t in tasks if _falls_on(t, day)]
            if not todays:
                msg = f"{label}沒有排任何提醒。"
            else:
                lines = [f"・{_one_off_when(t) if t.get('schedule_type') == 'once' else _routine_when(t)}："
                         f"{t.get('title') or t.get('instruction', '')}" for t in todays]
                msg = f"{label}的提醒：\n" + "\n".join(lines)
            msg += _calendar_offer(message, day)
            _save_message(conversation_id, "assistant", msg)
            return _with_conv({"status": progress.DONE, "friendly_message": msg,
                               "steps": [], "confirmation": None, "context_update": {},
                               "meta": {"reason": "routine_listed_for_day", "count": len(todays)}},
                              conversation_id)
        if not tasks:
            msg = "目前沒有例行任務。想要的話可以說「每天早上8點跟我說天氣」來建立。"
            msg += _calendar_offer(message)
        else:
            # A one-off listed as 「每天」 would read as a standing order the user never
            # made - the same confusion the create path was fixed for.
            lines = []
            for t in tasks:
                once = t.get("schedule_type") == "once"
                when = _one_off_when(t) if once else _routine_when(t)
                lines.append(f"・{when}：{t.get('title') or t.get('instruction', '')}")
            # A one-off reminder is not a 「例行任務」 that 小言 「執行」 - the list read as
            # if 小言 would go and hold the meeting (2026-10-25).
            msg = ("目前排好的提醒和任務：\n" + "\n".join(lines)
                   + "\n\n時間到了我會提醒你，要我做的事就直接去做，不會再問一次。"
                   + "要取消哪個就說「某某不用做」。")
        _save_message(conversation_id, "assistant", msg)
        return _with_conv({"status": progress.DONE, "friendly_message": msg,
                           "steps": [], "confirmation": None, "context_update": {},
                           "meta": {"reason": "routine_listed", "count": len(tasks)}},
                          conversation_id)
    if kind == "disable":
        res = (routine_store.disable_latest() if intent.get("latest")
               else routine_store.disable_matching(intent.get("query", "")))
        if res["count"] == 1:
            one = res["disabled"][0]
            when = (_one_off_when(one) if one.get("schedule_type") == "once" else _routine_when(one))
            msg = f"取消了「{one.get('title') or one.get('instruction', '')}」（{when}），不會再提醒。"
        elif intent.get("latest"):
            msg = "最近沒有新設的提醒，所以沒有取消任何一個。說「我有哪些提醒」可以看全部。"
        elif res["count"]:
            names = "、".join(r["title"] for r in res["disabled"][:3])
            msg = f"停用了：{names}。這幾件例行任務不會再排進待辦。"
        else:
            msg = "我沒有找到符合的例行任務；它沒有被改動。"
        _save_message(conversation_id, "assistant", msg)
        return _with_conv({"status": progress.DONE, "friendly_message": msg,
                           "steps": [], "confirmation": None, "context_update": {},
                           "meta": {"reason": "routine_disabled", **res}},
                          conversation_id)
    return None


_PENDING_REMINDER_KEY = "pending_reminder"
# 「大概多久之後？」 is answered in the next turn or not at all. It never lapsed: after
# an unrelated turn, 「晚上九點」 booked a reminder the user had stopped thinking about.
PENDING_REMINDER_TTL_S = 10 * 60


def _remember_pending_reminder(conversation_id: str, task: str, original: str, *,
                               question: str = "") -> None:
    """Hold the task while asking which time it should happen at."""
    import time

    from app.db import database

    try:
        state = database.get_task_state(conversation_id) or {}
        state[_PENDING_REMINDER_KEY] = {"task": task, "original": original,
                                        "asked_at": time.time(), "question": question}
        database.save_task_state(conversation_id, state)
    except Exception:  # noqa: BLE001 - remembering is a convenience, never a turn breaker
        logger.debug("could not remember the pending reminder", exc_info=True)


def _complete_pending_reminder(conversation_id: str, message: str) -> dict | None:
    """「半小時後」 after 小言 asked which time is an answer, not a new request.

    Without this the follow-up carried no create cue, fell through to the model, and
    was answered 「我已經記下來了…我會準時提醒你」 with nothing booked - the same empty
    promise that made the question necessary in the first place.
    """
    from app.agent import one_off_time
    from app.db import database
    from app.routines import store as routine_store

    try:
        state = database.get_task_state(conversation_id) or {}
    except Exception:  # noqa: BLE001
        return None
    pending = state.get(_PENDING_REMINDER_KEY) or {}
    task = str(pending.get("task") or "").strip()
    if not task:
        return None
    if not _pending_question_still_open(conversation_id, pending, message):
        state.pop(_PENDING_REMINDER_KEY, None)
        try:
            database.save_task_state(conversation_id, state)
        except Exception:  # noqa: BLE001
            pass
        return None
    when = one_off_time.resolve(message)
    if when["at"] is None:
        return None
    _save_message(conversation_id, "user", message)
    state.pop(_PENDING_REMINDER_KEY, None)
    try:
        database.save_task_state(conversation_id, state)
    except Exception:  # noqa: BLE001
        pass
    try:
        booked = routine_store.create_once(title=task, instruction=f"提醒我：{task}",
                                           run_at=when["at"])
    except ValueError:
        msg = "那個時間已經過了，我沒排。跟我說一個還沒到的時間就行。"
        _save_message(conversation_id, "assistant", msg)
        return _with_conv({"status": progress.DONE, "friendly_message": msg, "steps": [],
                           "confirmation": None, "context_update": {},
                           "meta": {"reason": "one_off_in_the_past"}}, conversation_id)
    stamp = one_off_time.describe(when["at"])
    msg = (f"好，{stamp}我會提醒你：{booked['title']}。這是一次性的，"
           f"不想要了就說「{booked['title']}不用做」。")
    _save_message(conversation_id, "assistant", msg)
    return _with_conv({"status": progress.DONE, "friendly_message": msg, "steps": [],
                       "confirmation": None, "context_update": {},
                       "meta": {"reason": "one_off_created", "routine": booked}},
                      conversation_id)


def _pending_question_still_open(conversation_id: str, pending: dict, message: str) -> bool:
    """Is 「大概多久之後？」 still the last thing said, and recent?

    Answered in the very next turn of the same conversation, within the window. Any
    other turn in between means the user moved on, and the question is dropped.
    """
    import time

    from app.db import database

    try:
        age = time.time() - float(pending.get("asked_at") or 0)
    except (TypeError, ValueError):
        return False
    if age > PENDING_REMINDER_TTL_S:
        return False
    question = str(pending.get("question") or "")
    if not question:
        return False
    try:
        recent = database.recent_messages(conversation_id, limit=3)
    except Exception:  # noqa: BLE001
        return False
    # This answer may already be saved by the time it is read; skip it.
    if recent and recent[-1].get("role") == "user" and recent[-1].get("content") == message:
        recent = recent[:-1]
    return bool(recent) and recent[-1].get("role") == "assistant" \
        and recent[-1].get("content") == question


def _one_off_when(task: dict) -> str:
    """A single reminder's time, said the way a person would."""
    from app.agent import one_off_time

    from datetime import datetime as _dt, timezone as _dt_timezone

    at = task.get("next_run_at")
    if isinstance(at, str):
        try:
            at = _dt.fromisoformat(at.replace("Z", "+00:00"))
        except ValueError:
            return task.get("time_local", "")
    if at is None:
        return task.get("time_local", "")
    # Stored UTC comes back from SQLite without a tzinfo. Converting a naive value
    # treats it as machine-local, which read 09:00 Taipei back as 明天凌晨1點.
    if at.tzinfo is None:
        at = at.replace(tzinfo=_dt_timezone.utc)
    return one_off_time.describe(at.astimezone(one_off_time._tz(task.get("timezone", ""))))
