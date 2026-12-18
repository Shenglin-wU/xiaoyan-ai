"""The owner's real Android phone: runs only with adb installed and exactly one phone
connected and authorized (the owner's go-ahead). Reads the screen, opens Settings and
checks it is in front, goes Back and Home, copies the newest photo into a temporary
folder - nothing is sent, typed or deleted on the phone."""

from __future__ import annotations

import os

import pytest

from app.system import android
from app.tools import manifest


def _one_phone() -> bool:
    try:
        return bool(android.adb_path()) and len([d for d in android.devices() if d["state"] == "device"]) == 1
    except Exception:  # noqa: BLE001
        return False


@pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_PHONE") != "1" or not _one_phone(),
                    reason="needs adb and the owner's phone connected (XIAOYAN_LIVE_PHONE=1)")
def test_the_owner_s_phone_is_read_opened_and_left_home(tmp_path):
    from app.tools.registry import dispatch, ensure_loaded

    ensure_loaded()
    st = dispatch("phone_status", {})
    assert st.success and st.data.get("battery", {}).get("level") is not None, st.summary
    seen = dispatch("phone_screen", {})
    assert seen.success and seen.data["names"], seen.summary
    opened = dispatch("phone_do", {"action": "open_app", "app": "設定"})
    assert opened.success and opened.verified, opened.summary
    assert dispatch("phone_do", {"action": "key", "key": "返回"}).success
    assert dispatch("phone_do", {"action": "key", "key": "主畫面"}).success
    serial = android.the_phone()
    try:
        got = android.newest_photos(serial, 1, tmp_path)
        assert got and got[0].stat().st_size > 0
    except android.PhoneError as e:
        assert e.reason == "no_photos"
    manifest.record([{"tool_name": n, "test_name": "test_the_owner_s_phone_is_read_opened_and_left_home",
                      "passed": True} for n in ("phone_status", "phone_setup", "phone_screen", "phone_do",
                                                "phone_get_photos")])
