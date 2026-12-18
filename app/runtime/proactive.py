"""Proactive scheduler — the autonomous trigger that makes 小言 a standby butler.

The 24/7 supervisor keeps the process alive; this is what makes it *act* on its
own: it ticks on an interval, finds due routines, and runs them through the one
normal agent path (router.handle_chat). Creating the routine is the owner's
standing authorization, so the scheduler does not ask a second time when the
time arrives. Safety/confirmation gates inside the agent loop remain untouched.

``plan_actions`` and the per-routine decision are pure + unit-tested; ``tick``
runs one cycle; ``ProactiveScheduler`` is the optional background thread the
server starts in its lifespan. There is no second automation engine.
"""

from __future__ import annotations

import re

import contextvars
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from app.logging_setup import get_logger
from app.routines import store
from app.runtime import notifications

logger = get_logger("app.runtime.proactive")

ChatHandler = Callable[[str, str], dict[str, Any]]

AUTO_RUN = "auto_run"
ROUTINE_CONVERSATION_PREFIX = "routine-"

# Marks a turn the SCHEDULER started, so a fired reminder cannot book another one of
# itself. A conversation-id prefix was tried first and was too loose: any conversation
# named routine-something matched, including an ordinary one in the tests.
_EXECUTING_ROUTINE: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "xiaoyan_executing_routine", default=False)


def executing_routine() -> bool:
    """True while this turn is the scheduler running a standing order."""
    return bool(_EXECUTING_ROUTINE.get())
DEFAULT_INTERVAL_S = 60.0


def decide_action(routine: dict) -> str:
    """Due routines run directly.

    The routine creation step is the owner authorization. Any high-risk action
    inside the resulting agent turn still goes through the normal safety gate.
    """
    return AUTO_RUN


def plan_actions(due: list[dict], now: Optional[datetime] = None) -> list[dict]:
    """Pure: map each due routine to {routine, action}."""
    return [{"routine": r, "action": decide_action(r)} for r in (due or [])]


def _done_values() -> set:
    """What a finished turn actually reports.

    The envelope's status is progress.DONE, which is 「已完成」 - and this compared it
    against an English word list, so no routine has ever been recorded as completed.
    last_run_at stayed empty, mark_completed never ran, and _speak_result never spoke:
    the morning briefing was executed every day and never read out, which is the whole
    point of running it. The English words are kept for handlers that return them.
    """
    from app.agent import progress

    return {progress.DONE.lower(), "done", "completed", "success", "ok"}


def _is_done(result: dict[str, Any]) -> bool:
    accepted = _done_values()
    status = str(result.get("status") or "").lower()
    if status in accepted:
        return True
    meta = str((result.get("meta") or {}).get("status") or "").lower()
    return meta in accepted


def _summary(result: dict[str, Any]) -> str:
    return (result.get("speakable_text") or result.get("friendly_message")
            or result.get("display_text") or "已完成")[:200]


def spoken_report(result: dict[str, Any]) -> str:
    """What a finished routine says out loud.

    Nobody is looking at the screen when a routine reports, so the short spoken form
    is the wrong one: a morning briefing came out as 「共 4 項，清單在畫面上」 and said
    nothing at all. The whole reply is read instead (voice_response_planner.read_whole).
    """
    from app.agent import voice_response_planner as vrp

    return vrp.read_whole(result) or \
        (result.get("speakable_text") or result.get("friendly_message") or "").strip()[:300]


def _speak_result(result: dict[str, Any]) -> None:
    """把完成的例行任務結果唸出來(伺服器跑在使用者機器上,喇叭就是送達通道)。
    best-effort:語音引擎不可用時安靜略過,絕不影響任務狀態。"""
    try:
        from app.orb import voice_out
        from app.voice import runtime as voice_runtime

        spoken = spoken_report(result)
        if not spoken or not voice_runtime.server_may_speak():
            return
        # Not over the owner: someone talking to 小言 right now is not interrupted by
        # a scheduled report; it waits until they are done.
        voice_runtime.wait_until_owner_is_quiet()
        # Queued behind anything still playing: two routines due the same minute cut
        # the 2-minute morning briefing off three seconds in.
        voice_out.speak(("" if result.get("is_reminder") else "排程報告。") + spoken, after_current=True,
                        on_started=lambda: voice_runtime.mark_activity("speaking", True, source="server",
                                                                       ttl_s=120.0),
                        on_completed=lambda: voice_runtime.mark_activity("speaking", False, source="server"),
                        on_failed=lambda: voice_runtime.mark_activity("speaking", False, source="server"))
    except Exception:  # noqa: BLE001
        pass


