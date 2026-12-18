"""The engine that keeps an assignment going, day after day.

What it does on every scheduler tick (app/runtime/proactive.py calls `tick`):

  1. for each ACTIVE assignment, the times it is due today (and yesterday, for a computer
     that was off) are worked out in the owner's time zone;
  2. a little before a time (`PREPARE_LEAD_S`) the item is PREPARED by the assignment's
     kind (a post is written, checked and given its media) and kept as a draft;
  3. at the time, a READY draft is carried out - written down first in the run records
     (app/runtime/run_ledger), so a crash or restart can never make it happen twice;
  4. a time missed by more than the kind's late limit (two hours for posts) is skipped
     and said, never done late;
  5. what needs the owner (an unverifiable fact, missing media, approval of automatic
     publishing) waits as a held / needs-approval draft until the owner decides.

The engine knows nothing about posts: a kind registers a handler (`register`) with
`prepare(assignment, slot)` and `execute(assignment, draft)`. Paused assignments do
nothing; stopped ones are kept for their history and never run again.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional, Protocol

from app.assignments import store
from app.logging_setup import get_logger

logger = get_logger("app.assignments.engine")

TZ_NAME = "Asia/Taipei"
PREPARE_LEAD_S = 60 * 60          # drafts are written up to an hour before their time
LOOK_BACK_DAYS = 1                # a computer off overnight still learns what it missed

READY = "ready"                   # will be carried out at its time
NEEDS_APPROVAL = "needs_approval"  # automatic publishing not approved: the owner approves each
HELD = "held"                     # needs the owner's review (a fact, media, a rule, the budget)
DONE = "published"
FAILED = "failed"
UNCERTAIN = "uncertain"
EXPIRED = "expired"
REJECTED = "rejected"
CANCELLED = "cancelled"
PUBLISHING = "publishing"         # being carried out now (an attempt is under way)
SUBMITTED = "submitted"           # sent and seen on screen, waiting for the destination's own review
WAITING = (READY, NEEDS_APPROVAL, HELD)
RETRY = "retry"                   # a handler's answer: cut off before anything went out, try again
MAX_RETRIES = 1                   # tries again after an interruption before the press


class Handler(Protocol):
    late_limit_s: float
    ledger_kind: str

    def prepare(self, assignment: dict, slot: datetime) -> dict: ...

    def execute(self, assignment: dict, draft: dict) -> dict: ...

    def platform(self, assignment: dict) -> str: ...


_HANDLERS: dict[str, Handler] = {}
_TICK_LOCK = threading.Lock()


def register(kind: str, handler: Handler) -> None:
    _HANDLERS[kind] = handler


def handler_for(kind: str) -> Optional[Handler]:
    if not _HANDLERS:
        from app.social import assignment as _social  # noqa: F401 - registers "social"
    return _HANDLERS.get(kind)


def tz():
    from zoneinfo import ZoneInfo

    return ZoneInfo(TZ_NAME)


def now_local(now: Optional[datetime] = None) -> datetime:
    return (now or datetime.now(timezone.utc)).astimezone(tz())


# ── the owner's controls ─────────────────────────────────────────────────────────
def create(kind: str, title: str, spec: dict, schedule: dict, budget: dict, *, said: str = "") -> dict:
    a = store.add({"kind": kind, "title": title, "status": store.ACTIVE, "spec": spec, "schedule": schedule,
                   "budget": budget, "approval": {"auto_publish": False}, "said": said[:400],
                   "resumed_at": time.time()})
    store.note(a["id"], "created", f"建立長期任務「{title}」")
    return a


# Pauses the system made because of the ACCOUNT: the browser was another account, the page
# asked for a verification, showed an account warning, or asked to sign in. Lifted only
# after the kind has looked again and confirmed who is signed in (`verify_for_resume`);
# a pause the owner asked for is lifted by the owner's word, as before.
SAFETY_PAUSES = ("wrong_account", "security_challenge", "account_warning", "sign_in")


def pause(assignment_id: int, reason: str = "你說暫停", *, kind: str = "") -> Optional[dict]:
    a = store.get(assignment_id)
    if not a or a["status"] == store.STOPPED:
        return None
    changes: dict[str, Any] = {"status": store.PAUSED, "paused_reason": reason}
    if kind in SAFETY_PAUSES:
        # Kept with the assignment itself (on disk): a restart, a permission that is still
        # valid, or a later 「暫停」 by the owner never turns it into an ordinary pause.
        changes["safety_pause"] = {"kind": kind, "at": time.time(), "reason": reason[:200]}
    a = store.update(assignment_id, **changes)
    store.note(assignment_id, "paused", f"暫停：{reason}")
    _permission_log(assignment_id, "pause", reason)
    return a


def _permission_log(assignment_id: int, action: str, detail: str = "", *, source: str = "") -> None:
    """Pauses, resumes, stops and decisions on posts go into the account's permissions log."""
    try:
        from app.assignments import permissions

        src = source or ("owner" if detail.startswith("你") else "system")
        permissions.note(assignment_id, action, source=src, detail=detail)
    except Exception as exc:  # noqa: BLE001 - the log never stops the action
        logger.warning("permission log failed: %s", exc)


