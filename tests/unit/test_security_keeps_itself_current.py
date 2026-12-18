"""Owner, 2026-11-13: 「防毒問題是否會自動更新跟檢測」.

Windows fetches its own virus database and catches things by itself; the security butler
adds the day that did not happen - and until now it (1) read Defender's state again at
every scheduler tick of every afternoon, about 1,200 PowerShell processes a day, (2) never
fetched a database that had gone old, (3) called Defender being off 「normal」 whenever
another antivirus was registered, running or not, and (4) never said what Defender caught.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.runtime import security_watch
from app.system import defender

OK = {"ok": True, "realtime": True, "enabled": True, "signatures": "2026-11-13 04:31", "signature_days": 0,
      "last_scan": "2026-11-10 20:02", "scan_days": 3, "others": [], "others_on": [], "others_stale": []}


@pytest.fixture
def watch(monkeypatch):
    """The round with nothing real behind it: settings in a dict, what was told in a list."""
    w = {"kept": {}, "told": [], "status_reads": 0, "updates": 0, "scans": [], "status": dict(OK),
         "after_update": None, "threats": []}

    def status():
        w["status_reads"] += 1
        return dict(w["status"])

    def update(*_a, **_k):
        w["updates"] += 1
        if w["after_update"] is not None:
            w["status"] = dict(w["after_update"])
        return {"ok": w["after_update"] is not None}

    monkeypatch.setattr(security_watch, "_setting", lambda k: w["kept"].get(k, ""))
    monkeypatch.setattr(security_watch, "_remember", lambda k, v: w["kept"].__setitem__(k, v))
    monkeypatch.setattr(security_watch, "_tell", lambda title, body, aloud: w["told"].append((title, body, aloud)))
    monkeypatch.setattr(defender, "available", lambda: True)
    monkeypatch.setattr(defender, "status", status)
    monkeypatch.setattr(defender, "update_signatures", update)
    monkeypatch.setattr(defender, "threats", lambda days=90: list(w["threats"]))
    monkeypatch.setattr(defender, "start_scan",
                        lambda kind, path="", on_done=None: w["scans"].append(kind) or {"ok": True})
    return w


def _a_day_of_ticks(busy=lambda minute: False):
    start = datetime(2026, 11, 13, 0, 0)
    for minute in range(24 * 60):
        now = start + timedelta(minutes=minute)
        if security_watch.due(now):
            security_watch.run(now, lambda m=minute: busy(m))


def test_a_day_with_nothing_to_scan_reads_defender_twice_not_six_hundred_times(watch):
    _a_day_of_ticks()
    assert watch["status_reads"] == 2              # the morning look, and the scan decision at noon
    assert not watch["scans"] and not watch["told"]


def test_while_the_owner_works_nothing_is_read_and_the_scan_starts_when_they_are_done(watch):
    watch["status"]["scan_days"] = 9
    _a_day_of_ticks(busy=lambda minute: minute < 15 * 60)          # busy until three in the afternoon
    assert watch["scans"] == ["quick"]
    assert watch["status_reads"] == 2              # the look, then once at 15:00 - not every minute from noon


def test_an_old_virus_database_is_fetched_and_nothing_is_said_when_that_works(watch):
    watch["status"].update(signature_days=3, signatures="2026-11-10 04:00")
    watch["after_update"] = dict(OK)
    out = security_watch.run(datetime(2026, 11, 13, 9, 0), lambda: False)
    assert watch["updates"] == 1 and out["signatures"] == "updated" and not watch["told"]


def test_a_database_that_will_not_update_is_said(watch):
    watch["status"].update(signature_days=6, signatures="2026-11-07 04:00")
    out = security_watch.run(datetime(2026, 11, 13, 9, 0), lambda: False)
    assert watch["updates"] == 1 and out["signatures"] == "stale"
    title, body, aloud = watch["told"][0]
    assert "沒辦法更新" in title and "6 天" in body and aloud is True
    security_watch.run(datetime(2026, 11, 13, 9, 1), lambda: False)
    assert watch["updates"] == 1 and len(watch["told"]) == 1       # once that day


def test_a_database_updated_yesterday_is_left_to_windows(watch):
    watch["status"]["signature_days"] = 1
    security_watch.run(datetime(2026, 11, 13, 9, 0), lambda: False)
    assert watch["updates"] == 0


def test_the_weekly_scan_uses_todays_database(watch):
    watch["status"].update(signature_days=1, scan_days=8)
    watch["kept"][security_watch.CHECK_KEY] = "2026-11-13"
    security_watch.run(datetime(2026, 11, 13, 14, 0), lambda: False)
    assert watch["updates"] == 1 and watch["scans"] == ["quick"]


def test_what_windows_says_of_another_antivirus_is_read():
    got = defender._other_products([{"name": "Windows Defender", "state": 0x061100},
                                    {"name": "McAfee", "state": 0x040000},
                                    {"name": "Avast Antivirus", "state": 0x041010},
                                    {"name": "Norton", "state": 0x051000}])
    assert got == [{"name": "McAfee", "on": False, "current": True},
                   {"name": "Avast Antivirus", "on": True, "current": False},
                   {"name": "Norton", "on": True, "current": True}]
    assert defender._other_products({"name": "Avira", "state": 266240}) == [
        {"name": "Avira", "on": True, "current": True}]
    assert defender._other_products(["ESET"]) == [{"name": "ESET", "on": None, "current": None}]


def test_an_expired_product_is_not_running_and_bitdefender_is_not_defender():
    """Review before 0.1.94. The state is the whole 0xF000 nibble: 0x3000 (expired) has the
    0x1000 bit set and read as 「on」 - the very case this was written for. And 「defender」
    inside the name took Bitdefender out of the list as if it were Windows' own."""
    got = defender._other_products([
        {"name": "McAfee", "state": 0x043000},                       # expired
        {"name": "Norton", "state": 0x063010},                       # expired, old database
        {"name": "ESET", "state": 0x042000},                         # snoozed: the owner's own pause
        {"name": "Bitdefender Antivirus", "state": 0x041000},
        {"name": "Microsoft Defender 防毒軟體", "state": 0x061100},
        {"name": "Something Else", "state": 0x061100, "guid": "{D68DDC3A-831F-4FAE-9E44-DA132C1ACF46}"}])
    assert [(p["name"], p["on"]) for p in got] == [
        ("McAfee", False), ("Norton", False), ("ESET", None), ("Bitdefender Antivirus", True)]
    for state, on in ((397568, True), (393472, False), (266240, True), (262144, False), (397312, True)):
        assert defender._other_products([{"name": "X", "state": state}])[0]["on"] is on


