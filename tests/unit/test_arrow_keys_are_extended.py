"""The arrow / Home / End / PgUp / PgDn / Insert / Delete keys go out as EXTENDED keys (2026-12-07).

Measured on this machine in an isolated field of its own: without the flag, with NumLock on,
the driver's ↓ arrived as 「2」 (keycode 50) and Facebook's category search read 「軟體2」; with
the flag it arrives as Down (keycode 40) whether NumLock is on or off. No key is sent here."""

from __future__ import annotations

from app.desktop.drivers import keyboard
from app.runtime import input_gate


def _sent(monkeypatch, key: str) -> list[tuple[int, int]]:
    events: list[tuple[int, int]] = []
    monkeypatch.setattr(keyboard, "_AVAILABLE", True)
    real = keyboard._key_event

    def record(ctypes, INPUT, KEYBDINPUT, vk=0, scan=0, flags=0):
        events.append((vk, flags))
        return real(ctypes, INPUT, KEYBDINPUT, vk, scan, flags)

    monkeypatch.setattr(keyboard, "_key_event", record)
    monkeypatch.setattr(input_gate, "dispatch", lambda kind, detail, fn, sent_ok=None: len(events))
    assert keyboard.press_key(key) is True
    return events


def test_arrows_and_the_navigation_keys_carry_the_extended_flag_down_and_up(monkeypatch):
    for key, vk in (("down", 0x28), ("ArrowDown", 0x28), ("up", 0x26), ("left", 0x25), ("right", 0x27),
                    ("home", 0x24), ("end", 0x23), ("pageup", 0x21), ("pagedown", 0x22),
                    ("insert", 0x2D), ("delete", 0x2E)):
        ev = _sent(monkeypatch, key)
        assert ev == [(vk, keyboard.KEYEVENTF_EXTENDEDKEY),
                      (vk, keyboard.KEYEVENTF_EXTENDEDKEY | keyboard.KEYEVENTF_KEYUP)], key


def test_other_keys_are_sent_as_before(monkeypatch):
    for key, vk in (("enter", 0x0D), ("tab", 0x09), ("escape", 0x1B), ("space", 0x20), ("a", 0x41), ("2", 0x32)):
        assert _sent(monkeypatch, key) == [(vk, 0), (vk, keyboard.KEYEVENTF_KEYUP)], key


def test_a_combo_marks_only_its_navigation_key(monkeypatch):
    ev = _sent(monkeypatch, "shift+end")
    assert ev == [(0x10, 0), (0x23, keyboard.KEYEVENTF_EXTENDEDKEY),
                  (0x23, keyboard.KEYEVENTF_EXTENDEDKEY | keyboard.KEYEVENTF_KEYUP), (0x10, keyboard.KEYEVENTF_KEYUP)]