def resume(assignment_id: int, *, source: str = "owner") -> Optional[dict]:
    """The owner's word to go on. An ordinary pause ends with it. A SAFETY pause (see
    SAFETY_PAUSES) ends only when the kind has checked again, now, that the right account
    is there and nothing asks for a verification - the check comes first and the pause is
    lifted after it, never the other way round (owner, 2026-12-09). Not confirmed, not able
    to look, no way to check: the assignment stays paused and says why (`resume_refused`)."""
    a = store.get(assignment_id)
    if not a or a["status"] == store.STOPPED:
        return None
    held = a.get("safety_pause")
    if isinstance(held, dict) and held.get("kind") in SAFETY_PAUSES:
        handler = handler_for(str(a.get("kind")))
        check = getattr(handler, "verify_for_resume", None)
        try:
            verdict = check(a, held) if check is not None else {
                "ok": False, "message": "這類任務沒有辦法在恢復前重新核對帳號，維持暫停"}
        except Exception as exc:  # noqa: BLE001 - a check that fails confirms nothing
            logger.warning("assignment %s resume check failed: %s", assignment_id, exc)
            verdict = {"ok": False, "message": f"恢復前的核對出錯（{type(exc).__name__}），沒有確認到帳號，維持暫停"}
        why = str(verdict.get("message") or "")
        if not verdict.get("ok"):
            a = store.update(assignment_id, resume_refused={"at": time.time(), "why": why[:300]})
            store.note(assignment_id, "resume_refused", f"沒有恢復：{why}"[:300])
            _permission_log(assignment_id, "resume_refused", why[:200], source="system")
            return a
        store.note(assignment_id, "safety_check", why[:300])
        _permission_log(assignment_id, "safety_check", why[:200], source="system")
    a = store.update(assignment_id, status=store.ACTIVE, paused_reason="", resumed_at=time.time(),
                     safety_pause=None, resume_refused=None)
    store.note(assignment_id, "resumed", "恢復執行")
    _permission_log(assignment_id, "resume", source=source)
    return a


def stop(assignment_id: int) -> Optional[dict]:
    """Permanently: kept for its history, never run again; drafts still waiting are cancelled."""
    a = store.get(assignment_id)
    if not a:
        return None
    for d in store.drafts(assignment_id):
        if d.get("status") in WAITING:
            store.update_draft(d["id"], status=CANCELLED, hold_reason="長期任務已停止")
    a = store.update(assignment_id, status=store.STOPPED, stopped_at=time.time())
    store.note(assignment_id, "stopped", "永久停止（紀錄保留）")
    _permission_log(assignment_id, "stop", source="owner")
    return a


def modify(assignment_id: int, *, spec: Optional[dict] = None, schedule: Optional[dict] = None,
           budget: Optional[dict] = None, title: Optional[str] = None) -> Optional[dict]:
    changes: dict[str, Any] = {}
    if spec:
        changes["spec"] = spec
    if schedule:
        changes["schedule"] = schedule
    if budget:
        changes["budget"] = budget
    if title:
        changes["title"] = title
    if not changes:
        return store.get(assignment_id)
    a = store.update(assignment_id, **changes)
    if schedule:
        # Drafts written for the old times are not carried out at them.
        for d in store.drafts(assignment_id):
            if d.get("status") in WAITING:
                store.update_draft(d["id"], status=CANCELLED, hold_reason="時間改了，這篇會依新時間重新準備")
    store.note(assignment_id, "modified", "修改：" + "、".join(changes))
    return a