def test_defender_working_beside_a_leftover_registration_is_still_looked_after(watch):
    """An antivirus removed badly stays registered as 「on」 for ever. Defender, fully on,
    was then left without its database fetch, its weekly scan and its detections."""
    watch["status"].update(others=["Old AV"], others_on=["Old AV"], signature_days=6, scan_days=20)
    watch["after_update"] = {**OK, "others": ["Old AV"], "others_on": ["Old AV"], "scan_days": 20}
    watch["threats"] = [_threat("2026-11-12 21:10", handled=False, status="隔離失敗")]
    assert not defender.defender_rests(watch["status"])
    security_watch.run(datetime(2026, 11, 13, 14, 0), lambda: False)
    assert watch["updates"] == 1 and watch["scans"] == ["quick"]
    assert any("沒有處理成功" in body for _t, body, _a in watch["told"])


def test_the_scheduler_s_clock_is_utc_and_the_hours_are_the_computer_s_own(watch, monkeypatch):
    """`proactive.tick` hands over UTC. 「12:00 to 22:00」 read from it was 20:00 to 06:00 in
    Taiwan and the day began at 08:00: a computer used in office hours was never scanned."""
    import time as _time
    from datetime import timezone

    watch["status"]["scan_days"] = 9
    offset = timedelta(seconds=-_time.timezone)                    # this computer's standard offset
    if not offset:
        pytest.skip("this computer runs on UTC")
    local_noon = datetime(2026, 1, 15, 12, 30)                     # January: no daylight time anywhere north
    as_utc = (local_noon - offset).replace(tzinfo=timezone.utc)
    assert security_watch._local(as_utc).hour == 12
    watch["kept"][security_watch.CHECK_KEY] = "2026-01-15"
    assert security_watch.due(as_utc)
    security_watch.run(as_utc, lambda: False)
    assert watch["scans"] == ["quick"] and watch["kept"][security_watch.SCAN_KEY] == "2026-01-15"


