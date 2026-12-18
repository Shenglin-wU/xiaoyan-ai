"""The findings system_check draws from what it read. Pure, offline.

「電腦沒聲音」 got four generic steps while the machine was muted; 「印表機不能印」
got a checklist while a job sat in the default printer's queue.
"""
from __future__ import annotations

import pytest

from app.agent import safety
from app.system import diagnostics as d
from app.tools import registry


def test_muted_is_the_answer_to_no_sound():
    assert d.audio_findings({"available": True, "device": "喇叭", "volume_percent": 58,
                             "muted": True}) == ["喇叭／耳機（播放聲音）目前是靜音。"]
    assert d.audio_findings({"available": True, "device": "喇叭", "volume_percent": 0,
                             "muted": False})
    assert d.audio_findings({"available": True, "device": "", "muted": None})
    assert d.audio_findings({"available": True, "device": "喇叭", "volume_percent": 60,
                             "muted": False}) == []


def test_a_stuck_job_and_an_offline_printer_are_named():
    reading = {"available": True, "printers": [
        {"name": "Microsoft Print to PDF", "default": False, "offline": False, "error": "",
         "jobs_waiting": 0, "virtual": True},
        {"name": "HP 4303", "default": True, "offline": True, "error": "卡紙",
         "jobs_waiting": 2, "virtual": False}]}
    found = " ".join(d.printer_findings(reading))
    assert "離線" in found and "卡紙" in found and "2 個工作" in found


def test_a_virtual_default_printer_is_explained():
    reading = {"available": True, "printers": [
        {"name": "Microsoft Print to PDF", "default": True, "virtual": True},
        {"name": "HP 4303", "default": False, "virtual": False}]}
    assert any("不是真的印表機" in f for f in d.printer_findings(reading))


def test_network_findings_separate_no_link_no_internet_and_dns():
    assert d.network_findings({"available": True, "adapters": []})
    assert "連不到外面" in d.network_findings(
        {"available": True, "adapters": [{}], "internet_reachable": False})[0]
    assert "DNS" in d.network_findings(
        {"available": True, "adapters": [{}], "internet_reachable": True, "dns_ok": False})[0]
    assert d.network_findings(
        {"available": True, "adapters": [{}], "internet_reachable": True, "dns_ok": True}) == []


def test_storage_performance_and_power():
    assert d.storage_findings({"drives": [{"drive": "C", "free_gb": 3.1, "free_percent": 2}]})
    assert d.storage_findings({"drives": [{"drive": "D", "free_gb": 400, "free_percent": 60}]}) == []
    slow = " ".join(d.performance_findings({"available": True, "memory_used_percent": 92,
                                            "cpu_percent": 20, "uptime_days": 12.4}))
    assert "92%" in slow and "12 天" in slow
    assert d.power_findings({"available": True, "has_battery": True, "plugged_in": False,
                             "battery_percent": 9, "power_saver": False})
    assert d.power_findings({"available": True, "has_battery": False}) == []


def test_an_unreadable_area_says_so_and_does_not_hide_the_rest(monkeypatch):
    def boom():
        raise RuntimeError("powershell missing")

    monkeypatch.setitem(d._READERS, "printer", boom)
    monkeypatch.setitem(d._READERS, "storage", lambda: {"available": True, "drives": []})
    report = d.check(["printer", "storage"])
    assert report["areas"]["printer"]["available"] is False
    assert "powershell missing" in report["areas"]["printer"]["reason"]
    assert report["areas"]["storage"]["available"] is True


def test_it_is_a_read_and_the_schema_is_gemini_safe():
    registry.ensure_loaded()
    spec = registry.get("system_check")
    assert spec is not None and spec.risk_level == "low"
    assert safety._TOOL_ACTION.get("system_check") == "read"
    enum = spec.parameters_schema["properties"]["areas"]["items"]["enum"]
    assert all(isinstance(v, str) for v in enum)


def test_the_step_limit_reply_keeps_what_was_found():
    from app.agent import loop

    steps = [
        {"tool": "system_check", "success": True, "verified": True,
         "summary": "檢查了聲音，發現：系統目前是靜音。"},
        {"tool": "desktop_snapshot", "success": True, "verified": True, "summary": "已讀取畫面"},
        {"tool": "desktop_press_key", "success": False, "verified": False, "summary": "不支援"},
    ]
    reply = loop._stopped_at_step_limit(steps)
    assert "系統目前是靜音" in reply
    assert "已讀取畫面" not in reply and "不支援" not in reply
    assert "目前查到" not in loop._stopped_at_step_limit([])