def approve_auto_publish(assignment_id: int, approved: bool = True, *, simulated: bool = False,
                         scope: Optional[dict] = None, until: Optional[float] = None) -> Optional[dict]:
    """The owner's ONE approval for automatic publishing of this assignment's ready items.
    `simulated`: made by a simulation, kept as such - never the owner's consent.
    `scope` / `until`: what the owner's yes named (where, as whom, about what, how often) and
    until when. The kind checks them before every post: a permission covers what it named
    and nothing else, and it ends (Phase 3, 2026-12-09).
    Kept with the account's permissions (M6) with who decided and when."""
    from app.assignments import permissions

    permissions.active(assignment_id, "auto_publish")          # earlier settings carried over first
    approval: dict[str, Any] = {"auto_publish": bool(approved), "simulated": bool(simulated and approved),
                                "approved_at": time.time() if approved else None}
    if approved and scope is not None:
        approval["scope"] = scope
    if approved and until:
        approval["until"] = float(until)
    a = store.update(assignment_id, approval=approval)
    if a:
        source = "simulation" if simulated else "owner"
        if approved:
            permissions.grant(assignment_id, "auto_publish", "", source=source, note_text=(
                "整個帳號自動發布" + (f"，到 {time.strftime('%Y-%m-%d', time.localtime(until))} 為止" if until else "")))
        else:
            permissions.revoke(assignment_id, "auto_publish", "", by=source, reason="改回每篇先給你看")
        store.note(assignment_id, "approval", ("模擬測試：" if simulated else "")
                   + ("核准自動發布" if approved else "取消自動發布核准"))
        if approved:
            for d in store.drafts(assignment_id):
                if d.get("status") == NEEDS_APPROVAL:
                    store.update_draft(d["id"], status=READY)
    return a


def _event(draft: dict, event: str, **detail: Any) -> None:
    """Tell the kind what happened to one of its drafts (a social account keeps it in its
    editorial memory). Never stops the owner's action."""
    a = store.get(int(draft.get("assignment_id") or 0))
    handler = handler_for(str(a.get("kind"))) if a else None
    hook = getattr(handler, "on_event", None)
    if hook is None:
        return
    try:
        hook(a, draft, event, **detail)
    except Exception as exc:  # noqa: BLE001
        logger.warning("assignment event %s failed: %s", event, exc)


def approve_draft(draft_id: str, text: Optional[str] = None, *, simulated: bool = False) -> Optional[dict]:
    """The owner reviewed one prepared item (edited or not): it goes out at its time.
    `simulated` marks an approval made by a test or simulation - never counted as the
    owner's (owner, 2026-11-15)."""
    d = store.get_draft(draft_id)
    if not d or d.get("status") not in WAITING:
        return None
    before = d.get("text") or ""
    changes: dict[str, Any] = {"status": READY, "hold_reason": ""}
    changes["approved_by_simulation" if simulated else "approved_by_owner"] = True
    if text is not None and text.strip() and text.strip() != before.strip():
        changes["text"] = text.strip()
        changes["edited_by_owner"] = True
    d = store.update_draft(draft_id, **changes)
    who = "模擬測試核准了這篇" if simulated else "你核准了這篇"
    store.note(d["assignment_id"], "draft_approved", who + ("（有修改）" if changes.get("edited_by_owner") else ""))
    _permission_log(d["assignment_id"], "approve_draft", f"{str(d.get('slot'))[5:16]} 「{(d.get('plan') or {}).get('subject') or ''}」"
                    + ("（有修改）" if changes.get("edited_by_owner") else "")
                    + ("；連同第一次使用的素材" if d.get("media_first_use") else ""), source="simulation" if simulated else "owner")
    _event(d, "approved", simulated=simulated)
    if changes.get("edited_by_owner"):
        _event(d, "edited", before=before, after=d["text"])
    return d


def reject_draft(draft_id: str, reason: str = "", *, replaced: bool = False) -> Optional[dict]:
    """Sent back: never published, and the kind remembers why."""
    d = store.get_draft(draft_id)
    if not d or d.get("status") not in WAITING:
        return None
    d = store.update_draft(draft_id, status=REJECTED, reject_reason=(reason or "")[:200], replaced=replaced)
    store.note(d["assignment_id"], "draft_rejected", ("你要求重寫這篇" if replaced else "你退回了這篇，不會發")
               + (f"：{reason}" if reason else ""))
    _permission_log(d["assignment_id"], "reject_draft", f"{str(d.get('slot'))[5:16]} 「{(d.get('plan') or {}).get('subject') or ''}」"
                    + (f"：{reason}" if reason else ""), source="owner")
    _event(d, "rejected", reason=reason)
    return d


