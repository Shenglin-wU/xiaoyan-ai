"""app_find / app_install against this machine's real winget.

Repeatable on purpose: the search is read only, and the install is tried on a
package this machine already has, so the run proves the whole path (id check,
details, the installed-before check by id AND by name, the verified result)
without changing the computer. A fresh install was verified by hand on the real
machine; see the commit that added these tools.
"""

from __future__ import annotations

import pytest

from app.agent import executor, safety
from app.system import app_installer
from app.tools import manifest

pytestmark = pytest.mark.skipif(not app_installer.available(), reason="winget not on this machine")


def _an_installed_package() -> dict | None:
    code, text = app_installer._run(["list", "--source", "winget", *app_installer._COMMON], timeout=120)
    if code != 0:
        return None
    for cells in app_installer._table(text):
        if len(cells) >= 2 and app_installer.valid_id(cells[1]):
            return {"name": cells[0], "id": cells[1]}
    return None


def test_app_find_reads_winget_and_this_machine():
    r = executor.run_tool("app_find", {"query": "vlc"})
    assert r.success and r.verified
    ids = [p["id"] for p in r.data["packages"]]
    assert "VideoLAN.VLC" in ids
    assert all("installed" in p for p in r.data["packages"][:3])

    none = executor.run_tool("app_find", {"query": "zzqq沒有這種程式xx"})
    assert none.success and none.data["packages"] == []
    manifest.record([{"tool_name": "app_find", "test_name": "test_app_find_reads_winget_and_this_machine",
                      "passed": True}])


def test_app_install_asks_first_and_never_installs_twice():
    # The loop's gate: installing always asks, and names what and from where.
    verdict = safety.evaluate("app_install", {"package_id": "VideoLAN.VLC", "display_name": "VLC",
                                              "reason": "播放這個影片格式"}, declared_risk="high")
    assert verdict["requires_confirmation"] and verdict["risk"] == "high"
    assert "VideoLAN.VLC" in verdict["summary"] and "winget" in verdict["summary"]

    bad = executor.run_tool("app_install", {"package_id": "x; del *"}, confirmed=True)
    assert not bad.success and bad.error_type == "invalid_package_id"

    have = _an_installed_package()
    if have is None:
        pytest.skip("no winget-listed package on this machine")
    r = executor.run_tool("app_install", {"package_id": have["id"]}, confirmed=True)
    assert r.success and r.verified
    assert r.data["already_installed"] is True and r.executed is False
    manifest.record([{"tool_name": "app_install",
                      "test_name": "test_app_install_asks_first_and_never_installs_twice",
                      "passed": True}])
