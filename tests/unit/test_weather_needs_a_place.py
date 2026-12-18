"""「看天氣」 with no place and no known home (owner's machine, 2026-10-15).

The shortcut read 「看」 as a place and asked 「你說的是哪一區呢？」; once that was fixed,
the model answered with Taipei's weather - a guess said as a fact, since no default
region had ever been set. A verb left over is not a place; with nowhere known, ask.
"""

from __future__ import annotations

import pytest

from app.agent import router, weather_direct


@pytest.mark.parametrize("ask", ["看天氣", "查天氣", "問天氣", "想知道天氣", "看看天氣"])
def test_a_verb_left_over_is_not_a_place(monkeypatch, ask):
    monkeypatch.setattr(weather_direct, "_home_region", lambda: "桃園市楊梅區")
    assert weather_direct._location(ask) == "桃園市楊梅區"


@pytest.mark.parametrize("ask,place", [("台北天氣", "台北"), ("查台北的天氣", "台北"),
                                       ("高雄明天會下雨嗎", "高雄")])
def test_a_named_place_still_wins(monkeypatch, ask, place):
    monkeypatch.setattr(weather_direct, "_home_region", lambda: "桃園市楊梅區")
    assert weather_direct._location(ask) == place


def test_nowhere_known_asks_where(monkeypatch):
    monkeypatch.setattr(weather_direct, "_home_region", lambda: "")
    monkeypatch.setattr(router, "_talked_recently", lambda cid, minutes=30: False)
    env = weather_direct.maybe_handle("看天氣", "weather-fresh")
    assert env["meta"]["reason"] == "weather_needs_place"
    assert "我住" in env["friendly_message"], "says how to make 小言 remember"


def test_right_after_a_conversation_the_model_reads_the_context(monkeypatch):
    monkeypatch.setattr(weather_direct, "_home_region", lambda: "")
    monkeypatch.setattr(router, "_talked_recently", lambda cid, minutes=30: True)
    assert weather_direct.maybe_handle("看天氣", "weather-follow-up") is None


def test_a_known_home_is_used_without_asking(monkeypatch):
    seen = {}

    class _Ok:
        success = True
        data = {"location": "桃園市楊梅區", "days": []}
        executed = verified = True
        verification_evidence = []
        error_type = error_message = ""

    monkeypatch.setattr(weather_direct, "_home_region", lambda: "桃園市楊梅區")
    monkeypatch.setattr(weather_direct.registry, "dispatch",
                        lambda name, args: seen.update(name=name, args=args) or _Ok())
    monkeypatch.setattr(weather_direct, "_focused_summary", lambda *a, **k: "楊梅今天晴")
    env = weather_direct.maybe_handle("看天氣", "weather-home")
    assert seen["args"]["location"] == "桃園市楊梅區"
    assert env["friendly_message"] == "楊梅今天晴"
