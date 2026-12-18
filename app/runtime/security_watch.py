"""The security butler's own rounds, run by the scheduler tick.

Owner, 2026-11-03 (「1-5都做」, item 4): 小言 says when Windows' antivirus is off, and keeps
a weekly quick scan going without being asked. Once a day the protection is read
(app/system/defender.py); when nothing protects the computer the owner is told, once that
day. When the last scan is a week old, a quick scan starts in the afternoon or evening
while the owner is not running a task of their own; it reports aloud only if it finds
something - a clean result is a quiet notice.

Owner, 2026-11-13 (「防毒問題是否會自動更新跟檢測」): Windows fetches its own virus database
about once a day and its real-time protection does the catching; what 小言 adds is the day
that did not happen. A database two days old is fetched by 小言 (and before every weekly
scan), a threat Defender caught since the last look is told, and an antivirus of another
maker that is registered but not running - a trial that ran out keeps Defender switched
off - is said for what it is: nothing protects the computer.

The clock (review before 0.1.94): the scheduler hands over a UTC time, and the hours and
the day were read from it as they came - 「the afternoon and evening」 was 20:00 to 06:00
in Taiwan, the day began at 08:00, and a computer used only in office hours was never
scanned. Everything here is read in the computer's own time.
"""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Optional

from app.logging_setup import get_logger

logger = get_logger("app.runtime.security_watch")

CHECK_KEY = "security_watch_day"
SCAN_KEY = "security_autoscan_day"
SCAN_AFTER_DAYS = 7
SCAN_HOURS = range(12, 22)
# Windows fetches a new database about once a day; two days old means it did not.
SIGNATURES_OLD_DAYS = 2
# The newest detection already told: its time as Defender wrote it, then what was told of
# that minute (tab-separated), so a second one in the same minute is still new.
THREAT_KEY = "security_watch_threat_seen"
THREATS_LOOK_BACK_DAYS = 3
# Defender's state could not be read (another antivirus has Defender off, or a slow
# PowerShell timed out): the day was never marked looked-at, so every scheduler tick
# (60 s) started two more PowerShell queries of up to 25 s each - on another
# computer's log, all evening. A failed look waits this long before the next.
FAILED_KEY = "security_watch_failed_at"
RETRY_AFTER_FAILED_S = 4 * 3600
# 「Nothing protects this computer」 is said aloud, so it is not said on one look. The
# day's first look is often seconds after logon, when an antivirus has not yet reported
# itself running and Defender has not finished starting; one slow PowerShell reads the
# same. The first sighting only notes the time; a second look ten minutes later that
# still finds nothing protecting is the one that speaks.
DOUBT_KEY = "security_watch_doubt_at"
RECHECK_AFTER_S = 300
# The look speaks, so it waits for the day: on a computer left on, the day's look fell on
# the first tick after midnight and 「即時保護沒有開」 was said aloud at ten past twelve.
LOOK_FROM_HOUR = 8
# Another antivirus's database flag can stay 「out of date」 for weeks: a quiet notice a week.
STALE_TOLD_KEY = "security_watch_other_stale_told"
STALE_REPEAT_DAYS = 7

_LOCK = threading.Lock()


def _setting(key: str) -> str:
    try:
        from app.db import database

        return str(database.get_setting(key, "") or "")
    except Exception:  # noqa: BLE001
        return ""


def _remember(key: str, value: str) -> None:
    try:
        from app.db import database

        database.set_setting(key, value)
    except Exception:  # noqa: BLE001
        pass


def _tell(title: str, body: str, *, aloud: bool) -> None:
    try:
        from app.runtime import notifications

        # What is said aloud is an alert: with voice replies off and the panel closed a
        # 「security」 notice was only written into a panel nobody was looking at.
        notifications.add("alert" if aloud else "security", title, body)
    except Exception:  # noqa: BLE001
        pass
    if not aloud:
        return
    try:
        from app.orb import voice_out
        from app.voice import runtime as voice_runtime

        if voice_runtime.server_may_speak():
            voice_runtime.wait_until_owner_is_quiet()
            voice_out.speak(body, after_current=True)
    except Exception:  # noqa: BLE001 - the notice stands even when nothing speaks
        pass


def _local(now: datetime) -> datetime:
    """The scheduler's clock is UTC; hours and days here are the computer's own."""
    return now.astimezone() if now.tzinfo is not None else now


def _age(key: str, now: datetime) -> Optional[float]:
    """Seconds since the moment kept under `key`, None when nothing is kept."""
    try:
        then = float(_setting(key) or 0)
    except ValueError:
        return None
    return now.timestamp() - then if then else None


def _seen_earlier_today(now: datetime) -> bool:
    """Was 「nothing protects」 already seen once today, at least RECHECK_AFTER_S ago? (A
    sighting from another day starts over: that look was another logon. An upper bound of
    three hours meant a computer used a few minutes at a time was never told.)"""
    age = _age(DOUBT_KEY, now)
    if age is None or age < RECHECK_AFTER_S:
        return False
    try:
        then = datetime.fromtimestamp(now.timestamp() - age)
    except (OverflowError, OSError, ValueError):
        return False
    return then.strftime("%Y-%m-%d") == now.replace(tzinfo=None).strftime("%Y-%m-%d")