def _owner_task_running() -> bool:
    try:
        from app.agent import cancellation

        return any(not str(t).startswith(ROUTINE_CONVERSATION_PREFIX)
                   for t in cancellation.running_tasks())
    except Exception:  # noqa: BLE001
        return False


def _hand_the_question_to_the_owner(routine: dict, conversation_id: str, result: dict) -> None:
    try:
        from app.agent import confirmation

        pending = confirmation.by_conversation(conversation_id)
        if pending is not None:
            confirmation.cancel(pending.token_hash)
    except Exception:  # noqa: BLE001
        pass
    what = str((result.get("confirmation") or {}).get("summary") or "").strip()
    instruction = str(routine.get("instruction") or "").strip()
    notifications.add(
        "alert", f"例行任務「{routine.get('title') or instruction[:20]}」需要你確認",
        body=(f"它要{what}，" if what else "") + f"這需要你同意才會做。跟我說「{instruction}」，我會再問你一次。",
        routine_id=routine.get("id"), conversation_id=conversation_id)


_REMINDER_RE = re.compile(r"^\s*提醒我[：:]\s*(.+?)\s*$", re.S)


# A scheduled post this much past its time is skipped, never posted late (owner,
# 2026-11-15: 「Skip scheduled posts that are more than two hours late」): after the
# computer was off all morning, 「早安」 posted at six in the evening is the wrong post.
POST_LATE_LIMIT_S = 2 * 3600


def _posts_to(routine: dict) -> str:
    """The platform a routine posts to, or "" when it is not a post."""
    try:
        from app.routines import posting

        posts, platform = posting.reads(str(routine.get("instruction") or ""))
    except Exception:  # noqa: BLE001 - not readable: treated as ordinary work
        return ""
    return platform if posts and platform else ""


def _run_key(routine: dict) -> str:
    from app.runtime import run_ledger

    return run_ledger.occurrence_key(f"routine:{routine.get('id')}", str(routine.get("next_run_at") or ""))


def _scheduled_at(routine: dict) -> Optional[datetime]:
    raw = routine.get("next_run_at")
    if not raw:
        return None
    try:
        when = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)   # stored as UTC


def _taiwan_clock(when: datetime) -> str:
    try:
        from zoneinfo import ZoneInfo

        return when.astimezone(ZoneInfo("Asia/Taipei")).strftime("%m/%d %H:%M")
    except Exception:  # noqa: BLE001
        return when.strftime("%m/%d %H:%M UTC")


def _skip(routine: dict, current: datetime, status: str, title: str, body: str, kind: str) -> None:
    """Record the occurrence as not run, move the routine on, and say it once."""
    from app.runtime import run_ledger

    key = _run_key(routine)
    run_ledger.begin(key, job=f"routine:{routine.get('id')}", title=title, kind="post",
                     platform=_posts_to(routine), scheduled_at=str(routine.get("next_run_at") or ""))
    run_ledger.finish(key, status, body)
    try:
        store.advance_next_run(routine["id"], after=current)
    except Exception:  # noqa: BLE001
        pass
    notifications.add(kind, title, body=body, routine_id=routine.get("id"))