def redo_draft(draft_id: str, reason: str = "") -> Optional[dict]:
    """The owner wants another draft for the same time: the old one is rejected (and
    remembered as such), a new one is prepared now."""
    d = reject_draft(draft_id, reason, replaced=True)
    if d is None:
        return None
    a = store.get(int(d["assignment_id"]))
    handler = handler_for(str(a.get("kind"))) if a else None
    if not a or handler is None or a.get("status") == store.STOPPED:
        return None
    slot = datetime.fromisoformat(str(d["slot"]))
    new = store.save_draft(handler.prepare(a, slot))
    store.note(a["id"], "prepared", f"重新準備 {_clock(slot)} 的內容（{_STATUS_ZH.get(new['status'], new['status'])}）"
               + (f"：{new.get('hold_reason')}" if new.get("hold_reason") else ""))
    return new


def reprepare(draft_id: str) -> Optional[dict]:
    """Prepare a held item again IN PLACE when nothing was written for it (a proposal the
    owner has now agreed to, a source that is back). Nothing is rejected or remembered as
    rejected - there was no text to reject. A written draft goes through redo_draft."""
    d = store.get_draft(draft_id)
    if not d or d.get("status") != HELD or (d.get("text") or "").strip():
        return None
    a = store.get(int(d["assignment_id"]))
    handler = handler_for(str(a.get("kind"))) if a else None
    if not a or handler is None or a.get("status") == store.STOPPED:
        return None
    slot = datetime.fromisoformat(str(d["slot"]))
    fresh = handler.prepare(a, slot)
    fresh.pop("id", None)
    d = store.update_draft(draft_id, **{**fresh, "proposal": fresh.get("proposal", False)})
    store.note(a["id"], "prepared", f"重新準備 {_clock(slot)} 的內容（{_STATUS_ZH.get(d['status'], d['status'])}）"
               + (f"：{d.get('hold_reason')}" if d.get("hold_reason") else ""))
    return d


# ── when ─────────────────────────────────────────────────────────────────────────
def slots_on(assignment: dict, day: datetime) -> list[datetime]:
    sched = assignment.get("schedule") or {}
    weekdays = sched.get("weekdays")
    if weekdays and day.weekday() not in weekdays:
        return []
    out = []
    for hhmm in sched.get("times") or ["09:00"]:
        try:
            h, m = (int(x) for x in str(hhmm).split(":"))
        except ValueError:
            continue
        out.append(day.replace(hour=h, minute=m, second=0, microsecond=0))
    return sorted(out)


def upcoming(assignment: dict, *, now: Optional[datetime] = None, count: int = 5) -> list[datetime]:
    local = now_local(now)
    out: list[datetime] = []
    for offset in range(0, 15):
        day = (local + timedelta(days=offset)).replace(hour=0, minute=0, second=0, microsecond=0)
        out += [s for s in slots_on(assignment, day) if s > local]
        if len(out) >= count:
            break
    return out[:count]


def _key(assignment: dict, slot: datetime) -> str:
    from app.runtime import run_ledger

    return run_ledger.occurrence_key(f"assignment:{assignment['id']}", slot.isoformat())


def _notify(kind: str, title: str, body: str, assignment: dict, *, key: str = "") -> None:
    """Tell the owner. With a `key` (one occurrence, one outcome) the notice is stored once:
    a tick run again, or the engine started again, never tells the same thing twice. The
    key carries when the assignment was made, so it is this assignment's and no other's."""
    try:
        from app.runtime import notifications

        made = int(float(assignment.get("created_at") or 0))
        notifications.add(kind, title, body=body, key=f"{key}:{made}" if key else "")
    except Exception:  # noqa: BLE001 - a notice never stops the work
        pass
    store.note(assignment["id"], kind, f"{title}：{body}"[:300])


def _told_done(a: dict, draft: dict, slot: datetime, key: str, message: str, *, submitted: bool = False,
               recovered: bool = False) -> None:
    """The result of a post that went out is REPORTED (Phase 3, 2026-12-09: a published post
    was only written into the assignment's own history - the owner was told about every
    failure and never about a success)."""
    opening = " ".join(str(draft.get("text") or "").split())[:40]
    what = "已送出，等管理員審核" if submitted else "已發出並確認"
    _notify("task_done", f"「{a['title']}」{_clock(slot)} 那篇{what}",
            (str(message or "") + (f"　內容開頭：「{opening}」" if opening else ""))[:400],
            a, key=f"{key}:{'submitted' if submitted else 'done'}")


