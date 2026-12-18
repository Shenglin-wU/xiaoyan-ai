r"""小言 as the computer's security butler (owner, 2026-11-03: 「小言可以加上防毒功能嗎?」 → 「1-5都做」).

Built on Windows' own Defender for scans; its own check for what a scan never reports - the
owner's leak came with a Bright Data proxy service from a free FormatFactory build and an
extension that could read every page."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.system import defender, security_audit


class _Done:
    def __init__(self, out: str, code: int):
        self.stdout, self.stderr, self.returncode = out.encode(), b"", code


@pytest.mark.parametrize("out,code,threats", [
    ("Scan starting...\nScan finished.\nScanning C:\\x found no threats.", 0, 0),
    ("Scan starting...\nScan finished.\nScanning C:\\x found 2 threats.", 2, 2),
    ("Scan starting...\nScan finished.", 0, 0),                  # a quick scan says only this
    ("Scan starting...\nScan finished.", 2, 1),
])
def test_what_defender_printed_is_read(monkeypatch, out, code, threats):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Done(out, code))
    got = defender._run(["MpCmdRun.exe"], 10)
    assert got["ok"] and got["threats"] == threats


def test_defender_switched_off_is_said(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Done("Error 0x80508023 ... not enabled", 1))
    assert defender._run(["MpCmdRun.exe"], 10)["reason"] == "defender_off"


def test_what_is_wrong_with_the_protection():
    ok = {"ok": True, "realtime": True, "enabled": True, "signature_days": 0, "scan_days": 2, "others": []}
    assert defender.problems(ok) == []
    bad = {**ok, "realtime": False, "signature_days": 9, "scan_days": 20}
    said = "；".join(defender.problems(bad))
    assert "即時保護沒有開" in said and "9 天沒更新" in said and "20 天沒掃毒" in said


def _extension(root: Path, ext_id: str, manifest: dict, locale_name: str = "") -> None:
    d = root / "Default" / "Extensions" / ext_id / "1.0_0"
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    if locale_name:
        (d / "_locales" / "en").mkdir(parents=True)
        (d / "_locales" / "en" / "messages.json").write_text(
            json.dumps({"appName": {"message": locale_name}}), encoding="utf-8")


def test_an_extension_that_reads_every_page_is_found(tmp_path, monkeypatch):
    root = tmp_path / "Google" / "Chrome" / "User Data"
    _extension(root, "a" * 32, {"name": "__MSG_appName__", "default_locale": "en",
                                "host_permissions": ["<all_urls>"],
                                "content_scripts": [{"matches": ["<all_urls>"], "js": ["c.js"]}],
                                "update_url": "https://clients2.google.com/service/update2/crx"}, "Allow Copy +")
    _extension(root, "b" * 32, {"name": "Maps helper", "host_permissions": ["https://maps.google.com/*"]})
    secure = {"extensions": {"settings": {"a" * 32: {"first_install_time": "13370338460489815"},
                                          "b" * 32: {"install_time": "13370338460489815",
                                                     "disable_reasons": [2]}}}}
    (root / "Default" / "Secure Preferences").write_text(json.dumps(secure), encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    found = {e["name"]: e for e in security_audit.extensions()}
    assert found["Allow Copy +"]["every_site"] and found["Allow Copy +"]["reads_typing"]
    assert found["Allow Copy +"]["from_store"] and found["Allow Copy +"]["installed"] == "2024-09-09"
    assert not found["Maps helper"]["every_site"] and not found["Maps helper"]["enabled"]


def test_a_program_lending_the_connection_out_is_found(tmp_path, monkeypatch):
    (tmp_path / "ProgramData" / "BrightData").mkdir(parents=True)
    monkeypatch.setenv("ProgramData", str(tmp_path / "ProgramData"))
    for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "APPDATA"):
        monkeypatch.setenv(v, str(tmp_path / "none"))
    services = [{"Name": "luminati_net_updater_win_formatfactory", "DisplayName": "luminati updater",
                 "State": "Running", "PathName": "D:/Downloads/FormatFactory/net_updater32.exe"},
                {"Name": "Spooler", "DisplayName": "Print Spooler", "State": "Running", "PathName": "spoolsv.exe"}]
    monkeypatch.setattr(security_audit, "_ps", lambda script, timeout=30: services if "Win32_Service" in script else [])
    monkeypatch.setattr(security_audit, "installed_programs", lambda: [])
    names = {r["name"] for r in security_audit.relays()}
    assert "luminati updater" in names and "BrightData" in names and "Print Spooler" not in names


def test_the_check_names_what_to_worry_about(monkeypatch):
    from app.tools import security

    monkeypatch.setattr(security_audit, "check", lambda: {
        "defender": {"ok": True, "realtime": True, "enabled": True, "signature_days": 0, "scan_days": 1,
                     "last_scan": "2026-11-03 11:52", "others": []},
        "threats": [], "bundled": [], "proxy": None, "startup": [], "update_days": 10,
        "relays": [{"name": "BrightData", "where": ["資料夾"], "detail": r"C:\Users\x\AppData\Local\BrightData"}],
        "extensions": [{"name": "Allow Copy +", "browser": "Chrome", "every_site": True, "enabled": True,
                        "from_store": True, "installed": "2024-09-04"}]})
    res = security._check({})
    assert res.success and res.data["concerns"] == 2
    assert "BrightData" in res.summary and "Allow Copy +" in res.summary and "app_uninstall" in res.summary


def test_a_downloaded_file_with_a_virus_is_not_opened(tmp_path, monkeypatch):
    from app.tools import desktop

    f = tmp_path / "invoice.pdf"
    f.write_bytes(b"%PDF")
    monkeypatch.setattr(defender, "check_before_opening", lambda *a, **k: {"scanned": True, "threats": 1})
    opened = []
    monkeypatch.setattr(desktop.service, "execute", lambda *a, **k: opened.append(a) or {"success": True})
    res = desktop._open_path({"path": str(f)})
    assert not res.success and res.error_type == "file_has_threat" and not opened


def test_the_weekly_round(monkeypatch):
    from app.runtime import security_watch

    told, started, kept = [], [], {}
    monkeypatch.setattr(security_watch, "_setting", lambda k: kept.get(k, ""))
    monkeypatch.setattr(security_watch, "_remember", lambda k, v: kept.__setitem__(k, v))
    monkeypatch.setattr(security_watch, "_tell", lambda title, body, aloud: told.append((title, aloud)))
    monkeypatch.setattr(defender, "available", lambda: True)
    monkeypatch.setattr(defender, "start_scan", lambda kind, path="", on_done=None: started.append(kind) or {"ok": True})
    monkeypatch.setattr(defender, "status", lambda: {"ok": True, "realtime": False, "others": [], "scan_days": 9})
    afternoon = datetime(2026, 11, 3, 15, 0)
    assert security_watch.run(afternoon - timedelta(minutes=11), lambda: False).get("doubt") and not told
    out = security_watch.run(afternoon, lambda: False)             # still off ten minutes later: said
    assert out["warned"] == "realtime_off" and told[0][1] is True and started == ["quick"]
    told.clear(), started.clear()
    security_watch.run(afternoon, lambda: False)                  # once a day each
    assert not told and not started
    kept.clear()
    security_watch.run(afternoon, lambda: True)                   # the owner is busy: no scan
    assert not started


def test_a_clean_weekly_scan_is_quiet_and_a_threat_is_said(monkeypatch):
    from app.runtime import security_watch

    told = []
    monkeypatch.setattr(security_watch, "_tell", lambda title, body, aloud: told.append(aloud))
    security_watch._scan_report({"result": {"ok": True, "threats": 0}})
    security_watch._scan_report({"result": {"ok": True, "threats": 1}})
    assert told == [False, True]


def test_the_briefing_mentions_only_problems(monkeypatch):
    from app.agent import briefing

    quiet = briefing.summary({"security": {"status": "ok", "problems": [], "caught": []}})
    assert "電腦安全" not in quiet
    loud = briefing.summary({"security": {"status": "ok", "problems": ["已經 20 天沒掃毒"], "caught": []}})
    assert "20 天沒掃毒" in loud


@pytest.mark.parametrize("text", ["幫我掃毒", "我的密碼外洩了，電腦是不是被駭", "這個檔案有沒有毒",
                                  "幫我做安全檢查", "最近有中毒嗎", "剛下載的檔案安全嗎"])
def test_security_requests_get_the_security_tools(text):
    from app.agent import tool_selection

    assert "security" in tool_selection.select_families(text, {}, "x")


def test_ordinary_requests_do_not(monkeypatch):
    from app.agent import tool_selection

    for text in ("今天天氣如何", "幫我把桌面的照片按日期分資料夾", "幫我寫一封信"):
        assert "security" not in tool_selection.select_families(text, {}, "x")


def test_a_clean_scan_is_not_a_promise_of_safety():
    said = defender.soften_clean_claim("快速掃毒已完成，耗時 38 秒，沒有發現任何威脅，電腦目前很安全，BOSS。")
    assert "很安全" not in said and "沒有發現任何威脅" in said and "不代表一定安全" in said
    assert defender.soften_clean_claim("掃完了，沒有發現病毒。") == "掃完了，沒有發現病毒。"
    assert defender.soften_clean_claim("這個檔案是安全的，可以放心打開。").startswith("掃描沒有發現威脅。")


def test_a_folder_scan_is_not_a_file_listing():
    from app.agent.skills import file_browse

    assert not file_browse._eligible("掃一下我的下載資料夾有沒有病毒")
    assert file_browse._eligible("列出我的下載資料夾")


def test_an_unreadable_defender_is_not_asked_again_every_minute(monkeypatch):
    """Another computer's log (2026-11-04): Defender's state could not be read, the day
    was never marked looked-at, and every 60 s tick started two more PowerShell queries
    of up to 25 s each on an already slow PC."""
    from datetime import timedelta

    from app.runtime import security_watch

    kept, asked = {}, []
    monkeypatch.setattr(security_watch, "_setting", lambda k: kept.get(k, ""))
    monkeypatch.setattr(security_watch, "_remember", lambda k, v: kept.__setitem__(k, v))
    monkeypatch.setattr(defender, "available", lambda: True)
    monkeypatch.setattr(defender, "status", lambda: asked.append(1) or {"ok": False, "reason": "defender_unreadable"})
    evening = datetime(2026, 11, 4, 9, 54)        # (a morning: the look waits for 08:00)
    assert security_watch.due(evening)
    out = security_watch.run(evening, lambda: False)
    assert out.get("unreadable") and asked == [1]
    assert not security_watch.due(evening + timedelta(minutes=1))
    assert not security_watch.due(evening + timedelta(hours=3))
    assert security_watch.due(evening + timedelta(hours=4, minutes=1))


def test_a_startup_change_names_the_programs_and_is_asked_once(monkeypatch):
    """2026-11-05: 「關掉那些重複的開機程式」 asked 「開機自動執行的程式：list 列出、disable 關掉某一個…」
    once per program - the tool's own description, the same words each time."""
    from app.agent import safety
    from app.tools import startup_apps

    entries = [{"name": n, "kind": "Run", "scope": "user", "enabled": True, "command": ""}
               for n in ("MicrosoftEdgeAutoLaunch_AAA", "MicrosoftEdgeAutoLaunch_BBB", "OneDrive", "Steam")]
    monkeypatch.setattr(startup_apps, "list_entries", lambda: entries)
    v = safety.evaluate("startup_apps", {"action": "disable", "names": ["OneDrive", "Steam"]})
    assert v["requires_confirmation"] and "OneDrive" in v["summary"] and "Steam" in v["summary"]
    assert "list 列出" not in v["summary"]
    v = safety.evaluate("startup_apps", {"action": "disable", "name": "MicrosoftEdgeAutoLaunch",
                                         "all_matching": True})
    assert "這 2 個" in v["summary"] and "_BBB" in v["summary"]
    assert not safety.evaluate("startup_apps", {"action": "list"})["requires_confirmation"]
    picked, unknown, unclear = startup_apps.resolve(entries, ["MicrosoftEdgeAutoLaunch", "Zoom"])
    assert not picked and unknown == ["Zoom"] and len(unclear) == 2