def _before_run(routine: dict, current: datetime) -> str:
    """Why this due occurrence must NOT run now ("" = it may run).

    * it ran before and may already have gone out (a crash or restart after the publish
      press): never again by itself - the owner is asked to look;
    * it already finished (the move-on was lost): moved on, not run again;
    * a post more than two hours late: skipped and said;
    * a post to a platform paused for an account warning: skipped and said.
    """
    from app.runtime import run_ledger

    key = _run_key(routine)
    name = str(routine.get("title") or routine.get("instruction") or "")[:30]
    if run_ledger.finished(key):
        try:
            store.advance_next_run(routine["id"], after=current)
        except Exception:  # noqa: BLE001
            pass
        return "already_ran"
    prior = run_ledger.interrupted(key)
    if prior and run_ledger.may_have_gone_out(prior):
        run_ledger.finish(key, run_ledger.UNCERTAIN, "上次執行在送出之後被中斷，結果不確定")
        try:
            store.advance_next_run(routine["id"], after=current)
        except Exception:  # noqa: BLE001
            pass
        notifications.add(
            "alert", f"「{name}」上次可能已經送出了",
            body=("上次執行到送出（例如按下發布）之後，小言被關掉或當掉，沒能確認結果。"
                  "為了不重複發文，我沒有再做一次。請你看一下是不是已經發出去了；下次排定的時間會照常進行。"),
            routine_id=routine.get("id"))
        return "uncertain_not_rerun"
    platform = _posts_to(routine)
    if not platform:
        return ""
    scheduled = _scheduled_at(routine)
    if scheduled is not None and (current - scheduled).total_seconds() > POST_LATE_LIMIT_S:
        late_min = int((current - scheduled).total_seconds() // 60)
        _skip(routine, current, run_ledger.SKIPPED_LATE, f"錯過的排程發文沒有補發：「{name}」",
              (f"原本排在 {_taiwan_clock(scheduled)}，現在已經晚了 {late_min // 60} 小時 {late_min % 60} 分"
               "（超過 2 小時就不補發，免得在不對的時間發出去）。這一次跳過，下次排定的時間照常。"),
              "info")
        return "skipped_late"
    from app.social import account_guard

    if account_guard.paused(platform):
        _skip(routine, current, run_ledger.SKIPPED_PAUSED, f"排程發文「{name}」這次沒有發",
              (f"{account_guard.name_of(platform)} 的自動操作已經暫停（"
               f"{(account_guard.paused(platform) or {}).get('reason', '帳號有狀況')}）。"
               f"看過帳號沒問題後說「恢復 {account_guard.name_of(platform)} 自動發文」，之後的排程就會照常。"),
              "alert")
        return "skipped_paused"
    return ""


def _after_run(routine: dict, key: str, platform: str, *, done: bool, note: str = "") -> None:
    """Write the run's end down; a post that reached the press but was not confirmed is
    UNCERTAIN (never run again by itself), and failures in a row pause the account."""
    from app.runtime import run_ledger

    try:
        entry = run_ledger.finish(key, run_ledger.DONE if done else run_ledger.FAILED, note)
        if platform:
            from app.social import account_guard

            account_guard.note_run(platform, ok=done)
            if entry and entry.get("status") == run_ledger.UNCERTAIN:
                notifications.add(
                    "alert", f"排程發文「{str(routine.get('title') or '')[:30]}」結果不確定",
                    body=("已經按下發布，但沒能確認貼文真的出現。我不會自己再發一次，"
                          "請你到平台上看一下。"), routine_id=routine.get("id"))
    except Exception:  # noqa: BLE001 - the record never stops the scheduler
        logger.info("run record skipped for %s", key)


def _reminder_text(instruction: str) -> str:
    """The thing to say for a stored reminder (「提醒我：喝水」 → 喝水), else ""."""
    m = _REMINDER_RE.match(instruction or "")
    return m.group(1).strip() if m else ""


# One tick at a time. The background ticker, /api/routines/run-due and
# /api/notifications/tick can all fire at once; two overlapping ticks read the same
# due list before either advanced it, and ran the routine twice.
_TICK_LOCK = threading.Lock()

# Per-routine outcome of a tick.
OUTCOME_COMPLETED = "completed"        # ran and the turn finished
OUTCOME_NOT_COMPLETED = "not_completed"  # ran, the turn did not finish
OUTCOME_FAILED = "failed"              # the handler raised


def tick(handler: Optional[ChatHandler] = None, *, now: Optional[datetime] = None,
         limit: int = 5) -> dict[str, Any]:
    """Run one proactive cycle. Returns a summary of what fired/was proposed.

    Paused (暫停接收新任務) means no new task starts: due routines are left due and
    NOT advanced, so they run once the owner resumes. A tick that finds another
    tick in progress returns at once instead of running the same routines again.
    """
    from app.runtime import lifecycle

    current = now or datetime.now(timezone.utc)
    # The owner's pause only. Other non-accepting states are not the scheduler's
    # to read: STOPPING is shutdown, where the scheduler thread is stopped anyway.
    if lifecycle.is_paused():
        return {"ok": True, "checked": 0, "ran": [], "completed": [], "failed": [],
                "outcomes": {}, "proposed": [], "paused": True,
                "note": "paused: not accepting new tasks",
                "tick_at": current.isoformat()}
    if _preview_only():
        # The Phase 1 preview server: standing assignments on mock platforms only - no
        # routine, scan, digest or alert of the owner's real 小言 runs here.
        _assignment_round(current)
        return {"ok": True, "checked": 0, "ran": [], "completed": [], "failed": [],
                "outcomes": {}, "proposed": [], "preview_only": True, "tick_at": current.isoformat()}
    if not _TICK_LOCK.acquire(blocking=False):
        return {"ok": True, "checked": 0, "ran": [], "completed": [], "failed": [],
                "outcomes": {}, "proposed": [], "busy": True,
                "note": "another tick is already running",
                "tick_at": current.isoformat()}
    try:
        return _tick_locked(handler, current, limit)
    finally:
        _TICK_LOCK.release()


def _tick_locked(handler: Optional[ChatHandler], current: datetime,
                 limit: int) -> dict[str, Any]:
    if handler is None:
        from app.agent import router

        handler = router.handle_chat

    due = store.due_routines(now=current)[:max(1, limit)]
    planned = plan_actions(due, current)
    ran: list = []
    # Ran and finished are different things, and the caller needs both: a routine
    # that merely ran is advanced, one that finished is marked completed.
    completed: list = []
    failed: list = []
    outcomes: dict = {}

    for item in planned:
        routine, action = item["routine"], item["action"]
        rid = routine["id"]
        if action != AUTO_RUN:
            logger.warning("unknown proactive routine action %s for %s; skipping", action, rid)
            continue

        conversation_id = f"{ROUTINE_CONVERSATION_PREFIX}{rid}"
        # A reminder is said, not re-asked of the model. 「提醒我：喝水」 went through the
        # whole agent path: the model could book it again (reminder_create is still
        # offered), answer 「要什麼時候提醒你？」 as the report, or - with the brain
        # unreachable - say nothing at all and retire the one-off unheard.
        reminder = _reminder_text(routine.get("instruction") or "")
        if reminder:
            said = f"提醒你：{reminder}"
            try:
                store.mark_completed(rid, completed_at=current)
            except Exception:  # noqa: BLE001
                pass
            notifications.add("reminder", said, body="", routine_id=rid,
                              conversation_id=conversation_id)
            _speak_result({"status": "done", "friendly_message": said, "speakable_text": said,
                           "is_reminder": True})
            completed.append(rid)
            outcomes[rid] = OUTCOME_COMPLETED
            ran.append(rid)
            continue

        # What happened to this same occurrence before, how late it is, whether its account
        # is paused: decided BEFORE anything runs (app/runtime/run_ledger).
        held = _before_run(routine, current)
        if held:
            outcomes[rid] = held
            continue

        # Not while the owner's own task is running: both would drive the same browser
        # and desktop at once. Left due (not advanced), it runs at the next tick.
        if _owner_task_running():
            outcomes[rid] = "deferred"
            continue

        # A named helper (小幫手) is told who it is, its duty, what it did before and what
        # was handed to it (app/routines/helpers.py); any other routine is its instruction.
        from app.routines import helpers as _helpers

        helper = _helpers.for_routine(routine)
        message = _helpers.brief(helper) if helper else routine["instruction"]

        # auto_run — through the normal agent path; safety/confirmation still apply.
        # Written down before it starts; an outward action inside it is written down
        # before it happens (executor → run_ledger.note_outward).
        from app.runtime import run_ledger

        platform = _posts_to(routine)
        key = _run_key(routine)
        run_ledger.begin(key, job=f"routine:{rid}", title=str(routine.get("title") or "")[:80],
                         kind="post" if platform else "task", platform=platform,
                         scheduled_at=str(routine.get("next_run_at") or ""))
        token = _EXECUTING_ROUTINE.set(True)
        try:
            with run_ledger.running(key):
                result = handler(message, conversation_id)
        except Exception as e:  # noqa: BLE001
            _after_run(routine, key, platform, done=False, note=type(e).__name__)
            logger.warning("proactive routine %s failed: %s", rid, e)
            notifications.add("alert", f"例行任務執行失敗：{routine.get('title') or rid}",
                              body=str(e)[:200], routine_id=rid)
            # 執行失敗也要推進排程,否則每 60 秒重打一次同一個任務(整天狂打 LLM+唸語音)。
            try:
                store.advance_next_run(rid, after=current)
            except Exception:  # noqa: BLE001
                pass
            failed.append(rid)
            outcomes[rid] = OUTCOME_FAILED
            continue
        finally:
            _EXECUTING_ROUTINE.reset(token)
        done = _is_done(result)
        _after_run(routine, key, platform, done=done, note=_summary(result) if isinstance(result, dict) else "")
        if helper:
            try:
                _helpers.after_run(helper, done=done, summary=_summary(result))
            except Exception as exc:  # noqa: BLE001 - a note never stops the scheduler
                logger.info("helper note skipped: %s", type(exc).__name__)
        # A routine that stopped to ask: the question was kept under the routine's own
        # conversation, where nobody can answer it - the owner's 「好」 goes to theirs,
        # and the routine never finished, every day. Withdrawn here and said plainly,
        # with the sentence that asks it again where the owner can answer.
        from app.agent import progress as _progress

        if isinstance(result, dict) and result.get("status") == _progress.WAITING_CONFIRMATION:
            _hand_the_question_to_the_owner(routine, conversation_id, result)
        # 無論完成與否都推進 next_run:完成→mark_completed(記錄+推進);未完成→advance(僅推進)。
        # 否則未完成的 auto_run 會每分鐘重跑一次(真機隱患:失敗/PARTIAL 的晨報整天狂重跑)。
        try:
            if done:
                store.mark_completed(rid, completed_at=current)
            else:
                store.advance_next_run(rid, after=current)
        except Exception:  # noqa: BLE001
            pass
        notifications.add(
            "routine_done" if done else "info",
            f"例行任務{'已完成' if done else '已嘗試'}：{routine.get('title') or routine['instruction'][:20]}",
            body=_summary(result), routine_id=rid, conversation_id=conversation_id)
        # 主動送達(晨報要真的到人):完成的例行任務把結果唸出來——通知目前沒有人輪詢,
        # 不唸=使用者永遠不知道跑完了。只唸真的完成的;念不出來也不影響任務本身。
        if done:
            _speak_result(result)
            completed.append(rid)
        outcomes[rid] = OUTCOME_COMPLETED if done else OUTCOME_NOT_COMPLETED
        ran.append(rid)

    # Looking ahead on the owner's behalf, when they switched it on (proactive_alerts).
    alerted = None
    try:
        from app.runtime import proactive_alerts

        alerted = proactive_alerts.evening_rain()
    except Exception as exc:  # noqa: BLE001 - an alert must never stop the scheduler
        logger.info("proactive alert skipped: %s", type(exc).__name__)
    _check_watched_pages()
    # Wake from sleep for the next booked work, when the owner turned that on.
    try:
        from app.system import wake_timer

        wake_timer.keep_up_to_date(current)
    except Exception as exc:  # noqa: BLE001 - never stops the scheduler
        logger.info("wake timer skipped: %s", type(exc).__name__)
    _digest_yesterday()
    _security_round(current)
    _assignment_round(current)

    return {"ok": True, "checked": len(due), "ran": ran, "completed": completed,
            "failed": failed, "outcomes": outcomes,
            "proposed": [], "tick_at": current.isoformat(),
            **({"alerted": alerted} if alerted else {})}


def _preview_only() -> bool:
    import os

    return os.environ.get("XIAOYAN_ASSIGNMENT_PREVIEW") == "1"


_ASSIGNMENT_LOCK = threading.Lock()


def _assignment_round(current: datetime) -> bool:
    """Standing assignments (app/assignments/engine.py), in their own thread: preparing
    and carrying out the day's items must not hold the routines up. One round at a time."""
    import os

    if os.environ.get("XIAOYAN_ASSIGNMENT_VIEW_ONLY") == "1":
        # A server started only to SHOW assignments another process runs (the M9-B demo's
        # overview page): it never carries anything out itself.
        return False
    if not _ASSIGNMENT_LOCK.acquire(blocking=False):
        return False

    def _run() -> None:
        try:
            from app.assignments import engine

            engine.tick(current)
        except Exception as exc:  # noqa: BLE001 - never stops the scheduler
            logger.info("assignment round skipped: %s", type(exc).__name__)
        finally:
            _ASSIGNMENT_LOCK.release()

    threading.Thread(target=_run, name="xiaoyan-assignments", daemon=True).start()
    return True


_WATCH_LOCK = threading.Lock()


def _check_watched_pages() -> bool:
    """Pages the owner asked 小言 to watch (app/routines/watchers.py), read in their own
    thread: three slow pages must not hold the routines up. One round at a time."""
    if not _WATCH_LOCK.acquire(blocking=False):
        return False

    def _run() -> None:
        try:
            from app.routines import watchers

            watchers.run_due()
        except Exception as exc:  # noqa: BLE001 - a page must never stop the scheduler
            logger.info("page watch skipped: %s", type(exc).__name__)
        finally:
            _WATCH_LOCK.release()

    threading.Thread(target=_run, name="xiaoyan-page-watch", daemon=True).start()
    return True


_DIGEST_LOCK = threading.Lock()


def _security_round(current: datetime) -> bool:
    """The security butler's daily look and weekly quick scan (app/runtime/security_watch.py),
    in its own thread: reading Defender's state is a PowerShell call."""
    try:
        from app.runtime import security_watch

        if not security_watch.due(current):
            return False
    except Exception:  # noqa: BLE001
        return False

    def _run() -> None:
        from app.runtime import security_watch

        security_watch.run(current, _owner_task_running)

    threading.Thread(target=_run, name="xiaoyan-security-watch", daemon=True).start()
    return True


def _digest_yesterday() -> bool:
    """Once a day, what the owner mentioned in passing is kept (app/agent/memory_digest.py)."""
    try:
        from app.agent import memory_digest

        if not memory_digest.due():
            return False
    except Exception:  # noqa: BLE001
        return False
    if not _DIGEST_LOCK.acquire(blocking=False):
        return False

    def _run() -> None:
        try:
            from app.agent import memory_digest, memory_tidy, memory_versions

            # Yesterday's memory is kept as a version before the day's digest adds to
            # it, and once a week the whole of it is tidied (memory_tidy).
            memory_versions.snapshot("before_digest")
            with memory_versions.bulk():
                memory_digest.run()
            memory_tidy.run()
        except Exception as exc:  # noqa: BLE001 - never stops the scheduler
            logger.info("memory digest skipped: %s", type(exc).__name__)
        finally:
            _DIGEST_LOCK.release()

    threading.Thread(target=_run, name="xiaoyan-memory-digest", daemon=True).start()
    return True


class ProactiveScheduler:
    """Optional background ticker. Owned by the server process lifespan."""

    def __init__(self, interval_s: float = DEFAULT_INTERVAL_S,
                 handler: Optional[ChatHandler] = None):
        self.interval_s = interval_s
        self.handler = handler
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def _loop(self) -> None:
        # Small initial delay so startup isn't competing with the first tick.
        self._stop.wait(min(5.0, self.interval_s))
        while not self._stop.is_set():
            try:
                tick(self.handler)
            except Exception as e:  # noqa: BLE001 — a tick must never kill the thread
                logger.warning("proactive tick error: %s", e)
            self._stop.wait(self.interval_s)

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="xiaoyan-proactive",
                                        daemon=True)
        self._thread.start()
        logger.info("proactive scheduler started (interval=%.0fs)", self.interval_s)
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        logger.info("proactive scheduler stopped")


_SCHEDULER: Optional[ProactiveScheduler] = None


def start_background(interval_s: float = DEFAULT_INTERVAL_S) -> bool:
    """Start the process-wide scheduler singleton (idempotent)."""
    global _SCHEDULER
    if _SCHEDULER is None:
        _SCHEDULER = ProactiveScheduler(interval_s=interval_s)
    return _SCHEDULER.start()


def stop_background() -> None:
    global _SCHEDULER
    if _SCHEDULER is not None:
        _SCHEDULER.stop()