def _failed_recently(now: datetime) -> bool:
    age = _age(FAILED_KEY, now)
    return age is not None and age < RETRY_AFTER_FAILED_S


def _looking_again_soon(now: datetime) -> bool:
    age = _age(DOUBT_KEY, now)
    return age is not None and 0 <= age < RECHECK_AFTER_S


def due(now: datetime) -> bool:
    now = _local(now)
    if _failed_recently(now) or _looking_again_soon(now):
        return False
    today = now.strftime("%Y-%m-%d")
    return ((now.hour >= LOOK_FROM_HOUR and _setting(CHECK_KEY) != today)
            or (now.hour in SCAN_HOURS and _setting(SCAN_KEY) != today))


def run(now: datetime, owner_busy) -> dict:
    """One round: the daily look, and the weekly scan when it is due. Never raises.

    Whether to scan is DECIDED once a day. It was asked again at every tick of the
    afternoon and evening - the day was only marked when a scan started, so on the six
    days of seven with nothing to scan each of 600 ticks read Defender's state again
    (two PowerShell processes, 1.4 s here): about 1,200 a day on every computer."""
    from app.system import defender

    if not defender.available() or not _LOCK.acquire(blocking=False):
        return {"ran": False}
    try:
        now = _local(now)
        today = now.strftime("%Y-%m-%d")
        look = now.hour >= LOOK_FROM_HOUR and _setting(CHECK_KEY) != today
        decide_scan = now.hour in SCAN_HOURS and _setting(SCAN_KEY) != today
        if not look and not decide_scan:
            return {"ran": False}
        if _looking_again_soon(now):
            return {"ran": False, "waiting": "second_look"}
        if not look and owner_busy():
            return {"ran": False, "waiting": "owner_busy"}     # nothing is read while waiting
        st = defender.status()
        out: dict = {"ran": True}
        if not st.get("ok") and not st.get("others"):
            _remember(FAILED_KEY, str(int(now.timestamp())))
            out["unreadable"] = True
            return out
        rests = defender.defender_rests(st)
        if look:
            if defender.unprotected(st) and not _seen_earlier_today(now):
                _remember(DOUBT_KEY, str(int(now.timestamp())))
                out["doubt"] = True
                return out                                     # said only if it is still so in five minutes
            _remember(CHECK_KEY, today)
            out.update(_daily_look(st, rests, today))
            if _setting(DOUBT_KEY):
                _remember(DOUBT_KEY, "")
        if decide_scan:
            scan_days = st.get("scan_days")
            if (not st.get("ok") or rests or st.get("enabled") is False
                    or (scan_days is not None and scan_days < SCAN_AFTER_DAYS)):
                # Not due, not Defender's to scan (another antivirus runs its own), or
                # Defender is switched off and cannot scan: that is today's answer.
                _remember(SCAN_KEY, today)
            elif not owner_busy():
                _remember(SCAN_KEY, today)
                if st.get("signature_days") and "signatures" not in out:
                    defender.update_signatures()               # scan with today's database
                got = defender.start_scan("quick", on_done=_scan_report)
                if isinstance(got, dict) and got.get("ok") is False:
                    out["scan"] = "refused"
                    logger.info("weekly quick scan was not started: %s", got.get("reason"))
                else:
                    out["scan"] = "started"
                    logger.info("weekly quick scan started (last scan %s days ago)", scan_days)
        return out
    except Exception as exc:  # noqa: BLE001 - never stops the scheduler
        logger.info("security watch skipped: %s", type(exc).__name__)
        return {"ran": False}
    finally:
        _LOCK.release()


def _daily_look(st: dict, rests: bool, today: str) -> dict:
    """What the day's look says: nothing protects the computer; the virus database did not
    update by itself; Defender caught something since the last look."""
    from app.system import defender

    why = defender.unprotected(st)
    if why and st.get("others"):
        title = "現在沒有防毒在保護這台電腦" if st.get("ok") else "現在可能沒有防毒在保護這台電腦"
        _tell(title,
              f"提醒你：{why}。把它重新啟用或移除都可以，移除之後 Windows 自己的防毒會接手；"
              "要我幫你看就說「幫我做安全檢查」。", aloud=True)
        return {"warned": "unprotected"}
    if why:
        _tell("Windows 防毒的即時保護沒有開",
              "提醒你：Windows 防毒的即時保護現在是關的，電腦比較沒有保護。"
              "可以到「Windows 安全性」把它打開，或跟我說「幫我看防毒狀態」。", aloud=True)
        return {"warned": "realtime_off"}
    if rests or not st.get("ok"):
        if st.get("others_stale") and _stale_may_be_told(today):
            _remember(STALE_TOLD_KEY, today)
            names = "、".join(st["others_stale"])
            _tell(f"「{names}」的病毒資料庫過期了", f"「{names}」的病毒資料庫過期了，打開它更新一下。", aloud=False)
            return {"warned": "other_stale"}
        return {}
    out: dict = {}
    days = st.get("signature_days")
    if st.get("enabled") and days is not None and days >= SIGNATURES_OLD_DAYS:
        got = defender.update_signatures()
        fresh = defender.status() if got.get("ok") else {}
        left = fresh.get("signature_days") if fresh.get("ok") else days
        updated = left is not None and left < SIGNATURES_OLD_DAYS
        out["signatures"] = "updated" if updated else "stale"
        logger.info("virus database was %s days old: %s", days, out["signatures"])
        if not updated and (left or 0) > 3:
            _tell("病毒資料庫沒辦法更新",
                  f"提醒你：Windows 防毒的病毒資料庫已經 {left} 天沒更新，我剛剛試著幫你更新但沒有成功。"
                  "檢查一下網路，或到「Windows 安全性」的「病毒與威脅防護」按「檢查更新」。", aloud=True)
    out.update(_new_detections())
    return out


