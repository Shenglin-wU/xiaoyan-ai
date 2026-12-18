"""A long install keeps going after the reply and says when it is done.

2026-11-02, another computer: 「幫我安裝」 CapCut (a 560 MB installer) held the whole turn
with nothing on screen, and the owner read it as stuck."""

from __future__ import annotations

import threading

from app.system import app_installer
from app.tools import apps


def test_a_quick_install_still_answers_in_the_turn(monkeypatch):
    monkeypatch.setattr(app_installer, "install",
                        lambda pid: {"ok": True, "verified": True, "exit_code": 0, "name": "jq"})
    r = apps._install({"package_id": "jqlang.jq.quick"})
    assert r.success and r.verified and "已安裝「jq」" in r.summary


def test_a_long_install_goes_on_in_the_background_and_tells_when_done(monkeypatch):
    gate = threading.Event()
    told = []
    monkeypatch.setattr(apps, "WAIT_IN_TURN_S", 1.0)
    monkeypatch.setattr(app_installer, "install",
                        lambda pid: gate.wait(5) and {"ok": True, "verified": True, "name": "CapCut"})
    monkeypatch.setattr(app_installer, "details",
                        lambda pid: {"name": "CapCut", "installer_url": "https://example.invalid/c.exe"})
    monkeypatch.setattr(app_installer, "installer_mb", lambda url, **k: 534)
    monkeypatch.setattr(apps, "_tell_when_done",
                        lambda pid, name, conv: (lambda r: told.append((name, r.get("ok")))))
    r = apps._install({"package_id": "ByteDance.CapCut.test", "display_name": "CapCut"})
    assert r.success and not r.verified and r.data["installing"]
    assert "534 MB" in r.summary and "還沒裝好" in r.summary
    assert app_installer.running_install("ByteDance.CapCut.test")
    gate.set()
    for _ in range(50):
        if told:
            break
        threading.Event().wait(0.1)
    assert told == [("CapCut", True)]


def test_asking_again_while_it_installs_joins_the_running_install(monkeypatch):
    gate = threading.Event()
    calls = []
    monkeypatch.setattr(app_installer, "install",
                        lambda pid: calls.append(pid) or gate.wait(5) and {"ok": True})
    a = app_installer.start_install("Some.App.join")
    b = app_installer.start_install("Some.App.join")
    assert a is b
    gate.set()
    a["done"].wait(5)
    assert calls == ["Some.App.join"]
