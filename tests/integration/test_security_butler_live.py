r"""The security butler on this machine, through the real executor and Windows' own Defender
(2026-11-03). No test virus (EICAR) is written: it would put a Windows Security alert in
front of the owner and an entry in their threat history; finding a threat is covered by
the unit tests on Defender's own output."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agent import executor
from app.db import database
from app.system import defender
from app.tools import manifest

pytestmark = pytest.mark.skipif(not defender.available(), reason="no Windows Defender here")


def _record(tool: str, test: str) -> None:
    manifest.record([{"tool_name": tool, "test_name": test, "passed": True}])


def _ws(tmp_path: Path) -> list[str]:
    d = tmp_path / "output"
    d.mkdir(parents=True, exist_ok=True)
    database.init_db()
    database.add_workspace("test-output", str(d), "output")
    return [str(d)]


def test_status_history_and_a_real_file_scan(tmp_path):
    st = executor.run_tool("security_scan", {"action": "status"})
    assert st.success and st.verified and "Windows 防毒" in st.summary, st.summary
    hist = executor.run_tool("security_scan", {"action": "history", "days": 365})
    assert hist.success and hist.verified, hist.summary
    roots = _ws(tmp_path)
    f = Path(roots[0]) / "報價單.txt"
    f.write_text("一份普通的報價單", encoding="utf-8")
    scan = executor.run_tool("security_scan", {"action": "path", "path": str(f)}, allowed_roots=roots)
    assert scan.success and scan.verified and scan.data["threats"] == 0, scan.summary
    _record("security_scan", "test_status_history_and_a_real_file_scan")


def test_the_virus_database_is_fetched_and_other_products_are_read():
    """2026-11-13, as a standard user: Defender fetches its newest database when asked
    (18 s here) and the state then says it is at most a day old; what Windows Security
    Center lists besides Defender is read with whether each one is running."""
    st = defender.status()
    assert isinstance(st["others"], list) and set(st["others_on"]) <= set(st["others"])
    if defender.defender_rests(st):
        pytest.skip("another antivirus protects this computer; Defender's database is not in use")
    assert st.get("ok")
    r = executor.run_tool("security_scan", {"action": "update"})
    assert r.success and r.verified, r.summary
    assert (defender.status().get("signature_days") or 0) <= 1
    _record("security_scan", "test_the_virus_database_is_fetched_and_other_products_are_read")


def test_the_security_check_reads_this_computer():
    r = executor.run_tool("security_check", {})
    assert r.success and r.verified, r.summary
    found = r.data["found"]
    assert isinstance(found["extensions"], list) and isinstance(found["relays"], list)
    assert found["defender"].get("ok") and "安全檢查完成" in r.summary
    _record("security_check", "test_the_security_check_reads_this_computer")


def test_a_downloaded_file_is_scanned_before_it_is_opened(tmp_path):
    f = tmp_path / "下載的說明.txt"
    f.write_text("from the internet", encoding="utf-8")
    with open(f"{f}:Zone.Identifier", "w", encoding="utf-8") as ads:      # what a browser writes
        ads.write("[ZoneTransfer]\nZoneId=3\n")
    assert defender.from_internet(str(f))
    got = defender.check_before_opening(str(f))
    assert got == {"scanned": True, "threats": 0}
    local = tmp_path / "自己寫的.txt"
    local.write_text("local", encoding="utf-8")
    assert defender.check_before_opening(str(local)) == {"scanned": False}
