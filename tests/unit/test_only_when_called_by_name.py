"""A command calls the name, unless the voiceprint is sure it is the owner.

There were two menu switches - 「只聽叫我名字的話」 and 「我說話不用叫名字」 - and
the owner pointed out they contradicted each other once the voiceprint decided
it. The orb always requires the name; a voiceprint-verified owner is the exception.
"""
from __future__ import annotations

import pathlib

from app.orb import voice_native as V

SOURCE = pathlib.Path("app/orb/app.py").read_text(encoding="utf-8")


def test_the_orb_always_requires_the_name():
    assert "require_wake=lambda: True" in SOURCE
    # A NativeVoice built without the orb keeps the module default.
    assert V.REQUIRE_WAKE_EACH_TURN is False


def test_the_two_contradicting_switches_are_gone():
    assert "只聽叫我名字的話" not in SOURCE
    assert "我說話不用叫名字" not in SOURCE
    assert "require_wake" not in SOURCE.replace("require_wake=lambda: True", "")


def test_the_setting_is_read_live(tmp_path):
    wanted = {"on": True}
    voice = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "小言", lambda s: None,
                          require_wake=lambda: wanted["on"])
    assert voice._require_wake() is True
    wanted["on"] = False
    assert voice._require_wake() is False


def test_a_broken_setting_keeps_the_safe_answer(tmp_path):
    voice = V.NativeVoice(str(tmp_path), "", lambda t: None, lambda: "小言", lambda s: None,
                          require_wake=lambda: 1 / 0)
    assert voice._require_wake() is True