# ── the tick ─────────────────────────────────────────────────────────────────────
def tick(now: Optional[datetime] = None) -> dict[str, Any]:
    """One look at every active assignment. Never raises."""
    if not _TICK_LOCK.acquire(blocking=False):
        return {"busy": True}
    try:
        out: dict[str, Any] = {"prepared": [], "published": [], "skipped": [], "held": [], "failed": []}
        for a in store.all_assignments():
            if a.get("status") != store.ACTIVE:
                continue
            handler = handler_for(str(a.get("kind")))
            if handler is None:
                continue
            try:
                _tick_one(a, handler, now_local(now), out)
            except Exception as exc:  # noqa: BLE001 - one assignment never stops the others
                logger.warning("assignment %s tick failed: %s", a.get("id"), exc)
        return out
    finally:
        _TICK_LOCK.release()


def _tick_one(a: dict, handler: Handler, local: datetime, out: dict) -> None:
    from app.runtime import run_ledger

    since = datetime.fromtimestamp(max(float(a.get("created_at") or 0), float(a.get("resumed_at") or 0)), tz())
    days = [(local - timedelta(days=d)).replace(hour=0, minute=0, second=0, microsecond=0)
            for d in range(LOOK_BACK_DAYS, -2, -1)]
    for slot in [s for day in days for s in slots_on(a, day)]:
        if slot < since - timedelta(minutes=1) or slot - local > timedelta(seconds=PREPARE_LEAD_S):
            continue
        a = store.get(a["id"]) or a
        if a.get("status") != store.ACTIVE:
            return
        key = _key(a, slot)
        if run_ledger.finished(key):
            continue
        draft = store.draft_for(a["id"], slot.isoformat())
        due = slot <= local
        if due:
            prior = run_ledger.interrupted(key)
            if prior and run_ledger.may_have_gone_out(prior):
                # A handler that can LOOK at the destination does, before anything else:
                # the post seen there is done (never sent again); not seen stays uncertain.
                look = getattr(handler, "reconcile", None)
                seen = None
                if look is not None and draft:
                    try:
                        seen = look(a, draft)
                    except Exception as exc:  # noqa: BLE001 - not able to look = uncertain
                        logger.warning("assignment %s reconcile failed: %s", a.get("id"), exc)
                if seen and seen.get("status") in (DONE, SUBMITTED):
                    run_ledger.finish(key, run_ledger.DONE, str(seen.get("message") or ""))
                    store.update_draft(draft["id"], status=seen["status"], result=seen.get("message", ""),
                                       done_at=time.time(), recovered_after_restart=True,
                                       identity_evidence=seen.get("identity_evidence", ""),
                                       screen=seen.get("screen") or {})
                    store.note(a["id"], "published" if seen["status"] == DONE else "submitted",
                               f"{_clock(slot)} {seen.get('message', '')}")
                    out.setdefault("published" if seen["status"] == DONE else "submitted", []).append(draft["id"])
                    _event(store.get_draft(draft["id"]) or draft, "published" if seen["status"] == DONE else "submitted")
                    _told_done(a, draft, slot, key, str(seen.get("message") or ""),
                               submitted=seen["status"] == SUBMITTED, recovered=True)
                    continue
                run_ledger.finish(key, run_ledger.UNCERTAIN, "上次執行在送出之後被中斷")
                # What the look found (a missing identity record, another account on screen) is
                # said as it is; with nothing found, only that the result is not known.
                found = str((seen or {}).get("message") or "")
                if draft:
                    store.update_draft(draft["id"], status=UNCERTAIN, result=found or draft.get("result", ""),
                                       identity_evidence=(seen or {}).get("identity_evidence", ""),
                                       screen=(seen or {}).get("screen") or draft.get("screen") or {})
                _notify("alert", f"「{a['title']}」{_clock(slot)} 那篇結果不確定",
                        found or "上次送出之後小言被關掉或當掉，沒能確認結果。為了不重複發文，不會再發一次；請你看一下平台上有沒有這一篇。", a,
                        key=f"{key}:uncertain")
                out["skipped"].append(key)
                if seen and seen.get("pause"):
                    pause(a["id"], str(seen["pause"]), kind=str(seen.get("pause_kind") or ""))
                    _notify("alert", f"已暫停「{a['title']}」", str(seen["pause"]), a, key=f"{key}:paused")
                    return
                continue
            if prior and draft and draft.get("status") == PUBLISHING:
                # Cut off before anything could go out (the press was never written down):
                # the attempt starts again from the beginning, within the time limit below.
                store.update_draft(draft["id"], status=READY, interrupted_before_press=True)
                store.note(a["id"], "info", f"{_clock(slot)} 那篇上次在送出之前被中斷，這次重新操作")
                draft = store.get_draft(draft["id"]) or draft
            late_s = (local - slot).total_seconds()
            if late_s > handler.late_limit_s:
                run_ledger.begin(key, job=f"assignment:{a['id']}", title=a["title"], kind=handler.ledger_kind,
                                 platform=handler.platform(a), scheduled_at=slot.isoformat())
                run_ledger.finish(key, run_ledger.SKIPPED_LATE, f"晚了 {int(late_s // 60)} 分鐘")
                if draft and draft.get("status") in WAITING:
                    # Why it was waiting stays readable; the expiry is said beside it.
                    store.update_draft(draft["id"], status=EXPIRED, expired_note="超過預定時間 2 小時，沒有補發",
                                       hold_reason=draft.get("hold_reason") or "超過預定時間 2 小時，沒有補發")
                _notify("info", f"「{a['title']}」{_clock(slot)} 那篇沒有補發",
                        f"現在已經晚了 {int(late_s // 3600)} 小時 {int(late_s % 3600 // 60)} 分（超過 2 小時就不補發，免得在不對的時間發出去）。", a,
                        key=f"{key}:skipped_late")
                out["skipped"].append(key)
                continue
        if draft is None:
            draft = handler.prepare(a, slot)
            draft = store.save_draft(draft)
            out["prepared"].append(draft["id"])
            subject = (draft.get("plan") or {}).get("subject")
            store.note(a["id"], "prepared", f"準備好 {_clock(slot)} 的內容（{_STATUS_ZH.get(draft['status'], draft['status'])}）"
                       + (f"，主題：{subject}" if subject else "")
                       + (f"：{draft.get('hold_reason')}" if draft.get("hold_reason") else ""))
            if draft["status"] == HELD:
                out["held"].append(draft["id"])
                _notify("alert", f"「{a['title']}」有一篇等你審核", draft.get("hold_reason") or "請到長期任務頁面看一下。", a)
            if draft.get("pause_assignment"):
                pause(a["id"], draft["pause_assignment"])
                _notify("alert", f"已暫停「{a['title']}」", draft["pause_assignment"], a)
                return
        if not due or draft.get("status") != READY:
            continue
        check = getattr(handler, "before_publish", None)
        if check is not None:
            try:
                why = check(a, draft, local)
            except Exception as exc:  # noqa: BLE001 - when the check itself fails, nothing goes out
                why = f"發布前的檢查出錯（{type(exc).__name__}），先不發"
            if why:
                # Held, not failed: nothing was sent and nothing is written to the run ledger,
                # so the owner can still decide (approve it again within the time limit).
                store.update_draft(draft["id"], status=HELD, hold_reason=why, blocked_before_publish=True)
                out["held"].append(draft["id"])
                _permission_log(a["id"], "block_before_publish", f"{_clock(slot)}：{why}", source="system")
                _notify("alert", f"「{a['title']}」{_clock(slot)} 那篇在發布前停下來了", why, a)
                continue
        _carry_out(a, handler, draft, slot, key, out)


