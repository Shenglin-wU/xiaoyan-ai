"""小言 could type into LINE and press Enter, and the message was sent with no question.

Sending to another person is an outward action; the browser side already gates
publishing. The desktop side now stops at the same point: Enter (or text with a
line break) while a chat app is in front asks first.
"""
from __future__ import annotations

from app.agent import safety


def test_enter_in_line_asks_first(monkeypatch):
    monkeypatch.setattr(safety, "_foreground_process", lambda: "line.exe")
    verdict = safety.evaluate("desktop_press_key", {"key": "Enter"})
    assert verdict["requires_confirmation"] and verdict["reason"] == "send_message_in_chat_app"
    assert "LINE" in verdict["summary"]
    assert safety.evaluate("desktop_press_key", {"key": "ctrl+enter"})["requires_confirmation"]


def test_text_with_a_line_break_in_a_chat_app_asks_first(monkeypatch):
    monkeypatch.setattr(safety, "_foreground_process", lambda: "telegram.exe")
    assert safety.evaluate("desktop_type_text", {"text": "你好\n"})["reason"] == "send_message_in_chat_app"
    assert safety.evaluate("desktop_type_text", {"text": "你好"}).get("reason") != "send_message_in_chat_app"


def test_enter_elsewhere_is_ordinary(monkeypatch):
    monkeypatch.setattr(safety, "_foreground_process", lambda: "notepad.exe")
    assert safety.evaluate("desktop_press_key", {"key": "Enter"}).get("reason") != "send_message_in_chat_app"
    monkeypatch.setattr(safety, "_foreground_process", lambda: "line.exe")
    assert safety.evaluate("desktop_press_key", {"key": "Tab"}).get("reason") != "send_message_in_chat_app"