def test_nothing_protecting_is_said_on_the_second_look_not_the_first(watch):
    """The day's first look is often seconds after logon, before an antivirus has reported
    itself running. The alarm is spoken aloud, so it waits for a second look."""
    watch["status"] = {"ok": True, "realtime": False, "enabled": False, "signature_days": 40, "scan_days": 60,
                       "others": ["McAfee"], "others_on": [], "others_stale": []}
    first = datetime(2026, 11, 13, 9, 0)
    out = security_watch.run(first, lambda: False)
    assert out.get("doubt") and not watch["told"] and security_watch.CHECK_KEY not in watch["kept"]
    assert not security_watch.due(first + timedelta(minutes=3))    # and nothing is read meanwhile
    watch["status"]["others_on"] = ["McAfee"]                      # it had only been slow to start
    assert security_watch.due(first + timedelta(minutes=11))
    out = security_watch.run(first + timedelta(minutes=11), lambda: False)
    assert not watch["told"] and not out.get("warned")
    assert watch["kept"][security_watch.CHECK_KEY] == "2026-11-13" and not watch["kept"].get(security_watch.DOUBT_KEY)


def _twice(watch, when=datetime(2026, 11, 13, 14, 0)):
    """The look that notes it, then the look ten minutes later that says it."""
    security_watch.run(when, lambda: False)
    return security_watch.run(when + timedelta(minutes=11), lambda: False)


def test_a_trial_that_ran_out_is_not_called_normal(watch):
    """McAfee's trial ended: it is still registered, Defender stays switched off for it,
    and 「裝了別家防毒時這是正常的」 was the whole answer."""
    watch["status"] = {"ok": True, "realtime": False, "enabled": False, "signature_days": 40, "scan_days": 60,
                       "others": ["McAfee"], "others_on": [], "others_stale": []}
    assert "沒有任何防毒在保護" in "；".join(defender.problems(watch["status"]))
    out = _twice(watch)
    title, body, aloud = watch["told"][0]
    assert out["warned"] == "unprotected" and "McAfee" in body and aloud is True
    assert not watch["scans"] and watch["updates"] == 0


def test_another_antivirus_that_runs_is_left_to_its_work(watch):
    watch["status"] = {"ok": True, "realtime": False, "enabled": False, "signature_days": 40, "scan_days": 60,
                       "others": ["Avast Antivirus"], "others_on": ["Avast Antivirus"], "others_stale": []}
    assert defender.problems(watch["status"]) == []
    _a_day_of_ticks()
    assert not watch["told"] and not watch["scans"] and watch["updates"] == 0
    assert watch["status_reads"] == 2