def _carry_out(a: dict, handler: Handler, draft: dict, slot: datetime, key: str, out: dict) -> None:
    from app.runtime import run_ledger

    platform = handler.platform(a)
    run_ledger.begin(key, job=f"assignment:{a['id']}", title=a["title"], kind=handler.ledger_kind,
                     platform=platform, scheduled_at=slot.isoformat())
    store.update_draft(draft["id"], status=PUBLISHING, attempt_started_at=time.time())
    try:
        with run_ledger.running(key):
            result = handler.execute(a, draft)
            if (result.get("status") == UNCERTAIN and result.get("look_again")
                    and getattr(handler, "reconcile", None) is not None):
                # Pressed, result not seen (the window was lost, the page never answered):
                # LOOK once more in a fresh window - looking, never pressing again.
                try:
                    seen = handler.reconcile(a, draft)
                except Exception as exc:  # noqa: BLE001 - not able to look = still uncertain
                    logger.warning("assignment %s look again failed: %s", a.get("id"), exc)
                    seen = None
                if seen and seen.get("status") in (DONE, SUBMITTED):
                    result = {**result, **seen}
                elif seen and seen.get("status") == UNCERTAIN:
                    # Looked, and still not provable (the identity record is missing, or the
                    # screen is another account now): its own words, never 「done」.
                    result = {**result, **{k: v for k, v in seen.items() if k != "status"}}
    except Exception as exc:  # noqa: BLE001
        result = {"status": FAILED, "message": f"執行時出錯：{type(exc).__name__}"}
    status = result.get("status") or FAILED
    if status in (HELD, RETRY):
        # Stopped before anything went out: given back so it can be done once the owner
        # has dealt with what was on screen (HELD), or tried again after an interruption
        # (RETRY). If an outward step was written down, it is UNCERTAIN instead.
        tries = int(draft.get("retries") or 0) + (1 if status == RETRY else 0)
        if run_ledger.release(key, str(result.get("message") or "")):
            if status == RETRY and tries <= MAX_RETRIES:
                store.update_draft(draft["id"], status=READY, retries=tries, result=result.get("message", ""),
                                   interrupted_before_press=True)
                store.note(a["id"], "info", f"{_clock(slot)} 那篇在送出之前被中斷（{result.get('message', '')}），下一輪重新操作")
                out.setdefault("retry", []).append(draft["id"])
                return
            if status == RETRY:
                run_ledger.begin(key, job=f"assignment:{a['id']}", title=a["title"], kind=handler.ledger_kind,
                                 platform=platform, scheduled_at=slot.isoformat())
                run_ledger.finish(key, run_ledger.FAILED, str(result.get("message") or ""), not_sent=True)
                status = FAILED
            else:
                store.update_draft(draft["id"], status=HELD, hold_reason=str(result.get("message") or ""),
                                   handoff=True, screen=result.get("screen") or {}, retries=tries)
                out["held"].append(draft["id"])
                _permission_log(a["id"], "handoff", f"{_clock(slot)}：{result.get('message', '')}", source="system")
                if not result.get("pause"):
                    # A stop that also pauses is told once, by the pause (it says both).
                    _notify("alert", f"「{a['title']}」{_clock(slot)} 那篇要你處理", str(result.get("message") or ""), a,
                            key=f"{key}:needs_owner:{tries}")
                _pause_if_asked(a, handler, result, ok=False)
                return
        else:
            status = UNCERTAIN
    entry = run_ledger.get(key)
    if not (entry and entry.get("status") in run_ledger.FINISHED):      # not finished above
        entry = run_ledger.finish(key, run_ledger.DONE if status in (DONE, SUBMITTED) else run_ledger.FAILED,
                                  str(result.get("message") or ""), not_sent=bool(result.get("not_sent")))
    if entry and entry.get("status") == run_ledger.UNCERTAIN and status not in (DONE, SUBMITTED):
        status = UNCERTAIN
    store.update_draft(draft["id"], status=status, post_id=result.get("post_id"), result=result.get("message", ""),
                       done_at=time.time(), screen=result.get("screen") or {},
                       identity_evidence=result.get("identity_evidence", ""))
    if status == DONE:
        out["published"].append(draft["id"])
        store.note(a["id"], "published", f"{_clock(slot)} 已發出並確認：{result.get('message', '')}")
        _event(store.get_draft(draft["id"]) or draft, "published")
        _told_done(a, draft, slot, key, str(result.get("message") or ""))
    elif status == SUBMITTED:
        out.setdefault("submitted", []).append(draft["id"])
        store.note(a["id"], "submitted", f"{_clock(slot)} 已送出，等這個社團的管理員審核：{result.get('message', '')}")
        _event(store.get_draft(draft["id"]) or draft, "submitted")
        _told_done(a, draft, slot, key, str(result.get("message") or ""), submitted=True)
    else:
        out["failed"].append(draft["id"])
        _notify("alert", f"「{a['title']}」{_clock(slot)} 那篇{'結果不確定' if status == UNCERTAIN else '沒有發出去'}",
                str(result.get("message") or ""), a, key=f"{key}:{'uncertain' if status == UNCERTAIN else 'failed'}")
    _pause_if_asked(a, handler, result, ok=status in (DONE, SUBMITTED))


