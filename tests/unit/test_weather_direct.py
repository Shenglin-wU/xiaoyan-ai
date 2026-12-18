from __future__ import annotations

from app.agent import weather_direct
from app.tools.results import ToolResult


def test_weather_direct_calls_weather_tool(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(success=True, summary="桃園今天多雲。", verified=True)

    monkeypatch.setattr(weather_direct.registry, "dispatch", fake_dispatch)
    env = weather_direct.maybe_handle("幫我查桃園天氣", "weather-1")

    assert env is not None
    assert env["meta"]["reason"] == "weather_direct"
    assert calls == [("weather", {"location": "桃園", "days": 3})]


def test_weather_direct_ignores_non_weather():
    assert weather_direct.maybe_handle("幫我整理成 PDF", "weather-2") is None


def test_weather_direct_parses_taiwan_rain_question_without_trailing_verb(monkeypatch):
    calls = []

    def fake_dispatch(name, args):
        calls.append((name, args))
        return ToolResult(
            success=True,
            summary="full forecast",
            verified=True,
            data={"days": [
                {"date": "2026-07-16", "condition": "晴", "temp_min": 27,
                 "temp_max": 34, "rain_prob": 10},
                {"date": "2026-07-17", "condition": "午後雷雨", "temp_min": 26,
                 "temp_max": 32, "rain_prob": 70},
            ]},
        )

    monkeypatch.setattr(weather_direct.registry, "dispatch", fake_dispatch)

    env = weather_direct.maybe_handle("明天台北會下雨嗎？", "weather-rain")

    assert env is not None
    assert calls == [("weather", {"location": "台北", "days": 3})]
    assert env["meta"]["day_offset"] == 1
    assert "台北明天" in env["friendly_message"]
    assert "午後雷雨" in env["friendly_message"]
    assert "晴" not in env["friendly_message"]


def test_weather_direct_understands_degrees_and_umbrella_phrasing(monkeypatch):
    calls = []
    monkeypatch.setattr(
        weather_direct.registry,
        "dispatch",
        lambda name, args: calls.append((name, args)) or ToolResult(
            success=True, summary="forecast", verified=True,
        ),
    )

    first = weather_direct.maybe_handle("桃園明天幾度？", "weather-temp")
    second = weather_direct.maybe_handle("楊梅需要帶傘嗎？", "weather-umbrella")

    assert first is not None and second is not None
    assert calls[0] == ("weather", {"location": "桃園", "days": 3})
    assert calls[1] == ("weather", {"location": "楊梅", "days": 3})


def test_weather_direct_understands_weekend_outing_question(monkeypatch):
    calls = []
    days = [
        {"date": "2026-07-16", "condition": "晴", "temp_min": 27,
         "temp_max": 34, "rain_prob": 10},
        {"date": "2026-07-17", "condition": "多雲", "temp_min": 27,
         "temp_max": 33, "rain_prob": 20},
        {"date": "2026-07-18", "condition": "午後雷陣雨", "temp_min": 26,
         "temp_max": 32, "rain_prob": 70},
        {"date": "2026-07-19", "condition": "陰時多雲", "temp_min": 26,
         "temp_max": 31, "rain_prob": 40},
        {"date": "2026-07-20", "condition": "晴", "temp_min": 27,
         "temp_max": 34, "rain_prob": 10},
        {"date": "2026-07-21", "condition": "晴", "temp_min": 27,
         "temp_max": 34, "rain_prob": 10},
        {"date": "2026-07-22", "condition": "晴", "temp_min": 27,
         "temp_max": 34, "rain_prob": 10},
    ]

    monkeypatch.setattr(
        weather_direct.registry,
        "dispatch",
        lambda name, args: calls.append((name, args)) or ToolResult(
            success=True, summary="forecast", verified=True, data={"days": days},
        ),
    )

    env = weather_direct.maybe_handle("這週末台中適合出門嗎？", "weather-weekend")

    assert env is not None
    assert calls[0][0] == "weather"
    assert calls[0][1]["location"] == "台中"
    assert calls[0][1]["days"] >= 3
    assert env["meta"]["reason"] == "weather_direct"
    assert env["meta"]["day_offsets"]
    assert "台中" in env["friendly_message"]


def test_weather_direct_uses_explicitly_saved_default_region(monkeypatch):
    calls = []
    monkeypatch.setattr(weather_direct.database, "get_setting",
                        lambda key, default="": "桃園市楊梅區" if key == "user_default_region" else default)
    monkeypatch.setattr(
        weather_direct.registry,
        "dispatch",
        lambda name, args: calls.append((name, args)) or ToolResult(
            success=True, summary="forecast", verified=True,
        ),
    )

    env = weather_direct.maybe_handle("明天天氣如何？", "weather-default")

    assert env is not None
    assert calls == [("weather", {"location": "桃園市楊梅區", "days": 3})]


def test_possessive_tail_is_not_part_of_the_location():
    """「查台北的天氣」 left 「台北的」 and sent that straight to geocoding."""
    assert weather_direct._location("查台北的天氣") == "台北"
    assert weather_direct._location("今天台北天氣如何？") == "台北"
    assert weather_direct._location("查一下楊梅今天天氣") == "楊梅"
