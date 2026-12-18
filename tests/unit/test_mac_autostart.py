"""macOS 開機自動啟動(launchd LaunchAgent)的離線測試:plist 內容與平台分派。
真機(launchctl load)行為需在 Mac 上驗證。"""
from __future__ import annotations

import sys

from app.runtime import service_manager as sm


def test_plist_is_wellformed_and_runs_supervisor():
    p = sm.build_launch_agent_plist(python="/proj/.venv/bin/python", project_root="/proj",
                                    log_path="/proj/log.out")
    assert p.startswith("<?xml")
    assert f"<string>{sm.MAC_LABEL}</string>" in p
    assert "app.runtime.supervisor" in p
    assert "/proj/.venv/bin/python" in p
    assert "<key>RunAtLoad</key><true/>" in p
    assert "KeepAlive" not in p          # supervisor 自己管理重啟,不要 launchd 也重啟(避免雙重)


def test_mac_agent_path_location():
    p = str(sm.mac_launch_agent_path()).replace("\\", "/")
    assert p.endswith("/Library/LaunchAgents/com.xiaoyan.supervisor.plist")


def test_venv_python_per_os(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert str(sm._venv_python()).replace("\\", "/").endswith("/.venv/bin/python")
    monkeypatch.setattr(sys, "platform", "win32")
    assert "Scripts" in str(sm._venv_python())


def test_install_autostart_dispatch(monkeypatch):
    calls = {}

    def fake_mac():
        calls["mac"] = True
        return {"ok": True}

    monkeypatch.setattr(sm, "_mac_install_autostart", fake_mac)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert sm.install_autostart()["ok"] and calls.get("mac")


def test_autostart_unsupported_on_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    r = sm.install_autostart()
    assert r["ok"] is False and r["reason"] == "autostart_unsupported_on_this_os"
    assert sm.is_autostart_enabled() is False


def test_windows_schtasks_args_unchanged():
    args = sm.build_schtasks_create_args()
    assert args[:3] == ["schtasks", "/create", "/tn"] and "/sc" in args and "onlogon" in args
    assert "XiaoyanLauncher.pyw" in args[args.index("/tr") + 1]