def _pause_if_asked(a: dict, handler: Handler, result: dict, *, ok: bool) -> None:
    """The run asked for this assignment to pause (a sign-in wall, an account warning), or
    the kind's own rule does after this run (two failures in a row)."""
    reason = str(result.get("pause") or "")
    after = getattr(handler, "after_run", None)
    if after is not None and not reason and not result.get("handoff"):
        try:
            reason = after(a, ok)            # e.g. two failures in a row
        except Exception:  # noqa: BLE001
            reason = ""
    if reason:
        pause(a["id"], reason, kind=str(result.get("pause_kind") or ""))
        _notify("alert", f"已暫停「{a['title']}」", reason, a)


def _clock(slot: datetime) -> str:
    return slot.strftime("%m/%d %H:%M")


_STATUS_ZH = {READY: "準備好，時間到會發", NEEDS_APPROVAL: "等你核准", HELD: "等你審核", DONE: "已發出",
              FAILED: "沒發出去", UNCERTAIN: "結果不確定", EXPIRED: "過時沒補發", REJECTED: "你退回了",
              CANCELLED: "已取消", PUBLISHING: "發布中（正在操作畫面）", SUBMITTED: "已送出，等平台審核"}


def status_zh(status: str) -> str:
    return _STATUS_ZH.get(status, status)


