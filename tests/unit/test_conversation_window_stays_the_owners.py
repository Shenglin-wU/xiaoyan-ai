"""The 3-minute conversation window belongs to the owner, not to the room.

On 2026-09-22, with nobody at the desk, 「可以一」 and 「15萬」 were dispatched as
commands at voiceprint scores 0.235 and 0.203, because the window the owner's name
had opened earlier was still counted as an activation for any voice.
"""
from __future__ import annotations

from app.orb.voice_native import _window_is_still_the_owners
from app.voice import voiceprint


def test_a_voice_the_voiceprint_cannot_place_needs_the_name():
    assert _window_is_still_the_owners({"owner": None, "reason": "unsure", "score": 0.203}) is False
    assert _window_is_still_the_owners({"owner": None, "reason": "unsure", "score": 0.235}) is False


def test_the_owner_from_across_the_room_keeps_the_window():
    assert _window_is_still_the_owners(
        {"owner": None, "reason": "unsure", "score": voiceprint.LEARN_FROM}) is True
    assert _window_is_still_the_owners({"owner": True, "reason": "owner", "score": 0.61}) is True


def test_no_voiceprint_in_use_leaves_the_window_alone():
    assert _window_is_still_the_owners({"owner": None}) is True
    assert _window_is_still_the_owners({}) is True


def test_a_room_voice_is_not_let_in_by_saying_the_name(tmp_path, monkeypatch):
    """0.20-0.24 is what the room measured while the owner is 0.45-0.60."""
    from app.voice import voiceprint

    assert voiceprint.LEARN_FROM > 0.24
    assert voiceprint.STRANGER_BELOW < 0.24
