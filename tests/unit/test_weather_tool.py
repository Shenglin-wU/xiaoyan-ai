"""Weather tool + Open-Meteo client + Taiwan gazetteer (offline, injected fetch).

Locks the logic WITHOUT network: place resolution (楊梅 → the RIGHT 楊梅, not 广东), the
forecast shaping, honest failures, and the tool contract through the executor. The REAL
Open-Meteo call lives in tests/integration/test_weather_live.py and records the manifest.
"""

from __future__ import annotations

from app.agent import executor
from app.research import tw_places
from app.research import weather as wx


# ── Taiwan gazetteer: the 楊梅→China bug must be impossible ───────────────────
def test_gazetteer_yangmei_is_taiwan_not_china():
    name, lat, lon = tw_places.lookup("楊梅")
    assert name == "楊梅"
    assert tw_places.in_taiwan(lat, lon)
    assert 24.5 < lat < 25.2 and 120.9 < lon < 121.4   # NOT 广东 (lon ~112)


def test_gazetteer_normalizes_suffix_and_embedded():
    assert tw_places.lookup("台北市")[0] == "台北"
    assert tw_places.lookup("楊梅區")[0] == "楊梅"
    assert tw_places.lookup("桃園市楊梅區")[0] == "楊梅"     # longest embedded key
    assert tw_places.lookup("臺北")[0] == "台北"            # 臺→台
    assert tw_places.lookup("火星") is None                 # unknown → fall back to geocode


def test_all_gazetteer_coords_inside_taiwan():
    for name, (lat, lon) in tw_places.TW_PLACES.items():
        assert tw_places.in_taiwan(lat, lon), f"{name} outside Taiwan: {lat},{lon}"


# ── resolve_location: gazetteer first, then TW-preferred geocoding ───────────
def test_resolve_uses_gazetteer_without_network():
    def _no_fetch(url, params):
        raise AssertionError("should not hit network for a gazetteer place")
    loc = wx.resolve_location("楊梅", fetch=_no_fetch)
    assert loc["source"] == "tw_gazetteer" and loc["country"] == "TW"


def test_resolve_geocode_prefers_taiwan():
    def fetch(url, params):
        return {"results": [
            {"name": "Elsewhere", "latitude": 1.0, "longitude": 2.0, "country_code": "JP"},
            {"name": "Target", "latitude": 24.0, "longitude": 121.0, "country_code": "TW"}]}
    loc = wx.resolve_location("某地", fetch=fetch)
    assert loc["country"] == "TW" and loc["latitude"] == 24.0


# ── lookup: shapes the forecast, maps WMO codes, honest failures ─────────────
def _canned_fetch(geo_results):
    daily = {"time": ["2026-06-26", "2026-06-27"],
             "temperature_2m_max": [30.0, 28.0], "temperature_2m_min": [25.0, 24.0],
             "precipitation_probability_max": [80, 20], "weather_code": [95, 1]}

    def fetch(url, params):
        return {"results": geo_results} if "geocoding" in url else {"daily": daily}
    return fetch


def test_lookup_builds_days_and_conditions():
    # 楊梅 is in the gazetteer → only the forecast call is made
    res = wx.lookup("楊梅", days=2, fetch=_canned_fetch([]))
    assert res["ok"] and res["location"] == "楊梅"
    assert len(res["days"]) == 2
    d0 = res["days"][0]
    assert d0["temp_max"] == 30.0 and d0["rain_prob"] == 80
    assert d0["condition"] == "雷雨"        # WMO 95
    assert res["days"][1]["condition"] == "大致晴朗"   # WMO 1


def test_lookup_location_not_found_is_honest():
    res = wx.lookup("不存在的地方", fetch=_canned_fetch([]))  # geocode returns no results
    assert res["ok"] is False and res["error"] == "location_not_found"


def test_lookup_unreachable_is_honest():
    def boom(url, params):
        raise OSError("network down")
    res = wx.lookup("楊梅", fetch=boom)
    assert res["ok"] is False and res["error"] == "weather_source_unreachable"


# ── tool contract through the executor (handler mocked off network) ──────────
def test_weather_tool_non_taiwan_uses_open_meteo(monkeypatch):
    # A non-Taiwan place uses the fast Open-Meteo path (web search is Taiwan-only).
    monkeypatch.setattr(wx, "lookup", lambda loc, **k: {
        "ok": True, "location": "Tokyo", "source": "open-meteo",
        "days": [{"date": "2026-06-27", "weekday": "六", "temp_max": 28, "temp_min": 24,
                  "rain_prob": 90, "condition": "大雨"}]})
    r = executor.run_tool("weather", {"location": "東京", "days": 1}, confirmed=False)
    assert r.success and r.verified
    assert "open-meteo_forecast" in r.verification_evidence
    assert r.data["location"] == "Tokyo"


def test_weather_tool_taiwan_prefers_gazetteer_structured_forecast(monkeypatch):
    # A Taiwan place resolves through the gazetteer first, so 楊梅 stays Taiwan 楊梅.
    monkeypatch.setattr(wx, "lookup", lambda loc, **k: {
        "ok": True, "location": "楊梅", "source": "tw_gazetteer",
        "days": [{"date": "2026-06-27", "weekday": "六", "temp_max": 28, "temp_min": 24,
                  "rain_prob": 30, "condition": "多雲"}]})
    r = executor.run_tool("weather", {"location": "楊梅", "days": 3}, confirmed=False)
    assert r.success and r.verified
    assert "open-meteo_forecast" in r.verification_evidence
    assert r.data["source"] == "tw_gazetteer"
    assert "多雲" in r.summary


def test_weather_tool_taiwan_falls_back_to_web_search_when_structured_source_down(monkeypatch):
    # Structured source down → fall back to web search, never fail the tool.
    from app.research import web_search as ws

    monkeypatch.setattr(wx, "lookup", lambda loc, **k: {
        "ok": False, "error": "weather_source_unreachable"})
    monkeypatch.setattr(ws, "engine_available", lambda: True)
    monkeypatch.setattr(ws, "search", lambda q, **k: {
        "ok": True, "results": [{"title": "楊梅天氣", "snippet": "明天多雲，降雨機率30%",
                                 "url": "https://example.com/yangmei"}]})
    r = executor.run_tool("weather", {"location": "楊梅", "days": 1}, confirmed=False)
    assert r.success and r.verified
    assert "web_search_taiwan_weather" in r.verification_evidence


def test_weather_tool_no_location_is_honest():
    r = executor.run_tool("weather", {"location": "  "}, confirmed=False)
    assert not r.success and r.error_type == "no_location"


def test_weather_tool_location_not_found(monkeypatch):
    monkeypatch.setattr(wx, "lookup", lambda loc, **k: {"ok": False, "error": "location_not_found"})
    r = executor.run_tool("weather", {"location": "火星基地"}, confirmed=False)
    assert not r.success and r.error_type == "location_not_found"
