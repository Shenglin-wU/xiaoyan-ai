"""calendar_add_event / calendar_list_events / calendar_remove_event / calendar_export
- the owner's calendar (app/routines/calendar_events.py).

An event is an appointment; a reminder before it is booked through the same routine
store every other reminder uses, so it fires the same way. Listing shows events AND
the reminders due in the range, so 「我下週有什麼行程」 has one answer.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_REASONS = {
    "no_title": "這個行程叫什麼？（例如「跟王經理開會」）",
    "no_time": "什麼時候？跟我說日期和時間，例如「下週三下午三點」。",
    "vague_time": "要排在什麼時候？跟我說日期和時間，例如「下週三下午三點」。",
    "no_time_named": "我看不出是哪一天、幾點，跟我說日期和時間，例如「10月25日上午9點」。",
    "time_not_understood": "我看不懂這個時間，換個說法（例如「下週三下午三點」「10/25 09:30」）。",
    "in_the_past": "那個時間已經過了，我沒有排。",
    "end_before_start": "結束時間比開始還早，請再確認一下。",
}


def _available() -> bool:
    return True


def _number(value, default=None):
    if value in (None, ""):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _range(payload: dict) -> tuple[datetime, datetime]:
    from app.routines import calendar_events as ce

    now = ce._now()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if payload.get("from_date"):
        start = ce.parse_when(str(payload["from_date"])).get("at") or start
        start = start.replace(hour=0, minute=0)
    stop = start + timedelta(days=14)
    if payload.get("to_date"):
        end = ce.parse_when(str(payload["to_date"])).get("at")
        if end is not None:
            stop = end.replace(hour=0, minute=0) + timedelta(days=1)
    return start, max(stop, start + timedelta(days=1))


def _add(payload: dict) -> ToolResult:
    from app.routines import calendar_events as ce

    got = ce.add(title=str(payload.get("title") or ""), when=str(payload.get("when") or ""),
                 end=str(payload.get("end") or ""), minutes=_number(payload.get("minutes")),
                 location=str(payload.get("location") or ""), notes=str(payload.get("notes") or ""),
                 remind_before=_number(payload.get("remind_before_minutes")))
    if not got.get("ok"):
        reason = got.get("reason", "time_not_understood")
        return results.fail(reason, _REASONS.get(reason.replace("end_", ""), _REASONS["time_not_understood"]))
    event = got["event"]
    summary = f"已排進行事曆：{ce.describe(event)}。"
    rem = got.get("reminder") or {}
    if rem.get("id"):
        at = ce._at(rem["at"])
        summary += f"會在 {at.month}/{at.day} {at:%H:%M} 提醒你。"
    elif rem.get("skipped"):
        summary += "要提前提醒的那個時間已經過了，所以沒有排提醒。"
    if got["conflicts"]:
        summary += "注意：這段時間已經有「" + "」「".join(ce.describe(c) for c in got["conflicts"][:3]) + "」，時間重疊了。"
    # The words for the owner when this one call answers the turn (answer_ready).
    answer = summary + "要同步到 Google 日曆的話跟我說一聲。"
    # The calendar lives on this computer; the owner's phone reads Google / Outlook.
    summary += "（存在小言的行事曆；要同步到 Google 日曆或 Outlook，可以用 browser_open_prefilled 打開填好的新增頁。）"
    return results.ok(summary, {"event": event, "conflicts": got["conflicts"], "reminder": rem,
                                "answer_ready": True, "answer_text": answer},
                      executed=True, verified=any(e["id"] == event["id"] for e in ce._load()),
                      verification_evidence=["event_stored"] + (["reminder_booked"] if rem.get("id") else []))


def _reminders_between(start: datetime, stop: datetime, skip_ids: set) -> list[dict]:
    from app.routines import calendar_events as ce
    from app.routines import store

    out = []
    for r in store.list_routines():
        if r["id"] in skip_ids or not r.get("next_run_at"):
            continue
        at = datetime.fromisoformat(r["next_run_at"])
        # The routine store keeps UTC without a zone; read as local, a 15:00 reminder
        # was listed at 07:00.
        at = (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(ce._tz())
        if start <= at < stop:
            out.append({"at": at, "title": r.get("title") or r.get("instruction"),
                        "repeat": r.get("schedule_type") != "once"})
    return sorted(out, key=lambda x: x["at"])


def _list(payload: dict) -> ToolResult:
    from app.routines import calendar_events as ce

    start, stop = _range(payload)
    events = ce.between(start, stop)
    query = str(payload.get("query") or "").strip()
    if query:
        events = [e for e in events if all(w in f"{e['title']} {e.get('location', '')}" for w in query.split())]
    reminders = _reminders_between(start, stop, {e.get("reminder_id") for e in events if e.get("reminder_id")})
    span = f"{start.month}/{start.day}–{(stop - timedelta(days=1)).month}/{(stop - timedelta(days=1)).day}"
    if not events and not reminders:
        return results.ok(f"{span} 行事曆上沒有行程，也沒有排提醒。",
                          {"events": [], "reminders": [], "answer_ready": True},
                          executed=True, verified=True, verification_evidence=["calendar_read"])
    lines = [ce.describe(e) for e in events]
    rem_lines = [f"{r['at'].month}/{r['at'].day} {r['at']:%H:%M} 提醒：{r['title']}"
                 + ("（重複）" if r["repeat"] else "") for r in reminders]
    summary = (f"{span} 的行程 {len(events)} 個" + (f"、另外有 {len(reminders)} 個提醒" if reminders else "")
               + "：\n" + "\n".join(lines + rem_lines))
    # Already the answer to 「我後天有什麼行程？」: the loop may say it as it stands
    # instead of spending a second model round rephrasing it (answer_ready).
    return results.ok(summary, {"events": events, "answer_ready": True,
                                "reminders": [{**r, "at": r["at"].isoformat()} for r in reminders]},
                      executed=True, verified=True, verification_evidence=["calendar_read"])


JUST_MADE_S = 30 * 60


def _made_within(event: dict, seconds: float) -> bool:
    from app.routines import calendar_events as ce

    try:
        return (ce._now() - ce._at(str(event.get("created") or ""))).total_seconds() <= seconds
    except Exception:  # noqa: BLE001 - no creation time: not just made
        return False


def _pick_event(payload: dict):
    """(event_id, None) or (None, failure) from an id or words (+ a date)."""
    from app.routines import calendar_events as ce

    event_id = str(payload.get("event_id") or "").strip()
    if event_id:
        return event_id, None
    on_date = ""
    if payload.get("date"):
        at = ce.parse_when(str(payload["date"])).get("at")
        on_date = at.date().isoformat() if at else ""
    hits = ce.find(str(payload.get("query") or ""), on_date=on_date)
    upcoming = [h for h in hits if ce._at(h["end"] or h["start"]) >= ce._now()] or hits
    if not upcoming:
        return None, results.fail("event_not_found", "行事曆上找不到這個行程。")
    if len(upcoming) > 1:
        # 「下週一上午十點看牙醫排進行事曆」 then 「改下午兩點」: the change is to the event just
        # made, not a question between it and older look-alikes (accuracy benchmark,
        # 2026-11-09: three 「看牙醫」 on the same Monday and the owner was asked which).
        just_made = [h for h in upcoming if _made_within(h, JUST_MADE_S)]
        if just_made:
            return max(just_made, key=lambda h: str(h.get("created") or ""))["id"], None
    if len(upcoming) > 1:
        return None, results.fail("ambiguous_event", "有好幾個符合的行程，是哪一個？"
                                  + "；".join(f"{h['id']}：{ce.describe(h)}" for h in upcoming[:6]),
                                  data={"candidates": upcoming[:6]})
    return upcoming[0]["id"], None


def _update(payload: dict) -> ToolResult:
    from app.routines import calendar_events as ce

    event_id, failure = _pick_event(payload)
    if failure is not None:
        return failure
    got = ce.update(event_id, when=str(payload.get("when") or ""), end=str(payload.get("end") or ""),
                    minutes=_number(payload.get("minutes")), title=str(payload.get("title") or ""),
                    location=payload.get("location") if payload.get("location") is not None else None,
                    notes=payload.get("notes") if payload.get("notes") is not None else None,
                    remind_before=_number(payload.get("remind_before_minutes")))
    if not got.get("ok"):
        reason = got.get("reason", "time_not_understood")
        if reason == "not_found":
            return results.fail("event_not_found", "行事曆上找不到這個行程。")
        return results.fail(reason, _REASONS.get(reason.replace("end_", ""), _REASONS["time_not_understood"]))
    event = got["event"]
    summary = f"已改好：{ce.describe(got['before'])} → {ce.describe(event)}。"
    rem = got.get("reminder") or {}
    if rem.get("id"):
        at = ce._at(rem["at"])
        summary += f"提醒也跟著改到 {at.month}/{at.day} {at:%H:%M}。"
    if got["conflicts"]:
        summary += "注意：跟「" + "」「".join(ce.describe(c) for c in got["conflicts"][:3]) + "」時間重疊了。"
    stored = next((e for e in ce._load() if e["id"] == event_id), {})
    return results.ok(summary, {"event": event, "before": got["before"], "conflicts": got["conflicts"],
                                "answer_ready": True, "answer_text": summary},
                      executed=True, verified=stored.get("start") == event["start"],
                      verification_evidence=["event_rewritten"])


def _remove(payload: dict) -> ToolResult:
    from app.routines import calendar_events as ce

    event_id = str(payload.get("event_id") or "").strip()
    if not event_id:
        on_date = ""
        if payload.get("date"):
            at = ce.parse_when(str(payload["date"])).get("at")
            on_date = at.date().isoformat() if at else ""
        hits = ce.find(str(payload.get("query") or ""), on_date=on_date)
        if not hits:
            return results.fail("event_not_found", "行事曆上找不到這個行程。")
        if len(hits) > 1:
            return results.fail("ambiguous_event", "有好幾個符合的行程，要刪哪一個？"
                                + "；".join(f"{h['id']}：{ce.describe(h)}" for h in hits[:6]),
                                data={"candidates": hits[:6]})
        event_id = hits[0]["id"]
    gone = ce.remove(event_id)
    if gone is None:
        return results.fail("event_not_found", "行事曆上找不到這個行程。")
    still = any(e["id"] == event_id for e in ce._load())
    note = "，它的提醒也一起取消了" if gone.get("reminder_id") else ""
    return results.ok(f"已從行事曆刪掉：{ce.describe(gone)}{note}。",
                      {"removed": gone, "answer_ready": True,
                       "answer_text": f"已從行事曆刪掉：{ce.describe(gone)}{note}。"},
                      executed=True, verified=not still, verification_evidence=["event_gone"])


def _export(payload: dict) -> ToolResult:
    from app.files import protected_folders
    from app.files.service import _versioned
    from app.files import workspace_policy
    from app.routines import calendar_events as ce

    start, stop = _range(payload) if (payload.get("from_date") or payload.get("to_date")) else (
        ce._now() - timedelta(days=1), ce._now() + timedelta(days=3650))
    events = ce.between(start, stop)
    if not events:
        return results.fail("no_events", "這段時間行事曆上沒有行程可以匯出。")
    from app.files import known_folders

    downloads = known_folders.real("Downloads")
    downloads = downloads if downloads.is_dir() else next(
        (f for f in workspace_policy.standard_user_folders() if f.name == "Downloads"), None)
    from app import paths

    folder = (downloads / "小言作品") if downloads else paths.ARTIFACTS_PATH / "generated"
    target = protected_folders.place(_versioned(folder / "小言行事曆.ics") if folder.is_dir()
                                     else folder / "小言行事曆.ics")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(ce.to_ics(events), encoding="utf-8")
    count = target.read_text(encoding="utf-8").count("BEGIN:VEVENT")
    summary = (f"匯出 {count} 個行程到 {target.name}（存在 {target.parent}）。在 Google 日曆選「匯入」、"
               "Outlook 直接開啟、手機用郵件或雲端打開這個檔案，就能加進去。")
    return results.ok(summary, {"local_path": str(target), "mime_type": "text/calendar",
                                "artifact_type": "file", "filename": target.name, "count": count},
                      executed=True, verified=count == len(events),
                      verification_evidence=[f"vevents={count}"])


_DATE = {"type": "string", "description": "日期，例如「下週一」「10/25」「2026-10-25」"}

_SPECS = [
    ToolSpec(
        name="calendar_add_event",
        description=("把一個行程（開會、看牙醫、聚餐、活動）排進小言的行事曆：標題、開始時間、結束時間或長度、地點、"
                     "要不要提前提醒。when 用自然說法（「下週三下午三點」）或 ISO 時間；只給日期就是整天的行程。"
                     "remind_before_minutes：提前幾分鐘提醒（「前30分鐘提醒我」= 30，「前一天提醒」= 1440）。"
                     "會告訴你時間有沒有跟別的行程重疊。使用者說「排進行程／加到行事曆／記錄行程／幫我記下某天要做什麼」，"
                     "或要去哪裡、見誰、開會、看房、拜訪客戶時用這個（「到時候提醒我」= remind_before_minutes 0）；"
                     "只是提醒做一件小事（帶傘、吃藥、繳費）才用 reminder_create。"),
        parameters_schema={"type": "object", "required": ["title", "when"], "properties": {
            "title": {"type": "string", "description": "行程名稱，簡短，例如「跟王經理開會」"},
            "when": {"type": "string", "description": "開始時間"},
            "end": {"type": "string", "description": "結束時間（可選）"},
            "minutes": {"type": "number", "description": "長度（分鐘），沒給結束時間時用，預設 60"},
            "location": {"type": "string"}, "notes": {"type": "string"},
            "remind_before_minutes": {"type": "number", "description": "提前幾分鐘提醒；不提醒就不要給"}}},
        handler=_add, capability=_available,
        payload_mapper=lambda a: {k: a.get(k) for k in ("title", "when", "end", "minutes", "location",
                                                        "notes", "remind_before_minutes")},
        risk_level="low", state=STABLE, has_integration_test=True, domain="system",
        capability_category="system",
    ),
    ToolSpec(
        name="calendar_list_events",
        description=("看行事曆：某段日期內有哪些行程，連同這段時間會響的提醒一起列出。"
                     "「我下週有什麼行程」「明天要幹嘛」「這個月有哪些活動」時用；日期可用自然說法。"
                     "不給日期就列今天起兩週。"),
        parameters_schema={"type": "object", "properties": {
            "from_date": _DATE, "to_date": _DATE,
            "query": {"type": "string", "description": "只找名稱或地點有這些字的"}}},
        handler=_list, capability=_available,
        payload_mapper=lambda a: {k: a.get(k) for k in ("from_date", "to_date", "query")},
        risk_level="low", state=STABLE, has_integration_test=True, domain="system",
        capability_category="query",
    ),
    ToolSpec(
        name="calendar_update_event",
        description=("改一個已經排好的行程：時間（「改到四點」只換時間、「改到後天」只換日期，長度不變）、"
                     "結束時間或長度、名稱、地點、備註、提前提醒。提醒會跟著行程一起移動。"
                     "用 event_id，或用 query（名稱或地點裡的字）加 date 找。使用者說「改到…」「延後」「地點寫…」"
                     "「標題改成…」時用這個，不要刪掉重排。"),
        parameters_schema={"type": "object", "properties": {
            "event_id": {"type": "string"}, "query": {"type": "string"}, "date": _DATE,
            "when": {"type": "string", "description": "新的開始時間"},
            "end": {"type": "string"}, "minutes": {"type": "number"},
            "title": {"type": "string"}, "location": {"type": "string"}, "notes": {"type": "string"},
            "remind_before_minutes": {"type": "number"}}},
        handler=_update, capability=_available,
        payload_mapper=lambda a: {k: a.get(k) for k in ("event_id", "query", "date", "when", "end", "minutes",
                                                        "title", "location", "notes", "remind_before_minutes")},
        risk_level="low", state=STABLE, has_integration_test=True, domain="system",
        capability_category="system",
    ),
    ToolSpec(
        name="calendar_remove_event",
        description=("從行事曆刪掉一個行程（它的提醒也一起取消）。給 event_id，或用 query（名稱裡的字）加 date 找；"
                     "符合的有好幾個會列出來讓使用者選。會先請使用者確認。"),
        parameters_schema={"type": "object", "properties": {
            "event_id": {"type": "string"}, "query": {"type": "string"}, "date": _DATE}},
        handler=_remove, capability=_available,
        payload_mapper=lambda a: {k: a.get(k) for k in ("event_id", "query", "date")},
        risk_level="medium", state=STABLE, has_integration_test=True, domain="system",
        capability_category="system",
    ),
    ToolSpec(
        name="calendar_export",
        description=("把行事曆匯出成 .ics 檔，可以匯入 Google 日曆、Outlook、iPhone／Android 行事曆。"
                     "不給日期就匯出今天以後全部的行程。"),
        parameters_schema={"type": "object", "properties": {"from_date": _DATE, "to_date": _DATE}},
        handler=_export, capability=_available,
        payload_mapper=lambda a: {k: a.get(k) for k in ("from_date", "to_date")},
        risk_level="low", state=STABLE, has_integration_test=True, domain="files",
        capability_category="file",
    ),
]

for _spec in _SPECS:
    register(_spec)
