from __future__ import annotations

import pytest

from app.orb import __main__ as orb_main


def test_windows_entry_forces_exit_after_graceful_main_returns(monkeypatch):
    exits = []
    monkeypatch.setattr(orb_main.os, "name", "nt")
    monkeypatch.setattr(orb_main, "main", lambda: None)
    monkeypatch.setattr(orb_main.os, "_exit", lambda code: exits.append(code))

    orb_main._run()

    assert exits == [0]


def test_non_windows_entry_returns_normally(monkeypatch):
    monkeypatch.setattr(orb_main.os, "name", "posix")
    monkeypatch.setattr(orb_main, "main", lambda: None)
    monkeypatch.setattr(
        orb_main.os,
        "_exit",
        lambda _code: pytest.fail("non-Windows must not force process exit"),
    )

    orb_main._run()