def test_defender_unreadable_under_another_antivirus_is_not_a_failure(watch):
    """With another antivirus installed Defender's service is stopped and its state cannot
    be read at all: the round used to count that as a failed look and try again every four
    hours, for ever, without ever saying whether the other one was running."""
    watch["status"] = {"ok": False, "reason": "defender_unreadable", "others": ["Norton"],
                       "others_on": ["Norton"], "others_stale": []}
    assert defender.problems(watch["status"]) == []
    out = security_watch.run(datetime(2026, 11, 13, 14, 0), lambda: False)
    assert not out.get("unreadable") and security_watch.FAILED_KEY not in watch["kept"]
    assert not security_watch.due(datetime(2026, 11, 13, 14, 1))

    watch["kept"].clear()
    watch["status"]["others_on"] = []
    out = _twice(watch)
    assert out["warned"] == "unprotected"
    title, body, _aloud = watch["told"][0]                         # unreadable is not known to be off
    assert "可能" in title and "讀不到" in body and "因此沒開" not in body


def test_another_antivirus_with_an_old_database_is_a_quiet_notice(watch):
    watch["status"] = {"ok": True, "realtime": False, "enabled": False, "signature_days": 40, "scan_days": 60,
                       "others": ["Avast"], "others_on": ["Avast"], "others_stale": ["Avast"]}
    assert "過期" in "；".join(defender.problems(watch["status"]))
    security_watch.run(datetime(2026, 11, 13, 9, 0), lambda: False)
    assert watch["told"][0][2] is False
    for day in (14, 15, 19):                                       # not every morning: once a week
        security_watch.run(datetime(2026, 11, day, 9, 0), lambda: False)
    assert len(watch["told"]) == 1
    security_watch.run(datetime(2026, 11, 20, 9, 0), lambda: False)
    assert len(watch["told"]) == 2


def _threat(when, **kw):
    return {"name": "Trojan:Win32/Test", "when": when, "files": [], "status": "已隔離", "handled": True,
            "allowed": False, "guessed": False, "in_backup": False, **kw}


def test_what_defender_caught_is_told_once(watch):
    watch["threats"] = [_threat("2026-11-12 21:10"), _threat("2026-11-12 08:00", in_backup=True)]
    out = security_watch.run(datetime(2026, 11, 13, 9, 0), lambda: False)
    title, body, aloud = watch["told"][0]
    assert out["caught"] == 1 and "攔下 1 個" in title and aloud is False
    watch["kept"].pop(security_watch.CHECK_KEY)                    # the next day's look
    security_watch.run(datetime(2026, 11, 14, 9, 0), lambda: False)
    assert len(watch["told"]) == 1


def test_a_threat_defender_could_not_deal_with_is_said_aloud(watch):
    watch["threats"] = [_threat("2026-11-12 21:10", handled=False, status="隔離失敗")]
    security_watch.run(datetime(2026, 11, 13, 9, 0), lambda: False)
    assert watch["told"][0][2] is True and "沒有處理成功" in watch["told"][0][1]


def test_what_the_owner_allowed_is_neither_an_alarm_nor_something_caught(watch):
    """It read 「攔下 1 個威脅…已經處理好了」 of a file the owner had let through."""
    watch["threats"] = [_threat("2026-11-12 21:10", handled=False, allowed=True, status="已允許（你放行的）")]
    security_watch.run(datetime(2026, 11, 13, 9, 0), lambda: False)
    assert not watch["told"]


def test_only_what_was_not_dealt_with_is_named_as_not_dealt_with(watch):
    watch["threats"] = [_threat("2026-11-12 21:10", name="Trojan:Win32/Stuck", handled=False, status="隔離失敗"),
                        _threat("2026-11-12 20:00", name="Adware:Win32/Gone")]
    security_watch.run(datetime(2026, 11, 13, 9, 0), lambda: False)
    (_title, body, aloud), = watch["told"]
    before, _, after = body.partition("沒有處理成功")
    assert aloud and "Stuck" in before and "Gone" not in before and "Gone" in after