def test_setting_the_volume_is_low_risk_and_clamped():
    from app.agent import safety

    registry.ensure_loaded()
    spec = registry.get("system_set_audio")
    assert spec is not None and spec.risk_level == "low"
    assert spec.payload_mapper({"muted": False, "volume_percent": 150}) == {"muted": False,
                                                                             "volume_percent": 100}
    assert spec.payload_mapper({"volume_percent": True}) == {}
    verdict = safety.evaluate("system_set_audio", {"muted": False}, declared_risk="low")
    assert verdict["allow"] and not verdict["requires_confirmation"]


def test_media_keys_are_known():
    from app.desktop.drivers import keyboard

    assert keyboard._VK["volume_mute"] == 0xAD and keyboard._VK["volume_up"] == 0xAF


def test_bluetooth_findings():
    assert d.bluetooth_findings({"available": True, "devices": []})
    assert d.bluetooth_findings({"available": True, "devices": [
        {"name": "耳機", "status": "Error"}, {"name": "滑鼠", "status": "OK"},
        {"name": "舊喇叭", "status": "Unknown"}]}) == ["藍牙裝置「耳機」狀態異常（Error）。"]


def test_a_printer_name_is_quoted_for_powershell():
    assert d._ps_quote("Bob's HP") == "'Bob''s HP'"


def test_clearing_a_queue_asks_first_and_flushing_dns_does_not():
    from app.agent import safety

    registry.ensure_loaded()
    clear = registry.get("printer_clear_queue")
    flush = registry.get("network_flush_dns")
    assert clear.risk_level == "medium" and flush.risk_level == "low"
    assert safety.evaluate("printer_clear_queue", {"printer": ""},
                           declared_risk="medium")["requires_confirmation"]
    assert not safety.evaluate("network_flush_dns", {}, declared_risk="low")["requires_confirmation"]


@pytest.mark.parametrize("name,spec", [
    ("Sound Settings", "ms-settings:sound"), ("打開下載資料夾", "shell:Downloads"),
    ("印表機設定", "ms-settings:printers"), ("Wi-Fi 設定", "ms-settings:network-wifi"),
    ("音量混合器", "ms-settings:apps-volume"), ("設定", "ms-settings:"),
])
def test_the_longest_matching_name_wins(name, spec):
    from app.desktop import worker

    assert worker._resolve_app(name) == spec


def test_a_microphone_problem_is_read_from_the_microphone():
    """「麥克風沒聲音」 was answered by unmuting the speakers."""
    base = {"available": True, "device": "喇叭", "volume_percent": 60, "muted": False}
    assert d.audio_findings({**base, "microphone": {"available": True, "device": "麥克風",
                                                    "volume_percent": 80, "muted": True}}) == ["麥克風目前是靜音。"]
    assert d.audio_findings({**base, "microphone": {"available": True, "device": ""}})
    blocked = {"available": True, "device": "麥克風", "volume_percent": 80, "muted": False,
               "apps_allowed": False}
    assert any("隱私" in f for f in d.audio_findings({**base, "microphone": blocked}))
    assert d.audio_findings({**base, "microphone": {"available": False}}) == []


def test_the_volume_tool_can_be_pointed_at_the_microphone():
    registry.ensure_loaded()
    spec = registry.get("system_set_audio")
    assert spec.payload_mapper({"device": "microphone", "muted": False}) == {"device": "microphone",
                                                                             "muted": False}
    assert "device" not in spec.payload_mapper({"device": "hdmi", "muted": False})
    assert spec.parameters_schema["properties"]["device"]["enum"] == ["speaker", "microphone"]


@pytest.mark.parametrize("text", ["幫我截一張螢幕圖", "截一張螢幕畫面給我", "幫我截個畫面", "截圖", "幫我截個圖"])
def test_capturing_the_screen_is_a_screenshot(text):
    from app.agent import image_assets

    assert image_assets.is_screenshot_request(text), text


@pytest.mark.parametrize("text", ["幫我畫一張貓的圖", "截止日期是哪天", "幫我做一張海報"])
def test_drawing_is_not_a_screenshot(text):
    from app.agent import image_assets

    assert not image_assets.is_screenshot_request(text), text


def test_turning_something_off_is_not_opening_it():
    """「幫我關掉開機自動啟動的程式」 read 開 as open and got the 10-second budget."""
    from app.agent import understanding

    for text in ("幫我關掉開機自動啟動的程式", "停用開機啟動的軟體", "把自動啟動的程式關掉"):
        assert understanding.understand(text, {})["intent"] not in ("open_result", "open_app"), text
    assert understanding.understand("打開記事本", {})["intent"] == "open_app"
