"""Reading winget the way it prints on a Chinese Windows, and the install gate."""

from __future__ import annotations

from app.agent import safety
from app.system import app_installer as a

_SEARCH = (
    "名稱                       識別碼                     版本                    相符\n"
    "------------------------------------------------------------------------------------------\n"
    "VLC media player           VideoLAN.VLC               3.0.24                  Moniker: vlc\n"
    "Chrome 遠端桌面            Google.ChromeRemoteDesktop 1.0                     \n"
)


def test_columns_are_cut_by_display_width():
    rows = a._table(_SEARCH)
    assert rows[0][:3] == ["VLC media player", "VideoLAN.VLC", "3.0.24"]
    # A CJK name is two columns per character; cut by characters it spills into the id.
    assert rows[1][0] == "Chrome 遠端桌面" and rows[1][1] == "Google.ChromeRemoteDesktop"


def test_search_keeps_only_real_ids(monkeypatch):
    monkeypatch.setattr(a, "_run", lambda args, timeout=90: (0, _SEARCH))
    found = a.search("vlc")
    assert [p["id"] for p in found] == ["VideoLAN.VLC", "Google.ChromeRemoteDesktop"]


def test_details_read_chinese_and_english_keys(monkeypatch):
    zh = ("找到 VLC media player [VideoLAN.VLC]\n版本: 3.0.24\n發行者: VideoLAN\n"
          "描述：\n  VLC is a free player.\n首頁： https://www.videolan.org/vlc/\n授權: GPL-2.0\n")
    monkeypatch.setattr(a, "_run", lambda args, timeout=90: (0, zh))
    d = a.details("VideoLAN.VLC")
    assert d["name"] == "VLC media player" and d["publisher"] == "VideoLAN"
    assert d["description"] == "VLC is a free player." and d["license"] == "GPL-2.0"
    en = "Found 7-Zip [7zip.7zip]\nVersion: 24.08\nPublisher: Igor Pavlov\nLicense: LGPL\n"
    monkeypatch.setattr(a, "_run", lambda args, timeout=90: (0, en))
    assert a.details("7zip.7zip")["publisher"] == "Igor Pavlov"


def test_ids_are_never_passed_through_unchecked():
    for bad in ("", "x; del *", "a b", "--source msstore", "../evil"):
        assert not a.valid_id(bad)
    assert a.valid_id("VideoLAN.VLC") and a.valid_id("Notepad++.Notepad++")


def test_installed_by_name_when_the_id_differs(monkeypatch):
    calls = []

    def fake(args, timeout=90):
        calls.append(args)
        return (0, "") if "--name" in args else (-1978335212, "")
    monkeypatch.setattr(a, "_run", fake)
    assert a.is_installed("Google.Chrome", "Google Chrome")
    assert any("--name" in c for c in calls)


def test_a_failed_install_says_why(monkeypatch):
    monkeypatch.setattr(a, "details", lambda pid: {"name": "X"})
    states = iter([False, False])
    monkeypatch.setattr(a, "is_installed", lambda pid, name="": next(states))
    monkeypatch.setattr(a, "_run", lambda args, timeout=90: (1223, "使用者取消了作業"))
    r = a.install("Some.App")
    assert not r["ok"] and r["reason"] == "permission_declined"


def test_installing_always_asks_and_reading_never_does():
    v = safety.evaluate("app_install", {"package_id": "VideoLAN.VLC"}, declared_risk="high")
    assert v["requires_confirmation"] and v["risk"] == "high" and "winget" in v["summary"]
    assert not safety.evaluate("app_find", {"query": "vlc"}, declared_risk="low")["requires_confirmation"]