def test_the_weekly_scan_s_report_names_what_was_caught_and_is_not_repeated(watch):
    watch["threats"] = [_threat("2026-11-12 20:03", name="Trojan:Win32/FoundByScan")]
    security_watch._scan_report({"result": {"ok": True, "threats": 1}})
    (title, body, aloud), = watch["told"]
    assert "每週掃毒" in title and "FoundByScan" in body and aloud is True
    security_watch.run(datetime(2026, 11, 13, 9, 0), lambda: False)
    assert len(watch["told"]) == 1


def test_the_weekly_scan_s_report_does_not_hide_what_was_left_undone_before_it(watch):
    """The report marked 「everything up to now」 as told: a detection Defender had failed
    to deal with that afternoon was never said."""
    watch["threats"] = [_threat("2026-11-12 20:03", name="Adware:Win32/FoundByScan"),
                        _threat("2026-11-12 15:00", name="Trojan:Win32/Stuck", handled=False, status="隔離失敗")]
    security_watch._scan_report({"result": {"ok": True, "threats": 1}})
    (title, body, aloud), = watch["told"]
    assert "沒有處理完" in title and "Stuck" in body and aloud is True


def test_a_second_detection_in_the_same_minute_is_still_new(watch):
    watch["threats"] = [_threat("2026-11-12 21:10", name="A")]
    security_watch.run(datetime(2026, 11, 13, 9, 0), lambda: False)
    watch["threats"] = [_threat("2026-11-12 21:10", name="A"), _threat("2026-11-12 21:10", name="B")]
    watch["kept"].pop(security_watch.CHECK_KEY)
    security_watch.run(datetime(2026, 11, 14, 9, 0), lambda: False)
    assert len(watch["told"]) == 2 and "B" in watch["told"][1][1] and "「A" not in watch["told"][1][1]
    watch["kept"].pop(security_watch.CHECK_KEY)
    security_watch.run(datetime(2026, 11, 15, 9, 0), lambda: False)
    assert len(watch["told"]) == 2


def test_a_scan_that_was_refused_is_not_called_started(watch, monkeypatch):
    watch["status"]["scan_days"] = 9
    monkeypatch.setattr(defender, "start_scan",
                        lambda kind, path="", on_done=None: {"ok": False, "reason": "defender_missing"})
    out = security_watch.run(datetime(2026, 11, 13, 14, 0), lambda: False)
    assert out["scan"] == "refused"


def test_the_database_is_fetched_once_when_the_look_and_the_scan_share_a_round(watch):
    watch["status"].update(signature_days=3, scan_days=8)
    watch["after_update"] = {**OK, "scan_days": 8}
    security_watch.run(datetime(2026, 11, 13, 14, 0), lambda: False)
    assert watch["updates"] == 1 and watch["scans"] == ["quick"]


def test_the_tool_updates_the_database_and_says_which_one(monkeypatch):
    from app.tools import security

    state = {"st": {**OK, "signature_days": 4, "signatures": "2026-11-09 04:00"}}
    monkeypatch.setattr(defender, "status", lambda: dict(state["st"]))
    monkeypatch.setattr(defender, "update_signatures",
                        lambda *_a, **_k: state.update(st=dict(OK)) or {"ok": True, "seconds": 18.5})
    res = security._scan({"action": "update"})
    assert res.success and res.verified and "2026-11-13 04:31" in res.summary

    monkeypatch.setattr(defender, "update_signatures", lambda *_a, **_k: {"ok": False, "reason": "exit_2"})
    assert not security._scan({"action": "update"}).success

    # Defender says it finished and still reports the old database: not 「已經是最新的了」.
    state["st"] = {**OK, "signature_days": 5, "signatures": "2026-11-08 04:00"}
    monkeypatch.setattr(defender, "update_signatures", lambda *_a, **_k: {"ok": True, "seconds": 3})
    res = security._scan({"action": "update"})
    assert not res.verified and "最新" not in res.summary and "2026-11-08" in res.summary
    state["st"] = {**OK, "signature_days": None, "signatures": ""}
    res = security._scan({"action": "update"})
    assert not res.verified and not res.verification_evidence


