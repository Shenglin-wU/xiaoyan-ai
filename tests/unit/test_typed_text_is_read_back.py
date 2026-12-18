"""Typing said success from "n characters were sent", which is not evidence.

Read-back closes that, but the first version of it read whatever the SYSTEM had
focused — so a probe whose keystrokes went to another window entirely still came
back verified: the text had landed somewhere, and that was read as having landed
in the field. The check is bound to the target window now.

Real-machine: typed into a throwaway Notepad, read back 10 characters, typed the
same text again and read back 10 — not 20. And with focus outside the target the
result is focus_outside_target, not success.
"""

from __future__ import annotations

from app.browser import existing_browser_executor as executor


def _bridge(monkeypatch, payload):
    from app.browser import windows_uia_bridge

    monkeypatch.setattr(windows_uia_bridge, "focused_value", lambda w=None: payload)


def test_the_value_that_came_back_is_the_evidence(monkeypatch):
    _bridge(monkeypatch, {"available": True, "value": "台灣房市 2026 走勢", "role": "edit"})
    monkeypatch.setattr(executor.keyboard, "send_text_guarded",
                        lambda t, interval=0.0, window=None, guard=None: (len(t), ""))
    monkeypatch.setattr(executor.keyboard, "press_key", lambda k: True)

    result = executor.type_text("台灣房市 2026 走勢")
    assert result["success"] is True and result["verified"] is True


def test_focus_outside_the_target_window_is_not_success(monkeypatch):
    """The text landed somewhere. Somewhere is not the field."""
    _bridge(monkeypatch, {"available": False, "reason": "focus_outside_target", "value": ""})
    monkeypatch.setattr(executor.keyboard, "send_text_guarded",
                        lambda t, interval=0.0, window=None, guard=None: (len(t), ""))
    monkeypatch.setattr(executor.keyboard, "press_key", lambda k: True)

    result = executor.type_text("台灣房市")
    assert result["success"] is True, "characters were sent"
    assert result["verified"] is False
    assert result["verification"]["reason"] == "focus_outside_target"


def test_a_field_that_exposes_no_value_is_unobserved_not_failed(monkeypatch):
    """A contenteditable box often has no Value pattern. Failing to observe the
    typing must not read as the typing having failed, nor as success."""
    _bridge(monkeypatch, {"available": True, "value": "", "role": "edit"})
    monkeypatch.setattr(executor.keyboard, "send_text_guarded",
                        lambda t, interval=0.0, window=None, guard=None: (len(t), ""))
    monkeypatch.setattr(executor.keyboard, "press_key", lambda k: True)

    result = executor.type_text("測試")
    assert result["verified"] is False
    assert result["verification"]["reason"] == "field_exposes_no_value"


def test_a_different_value_in_the_field_is_a_mismatch(monkeypatch):
    _bridge(monkeypatch, {"available": True, "value": "別的東西", "role": "edit"})
    monkeypatch.setattr(executor.keyboard, "send_text_guarded",
                        lambda t, interval=0.0, window=None, guard=None: (len(t), ""))
    monkeypatch.setattr(executor.keyboard, "press_key", lambda k: True)

    assert executor.type_text("測試")["verification"]["reason"] == "value_mismatch"


def test_nothing_sent_is_never_verified(monkeypatch):
    _bridge(monkeypatch, {"available": True, "value": "殘留的舊值", "role": "edit"})
    monkeypatch.setattr(executor.keyboard, "send_text_guarded",
                        lambda t, interval=0.0, window=None, guard=None: (0, ""))
    monkeypatch.setattr(executor.keyboard, "press_key", lambda k: True)

    result = executor.type_text("")
    assert result["success"] is False and result["verified"] is False
