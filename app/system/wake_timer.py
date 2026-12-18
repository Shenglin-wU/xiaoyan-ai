"""Wake the computer from sleep when 小言 has work booked (owner, 2026-11-06: Grok Bot keeps
working with the laptop closed).

小言 runs on the owner's own computer, so a computer that is OFF does nothing - that is
said plainly. A SLEEPING computer can be woken: one Windows scheduled task of the owner's
own (no admin), set to the next booked routine / helper time minus two minutes, with
「wake the computer to run this task」 on. Its action is 小言's own launcher, which starts
小言 if it is not running and does nothing if it is. Off unless the owner turned it on
(setting `wake_for_routines`, asked first); turning it off deletes the task.

Windows must allow wake timers (power option 「允許喚醒計時器」); it is read here, never
changed - a power plan is the owner's.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TASK = "XiaoyanWakeForWork"
SETTING = "wake_for_routines"
_LAST = "wake_for_routines_at"
LEAD = timedelta(minutes=2)
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_TZ = timezone(timedelta(hours=8))


def _setting(key: str, default: Any = None) -> Any:
    from app.db import database

    return database.get_setting(key, default)


def _set(key: str, value: Any) -> None:
    from app.db import database

    database.set_setting(key, value)


def enabled() -> bool:
    return bool(_setting(SETTING, False))


def next_work(now: datetime | None = None) -> datetime | None:
    """The next booked routine (helpers included), as an aware UTC time."""
    from app.routines import store

    now = now or datetime.now(timezone.utc)
    best = None
    for r in store.list_routines():
        raw = r.get("next_run_at")
        if not raw:
            continue
        at = datetime.fromisoformat(raw)
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)   # stored as UTC without a zone
        if at > now and (best is None or at < best):
            best = at
    return best


def task_xml(wake_at_local: datetime, command: str) -> str:
    exe, _, args = command.partition('" ')
    exe = exe.strip('"')
    args = args.strip()
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")  # noqa: E731
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>小言 AI：排好的工作時間快到時把電腦從睡眠叫醒</Description></RegistrationInfo>
  <Triggers><TimeTrigger><StartBoundary>{wake_at_local.strftime('%Y-%m-%dT%H:%M:%S')}</StartBoundary><Enabled>true</Enabled></TimeTrigger></Triggers>
  <Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <WakeToRun>true</WakeToRun>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author"><Exec><Command>{esc(exe)}</Command><Arguments>{esc(args)}</Arguments></Exec></Actions>
</Task>
"""


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, encoding="mbcs" if sys.platform == "win32" else "utf-8",
                          errors="replace", timeout=20, creationflags=_NO_WINDOW)


def set_wake(at_utc: datetime) -> dict[str, Any]:
    """Point the one wake task at `at_utc` minus the lead. {ok, at} or {ok: False, why}."""
    if sys.platform != "win32":
        return {"ok": False, "why": "unsupported_os"}
    from app.runtime import service_manager

    local = (at_utc - LEAD).astimezone(_TZ).replace(tzinfo=None)
    xml = task_xml(local, service_manager._supervisor_launch_cmd())
    fd, name = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    try:
        Path(name).write_text(xml, encoding="utf-16")
        r = _run(["schtasks", "/create", "/tn", TASK, "/xml", name, "/f"])
    finally:
        Path(name).unlink(missing_ok=True)
    if r.returncode != 0:
        return {"ok": False, "why": (r.stderr or r.stdout or "").strip()[:200]}
    _set(_LAST, at_utc.isoformat())
    return {"ok": True, "at": local.strftime("%Y-%m-%d %H:%M")}


def clear() -> bool:
    if sys.platform != "win32":
        return True
    _set(_LAST, "")
    r = _run(["schtasks", "/delete", "/tn", TASK, "/f"])
    return r.returncode == 0 or not exists()


def exists() -> bool:
    if sys.platform != "win32":
        return False
    return _run(["schtasks", "/query", "/tn", TASK]).returncode == 0


def keep_up_to_date(now: datetime | None = None) -> dict[str, Any] | None:
    """From the scheduler tick: when on, aim the task at the next booked work (only
    touching Windows when that time changed)."""
    if not enabled():
        return None
    nxt = next_work(now)
    if nxt is None:
        if _setting(_LAST, ""):
            clear()
        return None
    if _setting(_LAST, "") == nxt.isoformat():
        return None
    return set_wake(nxt)


_INDEX_RE = re.compile(r"0x([0-9a-fA-F]{8})")


def wake_timers_allowed() -> dict[str, str]:
    """{ac, dc}: "on" / "off" / "important_only" / "unknown" - Windows' 「允許喚醒計時器」."""
    if sys.platform != "win32":
        return {"ac": "unknown", "dc": "unknown"}
    try:
        r = _run(["powercfg", "/q", "SCHEME_CURRENT", "238c9fa8-0aad-41ed-83f4-97be242c8f20",
                  "bd3b718a-0680-4d9d-8ab2-e1d2b4ac806d"])
    except Exception:  # noqa: BLE001 - unreadable is unknown
        return {"ac": "unknown", "dc": "unknown"}
    found = _INDEX_RE.findall(r.stdout or "")
    word = {0: "off", 1: "on", 2: "important_only"}
    if len(found) < 2:
        return {"ac": "unknown", "dc": "unknown"}
    return {"ac": word.get(int(found[-2], 16), "unknown"), "dc": word.get(int(found[-1], 16), "unknown")}


def status_text() -> str:
    allowed = wake_timers_allowed()
    lines = []
    if enabled():
        at = _setting(_LAST, "")
        when = (datetime.fromisoformat(at) - LEAD).astimezone(_TZ).strftime("%m/%d %H:%M") if at else ""
        lines.append(f"已開啟：電腦睡眠時，排好的工作快到時會被叫醒" + (f"（下一次 {when}）" if when else "（目前沒有排好的工作）"))
    else:
        lines.append("目前沒開：電腦睡眠時排好的工作要等你叫醒電腦才會做")
    if allowed["ac"] == "off" or allowed["dc"] == "off":
        where = "插電時" if allowed["ac"] == "off" else "用電池時"
        lines.append(f"Windows 的「允許喚醒計時器」{where}是停用的，要在 控制台 → 電源選項 → 變更進階電源設定 → 睡眠 裡打開")
    lines.append("電腦完全關機時沒辦法叫醒，小言要等開機才會做")
    return "；".join(lines) + "。"