def _stale_may_be_told(today: str) -> bool:
    told = _setting(STALE_TOLD_KEY)
    try:
        gap = (datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(told, "%Y-%m-%d")).days
    except ValueError:
        return True
    return not 0 <= gap < STALE_REPEAT_DAYS


def _which(threat: dict) -> str:
    files = threat.get("files") or [""]
    return f"{threat.get('name')}|{files[0]}".replace("\t", " ")


def _new_detections(found_by_scan: bool = False) -> dict:
    """What Defender's own protection caught since the last look, told once. Windows shows
    its own toast at the moment; a day later nobody remembers what it said.

    The weekly scan's report comes through here too: it used to mark 「everything up to
    now」 as told, and a detection Defender had NOT managed to deal with that afternoon
    was never said."""
    from app.system import defender

    kept = _setting(THREAT_KEY)
    seen_when, _, told = kept.partition("\t")
    seen = set(told.split("\t")) if told else None             # None: an older note, the time alone
    try:
        found = [t for t in defender.threats(days=THREATS_LOOK_BACK_DAYS)
                 if t.get("when") and not t.get("in_backup")]
    except Exception as exc:  # noqa: BLE001 - the look goes on without the history
        logger.info("threat history skipped: %s", type(exc).__name__)
        return {}
    new = [t for t in found
           if t["when"] > seen_when or (t["when"] == seen_when and seen is not None and _which(t) not in seen)]
    if not new:
        return {"history": len(found)} if found_by_scan else {}
    newest = max(t["when"] for t in found)
    at_newest = sorted({_which(t) for t in found if t["when"] == newest})
    if newest == seen_when and seen:
        at_newest = sorted(set(at_newest) | seen)
    _remember(THREAT_KEY, "\t".join([newest] + at_newest))

    def names(items: list[dict]) -> str:
        return "、".join(list(dict.fromkeys(t["name"] for t in items))[:3])

    left_open = [t for t in new if not t.get("handled") and not t.get("allowed")]
    caught = [t for t in new if t.get("handled") and not t.get("allowed")]
    if left_open:
        also = f"另外攔下的「{names(caught)}」已經處理好了。" if caught else ""
        _tell("Windows 防毒抓到威脅，但沒有處理完",
              f"提醒你：Windows 防毒抓到「{names(left_open)}」，但沒有處理成功。{also}到「Windows 安全性」的"
              "「病毒與威脅防護」看一下，或跟我說「最近抓到什麼病毒」。", aloud=True)
    elif caught and found_by_scan:
        _tell(f"每週掃毒發現 {len(caught)} 個威脅",
              f"每週自動掃毒做完了：Windows 防毒這幾天攔下「{names(caught)}」，已經處理好了。"
              "跟我說「最近抓到什麼病毒」可以看是哪些檔案。", aloud=True)
    elif caught:
        _tell(f"Windows 防毒攔下 {len(caught)} 個威脅",
              f"Windows 防毒這幾天攔下「{names(caught)}」，已經處理好了。"
              "跟我說「最近抓到什麼病毒」可以看是哪些檔案。", aloud=False)
    # What the owner allowed themself is neither an alarm nor something 「攔下」.
    return {"caught": len(caught), "open": len(left_open), "told": bool(left_open or caught),
            "history": len(found)}


def _scan_report(job: dict) -> None:
    r = job.get("result") or {}
    if not r.get("ok"):
        logger.info("weekly quick scan did not finish: %s", r.get("reason"))
        return
    if r.get("threats"):
        got = _new_detections(found_by_scan=True)
        if got.get("told"):
            return
        if got.get("history"):
            # The history is there and holds nothing new: what the scan counted was told
            # before, or is what the owner allowed. Not 「發現威脅…已經隔離」 aloud again.
            _tell("每週掃毒完成", "每週自動掃毒完成；這次回報的項目先前已經告訴過你，或是你自己放行的。", aloud=False)
            return
        _tell(f"每週掃毒發現 {r['threats']} 個威脅",                # the history could not say which
              f"每週自動掃毒發現 {r['threats']} 個威脅，Windows 防毒已經隔離。"
              "跟我說「最近抓到什麼病毒」可以看是哪些檔案。", aloud=True)
    else:
        _tell("每週掃毒完成", "每週自動掃毒完成，沒有發現病毒。", aloud=False)
