"""Named helpers (小幫手): a standing job with a name and a duty, like Grok Bot's teammates
(owner, 2026-11-06: 「小言可以做到 Grok Bot 能做到的事」).

A helper is the owner's own words about a job that comes back - 「信箱管家：每天早上
八點把 Gmail 的廣告信封存、未讀的重要信整理給我」 - kept with:
  - when it works (one or more routines on the ONE scheduler, titled 小幫手「名字」),
  - what it did before (its last runs, read to it each time so it carries on instead of
    starting over),
  - who it hands over to when it is done (another helper, run right after, told what
    the first one found).
It runs through the one agent path like any routine; nothing here acts by itself.
Kept in DATA_ROOT/helpers/helpers.json, written atomically.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TITLE_RE = re.compile(r"^小幫手「(.{1,20})」")
MAX_NOTES = 10
_LOCK = threading.Lock()
_NAME_RE = re.compile(r"^[^\n「」]{1,20}$")


def _file() -> Path:
    from app import paths

    folder = paths.DATA_ROOT / "helpers"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "helpers.json"


def _load() -> dict[str, dict[str, Any]]:
    path = _file()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - a damaged file is no helpers, never a crash
        return {}
    return data if isinstance(data, dict) else {}


def _save(data: dict[str, dict[str, Any]]) -> None:
    from app.files import atomic

    atomic.write_text(_file(), json.dumps(data, ensure_ascii=False, indent=1))


def title_for(name: str) -> str:
    return f"小幫手「{name}」"


def clean_name(name: str) -> str:
    return " ".join(str(name or "").replace("「", "").replace("」", "").split())[:20]


def get(name: str) -> dict[str, Any] | None:
    return _load().get(clean_name(name))


def all_helpers() -> list[dict[str, Any]]:
    return list(_load().values())


def _when_text(schedule: dict[str, Any]) -> str:
    times = "、".join(schedule.get("times") or ["09:00"])
    every = schedule.get("every") or "day"
    if every == "week":
        return f"每週{'一二三四五六日'[int(schedule.get('weekday') or 0) % 7]} {times}"
    if every == "month":
        return f"每月 {int(schedule.get('day') or 1)} 號 {times}"
    if every == "weekday":
        return f"週一到週五 {times}"
    return f"每天 {times}"


def describe(helper: dict[str, Any]) -> str:
    hand = f"，做完交給「{helper['handoff_to']}」" if helper.get("handoff_to") else ""
    return f"小幫手「{helper['name']}」：{_when_text(helper.get('schedule') or {})}，{helper['duty']}{hand}"


def _times(raw: Any) -> list[str]:
    out = []
    for t in (raw if isinstance(raw, list) else [raw]):
        m = re.match(r"^\s*(\d{1,2})[:：](\d{2})\s*$", str(t or ""))
        if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
            out.append(f"{int(m.group(1)):02d}:{m.group(2)}")
    return sorted(set(out))[:6]


def create(name: str, duty: str, schedule: dict[str, Any] | None = None, *,
           handoff_to: str = "") -> dict[str, Any]:
    """Make (or replace) a helper and book its working hours. {ok, helper} or {ok: False, why}."""
    from app.routines import store

    name = clean_name(name)
    duty = " ".join(str(duty or "").split())[:600]
    if not _NAME_RE.match(name or ""):
        return {"ok": False, "why": "小幫手要有名字（20 字內）。"}
    if len(duty) < 4:
        return {"ok": False, "why": "要交代它做什麼（它的職責）。"}
    schedule = dict(schedule or {})
    every = str(schedule.get("every") or "day")
    if every not in ("day", "weekday", "week", "month"):
        return {"ok": False, "why": "上工時間可以是每天、週一到週五、每週某天或每月某天。"}
    times = _times(schedule.get("times") or schedule.get("time") or "09:00")
    if not times:
        return {"ok": False, "why": "上工時間要像 08:30 這樣寫。"}
    handoff = clean_name(handoff_to)
    if handoff == name:
        handoff = ""
    remove(name, keep_notes=True)                       # replacing one keeps what it did
    notes = (_load().get(name) or {}).get("notes") or []
    title, instruction = title_for(name), f"{title_for(name)}上工：{duty}"
    routine_ids: list[int] = []
    for t in times:
        if every == "week":
            r = store.create_weekly(weekday=int(schedule.get("weekday") or 0) % 7, title=title,
                                    instruction=instruction, time_local=t)
            routine_ids.append(int(r["id"]))
        elif every == "month":
            r = store.create_monthly(day_of_month=int(schedule.get("day") or 1), title=title,
                                     instruction=instruction, time_local=t)
            routine_ids.append(int(r["id"]))
        elif every == "weekday":
            for wd in range(5):
                r = store.create_weekly(weekday=wd, title=title, instruction=instruction, time_local=t)
                routine_ids.append(int(r["id"]))
        else:
            r = store.create_daily(title=title, instruction=instruction, time_local=t)
            routine_ids.append(int(r["id"]))
    helper = {"name": name, "duty": duty, "schedule": {**schedule, "every": every, "times": times},
              "handoff_to": handoff, "routine_ids": routine_ids, "notes": notes,
              "created_at": time.time(), "pending_handoff": ""}
    with _LOCK:
        data = _load()
        data[name] = helper
        _save(data)
    return {"ok": True, "helper": helper}


def remove(name: str, *, keep_notes: bool = False) -> bool:
    from app.routines import store

    name = clean_name(name)
    with _LOCK:
        data = _load()
        helper = data.get(name)
        if not helper:
            return False
        # Its working hours, and a 「work now」 still waiting (booked once, same title).
        rids = set(int(r) for r in helper.get("routine_ids") or [])
        rids |= {int(r["id"]) for r in store.list_routines() if r.get("title") == title_for(name)}
        for rid in rids:
            try:
                store.disable(rid)
            except Exception:  # noqa: BLE001 - a routine already gone is gone
                pass
        if keep_notes:
            data[name] = {**helper, "routine_ids": []}
        else:
            data.pop(name, None)
        _save(data)
    return True


def for_routine(routine: dict[str, Any]) -> dict[str, Any] | None:
    """The helper a due routine belongs to (by its title), if any."""
    m = TITLE_RE.match(str(routine.get("title") or ""))
    return get(m.group(1)) if m else None


def _ago(at: float) -> str:
    when = datetime.fromtimestamp(at, tz=timezone(timedelta(hours=8)))
    return when.strftime("%m/%d %H:%M")


def brief(helper: dict[str, Any]) -> str:
    """What the helper is told each time it starts work."""
    lines = [f"你現在是使用者的小幫手「{helper['name']}」，這是排好的上工時間。",
             f"你的職責（使用者交代的）：{helper['duty']}"]
    notes = helper.get("notes") or []
    if notes:
        lines.append("你之前上工的紀錄（舊到新）：")
        lines += [f"- {_ago(n['at'])} {'做完' if n.get('done') else '沒做完'}：{n.get('summary', '')}"
                  for n in notes[-5:]]
        lines.append("接著上次的進度做，已經做過的不要重做。")
    if helper.get("pending_handoff"):
        lines.append(f"交棒：{helper['pending_handoff']}")
    lines.append("職責裡寫明的事就照做，不用再問；職責以外的刪除、付款、寄信給別人、發文，先停下來問。"
                 "做完用兩三句回報做了什麼、結果如何、有沒有要使用者決定的事。")
    return "\n".join(lines)


def after_run(helper: dict[str, Any], *, done: bool, summary: str) -> str:
    """Note the run and, when it finished and hands over, book the next helper now.
    Returns the name handed to ("" when none)."""
    name = helper["name"]
    with _LOCK:
        data = _load()
        h = data.get(name)
        if not h:
            return ""
        h["notes"] = (h.get("notes") or [])[-(MAX_NOTES - 1):] + [
            {"at": time.time(), "done": bool(done), "summary": str(summary or "")[:240]}]
        # Who already worked on this hand-over chain: 甲 → 乙 → 甲 → … booked a run of
        # the other every 5 s, a full turn each, all day (review, 2026-11-07). A chain
        # stops at the helper it would come back to.
        chain = list(h.get("handoff_chain") or []) if h.get("pending_handoff") else []
        chain.append(name)
        h["pending_handoff"] = ""
        h["handoff_chain"] = []
        nxt = data.get(h.get("handoff_to") or "")
        if nxt is not None and nxt.get("name") in chain:
            nxt = None
        if done and nxt:
            nxt["pending_handoff"] = f"「{name}」剛做完，它說：{str(summary or '')[:240]}"
            nxt["handoff_chain"] = chain
        _save(data)
    if done and nxt:
        run_now(nxt["name"])
        return nxt["name"]
    return ""


def run_now(name: str) -> bool:
    """Put the helper to work at the next scheduler tick (after the owner's own task)."""
    from app.routines import store

    helper = get(name)
    if not helper:
        return False
    store.create_once(title=title_for(helper["name"]), instruction=f"{title_for(helper['name'])}上工：{helper['duty']}",
                      run_at=datetime.now(timezone.utc) + timedelta(seconds=5))
    return True
