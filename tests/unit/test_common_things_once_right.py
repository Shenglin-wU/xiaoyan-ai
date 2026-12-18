"""Common things done right the first time (owner, 2026-11-15: 「常用的事要快、要一次做對」).

Measured by putting everyday sentences to the real model: 「今天天氣怎麼樣」 took 21 s and
ended 「部分完成」 - the forecast service was slow, the model filled in 台北 for someone who
lives in 楊梅, the tool refused a place nobody had named, and the answer came from a web
search for 台北."""
from __future__ import annotations

from app.tools import weather


def test_no_place_said_is_the_place_the_owner_lives(monkeypatch):
    asked = []
    monkeypatch.setattr(weather, "_home_region", lambda: "桃園市楊梅區")
    monkeypatch.setattr(weather, "_owner_named", lambda loc: "楊梅" in loc)
    monkeypatch.setattr(weather.wx, "source_resting", lambda: False)
    monkeypatch.setattr(weather.wx, "lookup", lambda loc, days=3: asked.append(loc) or {"ok": False, "error": "x"})
    monkeypatch.setattr(weather, "_taiwan_web_forecast", lambda loc, timeout_s=0.8: None)
    for given in ("", "台北"):
        out = weather._weather({"location": given})
        assert not out.success and asked[-1] == "桃園市楊梅區"
        assert "楊梅" in out.error_message


def test_with_no_home_region_a_place_nobody_named_is_still_asked_about(monkeypatch):
    monkeypatch.setattr(weather, "_home_region", lambda: "")
    monkeypatch.setattr(weather, "_owner_named", lambda loc: False)
    out = weather._weather({"location": "台北"})
    assert not out.success and out.error_type == "location_not_said"
    assert weather._weather({"location": ""}).error_type == "no_location"


def test_the_place_used_is_said(monkeypatch):
    monkeypatch.setattr(weather, "_home_region", lambda: "桃園市楊梅區")
    monkeypatch.setattr(weather.wx, "source_resting", lambda: False)
    monkeypatch.setattr(weather.wx, "lookup", lambda loc, days=3: {"ok": True, "location": loc})
    monkeypatch.setattr(weather, "_summarize", lambda res: "今天晴。")
    out = weather._weather({"location": ""})
    assert out.success and out.summary == "你沒說哪裡，我查的是你住的桃園市楊梅區。今天晴。"
