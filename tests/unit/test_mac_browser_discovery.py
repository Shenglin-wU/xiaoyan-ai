"""macOS 瀏覽器探索(純函式,不碰真的檔案系統/使用者資料)的離線測試。"""
from __future__ import annotations

from app.browser import system_browser_discovery as D


def test_mac_discover_shape_and_running(monkeypatch):
    # 假裝 Safari 與 Chrome 有裝(其他沒裝),Chrome 視窗正在跑
    monkeypatch.setattr(D.Path, "exists",
                        lambda self: ("Safari.app" in str(self)) or ("Google Chrome.app" in str(self)))
    windows = [{"app_name": "Google Chrome", "title": "YouTube"}]
    out = D._mac_discover_all(default_key="safari", windows=windows)

    by = {b["browser"]: b for b in out["browsers"]}
    assert by["safari"]["is_installed"] and by["chrome"]["is_installed"]
    assert not by["firefox"]["is_installed"]
    assert by["safari"]["is_default"] and not by["chrome"]["is_default"]
    assert by["chrome"]["is_running"] and by["chrome"]["window_title"] == "YouTube"
    assert not by["safari"]["is_running"]
    # 相同形狀:default_browser / installed / running
    assert out["default_browser"] == "safari"
    assert {b["browser"] for b in out["installed"]} == {"safari", "chrome"}
    assert [b["browser"] for b in out["running"]] == ["chrome"]
    # 不外流使用者資料:profile_path 一律空
    assert all(b["profile_path"] == "" for b in out["browsers"])


def test_mac_bundle_map():
    assert D._MAC_BUNDLE_TO_KEY["com.google.chrome"] == "chrome"
    assert D._MAC_BUNDLE_TO_KEY["com.apple.safari"] == "safari"
    assert D._MAC_BUNDLE_TO_KEY["com.microsoft.edgemac"] == "edge"


def test_discover_all_dispatches_to_mac(monkeypatch):
    monkeypatch.setattr(D.sys, "platform", "darwin")
    monkeypatch.setattr(D, "_mac_default_browser", lambda: "chrome")
    monkeypatch.setattr(D, "_running_windows", lambda: [])
    monkeypatch.setattr(D.Path, "exists", lambda self: "Google Chrome.app" in str(self))
    out = D.discover_all()
    assert out["default_browser"] == "chrome"
    assert [b["browser"] for b in out["installed"]] == ["chrome"]