def overview(now: Optional[datetime] = None) -> dict[str, Any]:
    """Everything the page shows, in one read."""
    local = now_local(now)
    items = []
    for a in store.all_assignments():
        handler = handler_for(str(a.get("kind")))
        nexts = upcoming(a, now=local) if a.get("status") == store.ACTIVE else []
        items.append({**a, "platform": handler.platform(a) if handler else "",
                      "upcoming": [s.isoformat() for s in nexts],
                      "drafts": sorted(store.drafts(a["id"]), key=lambda d: d.get("slot") or "", reverse=True)[:30],
                      "history": store.history(a["id"], limit=40)})
    return {"now": local.isoformat(), "assignments": items, "status_names": _STATUS_ZH}


# ── groups: one instruction managing several destinations ────────────────────────
def create_group(title: str, members: list[dict[str, Any]], *, said: str = "") -> dict[str, Any]:
    """One owner instruction, several destinations. Each member becomes an assignment of
    its own (kind, title, spec, schedule, budget) with the group's id; nothing - least of
    all an approval - is shared between them. Returns the group with its members."""
    group = store.add_group({"title": title, "said": said[:400], "members": []})
    ids = []
    for m in members:
        a = create(m.get("kind") or "social", m["title"], {**(m.get("spec") or {}), "group_id": group["id"]},
                   m.get("schedule") or {"times": ["09:00"]}, m.get("budget") or {}, said=said)
        ids.append(a["id"])
    group = store.update_group(group["id"], members=ids) or group
    return {**group, "assignments": [store.get(i) for i in ids]}


def group_of(assignment: dict) -> Optional[dict[str, Any]]:
    gid = (assignment.get("spec") or {}).get("group_id")
    return store.get_group(int(gid)) if gid else None


def pause_group(group_id: int, reason: str = "你說暫停") -> list[dict]:
    g = store.get_group(group_id)
    return [x for x in (pause(i, reason) for i in (g or {}).get("members") or []) if x]


def resume_group(group_id: int) -> list[dict]:
    """Resumes each destination of the group. A destination whose platform is paused for an
    account warning stays held by that pause (app/social/account_guard) until the owner
    clears it there - resuming the group does not override it."""
    g = store.get_group(group_id)
    return [x for x in (resume(i) for i in (g or {}).get("members") or []) if x]


def stop_group(group_id: int) -> list[dict]:
    g = store.get_group(group_id)
    out = [x for x in (stop(i) for i in (g or {}).get("members") or []) if x]
    store.update_group(group_id, stopped_at=time.time())
    return out


def group_overview(now: Optional[datetime] = None) -> dict[str, Any]:
    """Every group and its destinations, each with its own plan and state, in one read."""
    full = overview(now)
    by_id = {a["id"]: a for a in full["assignments"]}
    out = []
    for g in store.groups():
        members = [by_id[i] for i in g.get("members") or [] if i in by_id]
        out.append({**g, "destinations": members})
    grouped = {i for g in store.groups() for i in g.get("members") or []}
    return {"now": full["now"], "groups": out, "status_names": full["status_names"],
            "single": [a for a in full["assignments"] if a["id"] not in grouped]}


def forget_all() -> None:
    store.forget_all()


Clock = Callable[[], datetime]
