"""The accuracy benchmark of 2026-11-13 (82 everyday instructions, 79 right): the three misses.

1. 「3萬5打9折是多少」 was answered 27,004.5: an amount typed with figures, 3萬5, was read
   30,005. One digit after a unit is the next place down whether it is written 五 or 5.
2. 「這週末台北會下雨嗎」 and 「幫我查一下明天台中天氣狀況如合」 ended 「查天氣的服務暫時連不上，
   等一下再試。」 - the forecast service timed out all that afternoon. The weather shortcut
   ended the turn there, while the model, handed the same turn, looks the weather up on
   the web. The shortcut now hands the turn over, the forecast service is not asked again
   for a little while (each ask waited three seconds), and the tool's own web search gets
   the time a search takes when nothing was waited for.
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.agent import turn_context, weather_direct
from app.agent.skills import calculate
from app.research import weather as wx
from app.tools import registry, results
from app.tools import weather as weather_tool


@pytest.fixture(autouse=True)
def _the_forecast_service_is_not_resting():
    wx._note_down(False)
    yield
    wx._note_down(False)


# ── amounts typed with figures ───────────────────────────────────────────────

@pytest.mark.parametrize("said, value", [
    ("3萬5", 35000), ("1萬2", 12000), ("2千5", 2500), ("12萬5", 125000), ("2百5", 250),
    ("一萬二", 12000), ("兩千五", 2500),                       # as before
    ("3萬500", 30500), ("3萬05", 30005), ("1萬2千", 12000), ("8萬5千", 85000),
    ("一千零五", 1005), ("3.5萬", 35000),
])
def test_one_digit_after_a_unit_is_the_next_place_down(said, value):
    assert calculate._amount_value(said) == Decimal(value)


def test_the_discount_is_taken_from_the_amount_that_was_meant():
    out = calculate.run("3萬5打9折是多少", "c1")
    assert out and "31,500" in out["friendly_message"] and "27,004" not in out["friendly_message"]


# ── the forecast service does not answer ─────────────────────────────────────

def test_a_service_that_did_not_answer_is_not_asked_again_for_a_while(monkeypatch):
    asked = []

    def down(url, params):
        asked.append(url)
        raise TimeoutError("handshake timed out")

    monkeypatch.setattr(wx, "_default_fetch", down)
    first = wx.lookup("台北")
    assert first == {"ok": False, "error": "weather_source_unreachable"} and len(asked) == 1
    assert wx.source_resting()
    second = wx.lookup("台中")
    assert second["error"] == "weather_source_unreachable" and second.get("resting")
    assert len(asked) == 1                                    # nothing waited for


def test_an_answer_ends_the_rest(monkeypatch):
    wx._note_down(True)
    assert wx.source_resting()
    wx._note_down(False)
    monkeypatch.setattr(wx, "_default_fetch", lambda url, params: {"daily": {
        "time": ["2026-11-14"], "temperature_2m_max": [24], "temperature_2m_min": [19],
        "precipitation_probability_max": [40], "weather_code": [3]}})
    assert wx.lookup("台北")["ok"] and not wx.source_resting()


def test_a_stand_in_source_is_never_rested(monkeypatch):
    """`fetch=` is how the logic is tested offline: its failures mark nothing."""
    def down(url, params):
        raise TimeoutError("x")

    assert wx.lookup("台北", fetch=down)["error"] == "weather_source_unreachable"
    assert not wx.source_resting()


def _named(monkeypatch, text):
    turn_context.set_owner_text(text)
    monkeypatch.setattr(weather_tool, "_owner_named", lambda location: True)


def test_with_the_service_known_down_the_search_gets_the_time_it_takes(monkeypatch):
    from app.research import web_search as ws

    _named(monkeypatch, "明天台中天氣")
    wx._note_down(True)
    waits = []

    def search(query, **kw):
        waits.append(kw.get("timeout_s"))
        return {"ok": True, "results": [{"title": "台中天氣", "snippet": "明天多雲，降雨機率 30%",
                                         "url": "https://example.com/tc"}]}

    monkeypatch.setattr(ws, "engine_available", lambda: True)
    monkeypatch.setattr(ws, "search", search)
    r = weather_tool._weather({"location": "台中", "days": 2})
    assert r.success and "web_search_taiwan_weather" in r.verification_evidence
    assert waits == [4.0]


def test_what_the_tool_says_when_nothing_answers_names_the_way_on(monkeypatch):
    from app.research import web_search as ws

    _named(monkeypatch, "明天台中天氣")
    monkeypatch.setattr(wx, "lookup", lambda loc, **k: {"ok": False, "error": "weather_source_unreachable"})
    monkeypatch.setattr(ws, "engine_available", lambda: False)
    r = weather_tool._weather({"location": "台中", "days": 2})
    assert not r.success and r.error_type == "weather_source_unreachable"
    assert "等一下再試" not in r.error_message
    assert "台中" in r.error_message and "搜尋" in r.error_message
    assert "web_search" not in r.error_message                # people may read it too


def test_the_shortcut_hands_the_turn_to_the_model_when_the_service_is_down(monkeypatch):
    monkeypatch.setattr(registry, "dispatch", lambda name, args: results.fail(
        "weather_source_unreachable", "查天氣的服務暫時連不上。"))
    assert weather_direct.maybe_handle("這週末台北會下雨嗎？", "c1") is None
    assert weather_direct.maybe_handle("幫我查一下明天台中天氣狀況如合", "c1") is None


def test_search_snippets_written_for_the_model_are_not_shown_as_the_forecast(monkeypatch):
    note = "以下是網路搜尋到的『台北』台灣在地天氣資料，已足夠回答，請『直接』用這些資料回答"
    monkeypatch.setattr(registry, "dispatch", lambda name, args: results.ok(
        note, data={"location": "台北", "source": "web_search", "results": []}, verified=True))
    assert weather_direct.maybe_handle("明天台北天氣如何", "c1") is None


def test_a_forecast_is_still_answered_on_the_shortcut(monkeypatch):
    days = [{"date": "2026-11-13", "weekday": "五", "temp_max": 25, "temp_min": 20, "rain_prob": 20, "condition": "多雲"},
            {"date": "2026-11-14", "weekday": "六", "temp_max": 24, "temp_min": 19, "rain_prob": 60, "condition": "陣雨"}]
    monkeypatch.setattr(registry, "dispatch", lambda name, args: results.ok(
        "台北三天預報", data={"location": "台北", "days": days}, verified=True))
    out = weather_direct.maybe_handle("明天台北天氣如何", "c1")
    assert out and out["meta"]["reason"] == "weather_direct"


# --- review before 0.1.94 -------------------------------------------------------------------

def test_a_wrong_argument_is_not_the_service_being_down(monkeypatch):
    """`days: "三天"` from the model raised inside the forecast before any request went out,
    and every weather lookup then reported 「unreachable」 for two minutes."""
    from app.research import weather as wx

    asked = []
    monkeypatch.setattr(wx, "resolve_location", lambda name, fetch=None: {"latitude": 25.0, "longitude": 121.5,
                                                                          "name": "台北"})
    monkeypatch.setattr(wx, "forecast", lambda lat, lon, days=3, fetch=None: asked.append(days) or {"time": []})
    wx._note_down(False)
    wx.lookup("台北", days="三天")
    assert asked == [3] and not wx.source_resting()


@pytest.mark.parametrize("said, answer", [
    ("百分之十的3萬是多少", "3,000"), ("百分之五的120萬是多少", "60,000"), ("15%的3萬5是多少", "5,250"),
    ("15%的3600是多少", "540"), ("5乘3萬5.", "175,000"), ("3萬5加5.", "35,005")])
def test_a_percent_of_an_amount_with_a_unit_and_a_sentence_s_full_stop(said, answer):
    """「百分之十的3萬」 took the 3 and left the 萬 on the hundred (≈ 0, said as the answer);
    「5乘3萬5.」 read 30,005 because the full stop made the 5 two characters long."""
    from app.agent.skills import calculate

    assert calculate.arithmetic(said)[1] == answer
