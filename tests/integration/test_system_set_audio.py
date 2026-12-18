"""system_set_audio changes the real device, reads it back, and puts it back.

The user's own mute and volume are recorded first and restored in `finally`.
Muting is silent, so mute is only toggled on a machine that was not muted; a muted
machine is never unmuted by a test.
"""

from __future__ import annotations

import pytest

from app.agent import executor
from app.system import core_audio, diagnostics
from app.tools import manifest

pytestmark = pytest.mark.skipif(not diagnostics.available(), reason="Windows only")


def test_volume_and_mute_change_read_back_and_are_restored():
    original = core_audio.default_output()
    if not original.get("device"):
        pytest.skip("no default playback device")
    try:
        target = original["volume_percent"] - 2 if original["volume_percent"] >= 2 else original["volume_percent"] + 2
        r = executor.run_tool("system_set_audio", {"volume_percent": target}, confirmed=False)
        assert r.success and r.verified, (r.error_type, r.data)
        assert abs(core_audio.default_output()["volume_percent"] - target) <= 1

        if not original["muted"]:
            m = executor.run_tool("system_set_audio", {"muted": True}, confirmed=False)
            assert m.success and m.verified and core_audio.default_output()["muted"] is True
    finally:
        core_audio.set_output(muted=original["muted"], volume_percent=original["volume_percent"])
    restored = core_audio.default_output()
    assert restored["muted"] == original["muted"]
    assert abs(restored["volume_percent"] - original["volume_percent"]) <= 1

    manifest.record([{"tool_name": "system_set_audio",
                      "test_name": "test_volume_and_mute_change_read_back_and_are_restored",
                      "passed": True}])


def test_the_microphone_volume_changes_reads_back_and_is_restored():
    """Volume only: muting the microphone could cut into a call the user is on."""
    original = core_audio.default_input()
    if not original.get("device"):
        pytest.skip("no default microphone")
    target = original["volume_percent"] - 2 if original["volume_percent"] >= 2 else original["volume_percent"] + 2
    try:
        r = executor.run_tool("system_set_audio", {"device": "microphone", "volume_percent": target},
                              confirmed=False)
        assert r.success and r.verified, (r.error_type, r.data)
        assert abs(core_audio.default_input()["volume_percent"] - target) <= 1
        assert core_audio.default_output()["volume_percent"] is not None
    finally:
        core_audio.set_output(volume_percent=original["volume_percent"], kind="microphone")
    assert abs(core_audio.default_input()["volume_percent"] - original["volume_percent"]) <= 1
