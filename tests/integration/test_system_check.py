"""system_check reads this computer for real, and changes nothing.

It exists because 「電腦沒聲音」 was answered with generic steps while the machine
was muted. Each area must be read from the machine itself: the audio reading is
checked against a second, independent read of the same endpoint, and nothing may
have changed between them.
"""

from __future__ import annotations

import pytest

from app.agent import executor
from app.system import core_audio, diagnostics
from app.tools import manifest

pytestmark = pytest.mark.skipif(not diagnostics.available(), reason="Windows only")


def test_system_check_reads_every_area_and_records_manifest():
    before = core_audio.default_output()
    r = executor.run_tool("system_check", {}, confirmed=False)
    after = core_audio.default_output()

    assert r.success and r.executed and r.verified, (r.error_type, r.data)
    areas = r.data["areas"]
    assert set(areas) == set(diagnostics.AREAS)
    unread = {a: v.get("reason") for a, v in areas.items() if not v.get("available")}
    assert not unread, unread

    audio = areas["audio"]
    assert audio["volume_percent"] == before["volume_percent"] == after["volume_percent"]
    assert audio["muted"] == before["muted"] == after["muted"], "reading must not change the setting"
    assert areas["storage"]["drives"], "a Windows machine has at least one fixed drive"
    assert areas["performance"]["memory_total_gb"] > 0
    assert isinstance(areas["printer"]["printers"], list)
    assert isinstance(areas["network"]["internet_reachable"], bool)

    manifest.record([{"tool_name": "system_check",
                      "test_name": "test_system_check_reads_every_area_and_records_manifest",
                      "passed": True}])


def test_asking_for_one_area_reads_only_that_area():
    r = executor.run_tool("system_check", {"areas": ["storage"]}, confirmed=False)
    assert r.success and list(r.data["areas"]) == ["storage"]
