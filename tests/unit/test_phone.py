"""The owner's Android phone through adb (2026-10-22, item 10 of the GitHub list), with a
fake adb: which phone, what the screen shows, a control tapped by its name and checked
by the screen changing, an app checked by the window in front, what asks first."""

from __future__ import annotations

import pytest

from app.agent import safety, tool_selection
from app.system import android

UI_HOME = b"""<?xml version='1.0' encoding='UTF-8'?><hierarchy rotation="0">
<node text="" content-desc="" class="android.widget.FrameLayout" bounds="[0,0][1080,2400]" clickable="false">
<node text="LINE" content-desc="" class="android.widget.TextView" bounds="[40,300][240,420]" clickable="true"/>
<node text="" content-desc="YouTube" class="android.widget.TextView" bounds="[280,300][480,420]" clickable="true"/>
<node text="\xe7\x9b\xb8\xe7\xb0\xbf" content-desc="" class="android.widget.TextView" bounds="[520,300][720,420]" clickable="true"/>
</node></hierarchy>"""
UI_LINE = UI_HOME.replace(b'text="LINE"', b'text="\xe8\x81\x8a\xe5\xa4\xa9"')


class FakeAdb:
    def __init__(self):
        self.calls = []
        self.devices = "List of devices attached\nR5CT123 device product:x model:SM_S918B device:y\n"
        self.screen = UI_HOME
        self.front = "com.sec.android.app.launcher"

    def __call__(self, cmd, timeout):
        args = cmd[cmd.index("-s") + 2:] if "-s" in cmd else cmd[1:]
        self.calls.append(args)
        joined = " ".join(args)
        if args[:1] == ["devices"]:
            return 0, self.devices.encode()
        if "dumpsys battery" in joined:
            return 0, b"  status: 2\n  level: 76\n"
        if "dumpsys window" in joined:
            return 0, f"  mCurrentFocus=Window{{1a2b u0 {self.front}/x.Main}}\n".encode()
        if "uiautomator dump" in joined:
            return 0, b"UI hierchary dumped"
        if args[:2] == ["exec-out", "cat"]:
            return 0, self.screen
        if "input tap" in joined:
            self.screen = UI_LINE
            return 0, b""
        if "monkey" in joined:
            self.front = args[args.index("-p") + 1]
            return 0, b"Events injected: 1"
        if "input keyevent" in joined or "input text" in joined:
            return 0, b""
        return 1, b"unknown"


@pytest.fixture
def adb(monkeypatch):
    fake = FakeAdb()
    monkeypatch.setattr(android, "adb_path", lambda: "C:/fake/adb.exe")
    monkeypatch.setitem(android._RUNNER, "run", fake)
    monkeypatch.setattr(android.time, "sleep", lambda s: None)
    return fake


def test_the_one_ready_phone_and_what_to_do_otherwise(adb):
    assert android.the_phone() == "R5CT123"
    assert android.devices()[0]["model"] == "SM S918B"
    adb.devices = "List of devices attached\nR5CT123 unauthorized\n"
    with pytest.raises(android.PhoneError) as e:
        android.the_phone()
    assert e.value.reason == "phone_unauthorized" and "允許" in e.value.message
    adb.devices = "List of devices attached\n"
    with pytest.raises(android.PhoneError) as e:
        android.the_phone()
    assert e.value.reason == "no_phone" and "USB 偵錯" in e.value.message


def test_the_screen_is_read_by_name_and_a_tap_is_checked(adb):
    names = [c["name"] for c in android.controls("R5CT123")]
    assert names == ["LINE", "YouTube", "相簿"]
    r = android.tap_named("R5CT123", "LINE")
    assert r == {"tapped": "LINE", "changed": True}
    assert ["shell", "input", "tap", "140", "360"] in adb.calls
    with pytest.raises(android.PhoneError) as e:
        android.tap_named("R5CT123", "設定")
    assert e.value.reason == "not_on_screen"


def test_an_app_is_opened_by_its_everyday_name_and_checked(adb):
    r = android.open_app("R5CT123", "YouTube")
    assert r == {"package": "com.google.android.youtube", "verified": True}
    assert android.package_for("R5CT123", "賴") == "jp.naver.line.android"


def test_chinese_typing_says_it_needs_an_input_app(adb):
    with pytest.raises(android.PhoneError) as e:
        android.type_text("R5CT123", "你好")
    assert e.value.reason == "needs_input_app"
    android.type_text("R5CT123", "hello world")
    assert ["shell", "input", "text", "hello%sworld"] in adb.calls


def test_what_asks_first():
    ask = lambda tool, args: safety.evaluate(tool, args)["requires_confirmation"]
    assert ask("phone_setup", {"action": "install_adb"})
    assert "8 MB" in safety.evaluate("phone_setup", {})["summary"]
    assert not ask("phone_setup", {"action": "connect", "host_port": "192.168.1.2:4444"})
    assert not ask("phone_screen", {}) and not ask("phone_status", {}) and not ask("phone_get_photos", {})
    assert not ask("phone_do", {"action": "open_app", "app": "LINE"})
    assert not ask("phone_do", {"action": "tap", "name": "聊天"})
    assert ask("phone_do", {"action": "tap", "name": "傳送"})
    assert ask("phone_do", {"action": "tap_xy", "x": 10, "y": 20})


def test_the_phone_family_is_chosen_only_for_the_phone():
    fams = lambda m: tool_selection.select_families(m, {}, m)
    assert "phone" in fams("幫我把手機最新的 10 張照片拷到電腦")
    assert "phone" in fams("用手機打開 LINE")
    assert "phone" not in fams("幫我查一下我的手機號碼要怎麼改")
    assert "phone" not in fams("這個網站的手機版排版跑掉了")


def test_the_tools_report_without_a_phone(monkeypatch):
    from app.tools import phone

    monkeypatch.setattr(android, "adb_path", lambda: "")
    monkeypatch.setattr(android, "install_state", lambda: "not_installed")
    r = phone._status({})
    assert r.success and "adb" in r.summary and "USB 偵錯" in r.data["how_to_connect"]
    r = phone._screen({})
    assert not r.success and r.error_type == "adb_missing"