def test_the_status_says_who_protects_the_computer(monkeypatch):
    from app.tools import security

    monkeypatch.setattr(defender, "status", lambda: {
        "ok": False, "reason": "defender_unreadable", "others": ["Norton"], "others_on": ["Norton"],
        "others_stale": []})
    res = security._scan({"action": "status"})
    assert res.success and "Norton" in res.summary and "沒有問題" in res.summary

    monkeypatch.setattr(defender, "status", lambda: {**OK, "realtime": False, "enabled": False,
                                                     "others": ["McAfee"], "others_on": []})
    res = security._scan({"action": "status"})
    assert "沒有在運作" in res.summary and "沒有任何防毒在保護" in res.summary


def test_the_check_says_how_old_the_database_is(monkeypatch):
    from app.system import security_audit
    from app.tools import security

    monkeypatch.setattr(security_audit, "check", lambda: {
        "defender": {**OK, "signature_days": 2}, "threats": [], "bundled": [], "proxy": None, "startup": [],
        "update_days": 10, "relays": [], "extensions": []})
    said = security._check({}).summary
    assert "2 天前更新" in said and "今天前" not in said


def test_the_look_that_speaks_waits_for_the_day(watch):
    """On a computer left on, the day's look fell on the first tick after midnight and
    「即時保護沒有開」 was said aloud at ten past twelve."""
    watch["status"].update(realtime=False)
    for minute in range(0, 8 * 60, 7):
        now = datetime(2026, 11, 13, 0, 0) + timedelta(minutes=minute)
        assert not security_watch.due(now)
        assert security_watch.run(now, lambda: False) == {"ran": False}
    assert watch["status_reads"] == 0 and not watch["told"]
    assert security_watch.due(datetime(2026, 11, 13, 8, 0))


def test_a_computer_used_a_few_minutes_at_a_time_is_still_told(watch):
    """The second look had to come within three hours of the first: eight minutes in the
    morning and eight after lunch, for days, and nothing was ever said."""
    watch["status"].update(realtime=False)
    security_watch.run(datetime(2026, 11, 13, 9, 0), lambda: False)
    assert not watch["told"]
    out = security_watch.run(datetime(2026, 11, 13, 13, 0), lambda: False)     # the same day, hours later
    assert out["warned"] == "realtime_off" and watch["told"][0][2] is True
    # ...and one short session is enough: the second look comes five minutes after the first.
    watch["kept"].clear()
    watch["told"].clear()
    security_watch.run(datetime(2026, 11, 14, 9, 0), lambda: False)
    assert security_watch.due(datetime(2026, 11, 14, 9, 6))
    security_watch.run(datetime(2026, 11, 14, 9, 6), lambda: False)
    assert len(watch["told"]) == 1
    # A sighting from yesterday is not today's first.
    watch["kept"].clear()
    watch["kept"][security_watch.DOUBT_KEY] = str(int(datetime(2026, 11, 14, 9, 0).timestamp()))
    watch["told"].clear()
    assert security_watch.run(datetime(2026, 11, 15, 9, 0), lambda: False).get("doubt") and not watch["told"]


def test_a_scan_that_counts_what_was_already_told_does_not_say_it_again_aloud(watch):
    """The scan reports a number; the history shows only what the owner allowed (or what
    was told yesterday): not 「發現 1 個威脅…已經隔離」 aloud."""
    watch["threats"] = [_threat("2026-11-12 20:03", handled=False, allowed=True)]
    security_watch._scan_report({"result": {"ok": True, "threats": 1}})
    assert [aloud for _t, _b, aloud in watch["told"]] == [False]
    watch["told"].clear()
    watch["threats"] = []                                           # the history says nothing at all
    security_watch._scan_report({"result": {"ok": True, "threats": 1}})
    assert [aloud for _t, _b, aloud in watch["told"]] == [True]
