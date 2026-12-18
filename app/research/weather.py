"""Direct weather lookup via Open-Meteo (open-source, free, NO API key).

Turns 「明天楊梅下雨嗎」 into a sub-second structured forecast instead of opening a browser
to look at Google (~16s). Two HTTP calls at most (geocode + forecast) through the project's
Avast-safe HTTP client; Taiwan place names resolve via the baked gazetteer first (so 楊梅
is the RIGHT 楊梅), falling back to Open-Meteo geocoding for anywhere else.

Honest: a place we can't resolve returns {"ok": False, "error": "location_not_found"}; an
unreachable source returns {"ok": False, "error": "weather_source_unreachable"} — never a
fabricated forecast. `fetch` is injectable so the logic is unit-tested offline.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from app.logging_setup import get_logger
from app.research import tw_places

logger = get_logger("app.research.weather")

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TIMEZONE = "Asia/Taipei"

# WMO weather codes → 繁體中文 condition (the common ones).
_WMO: dict[int, str] = {
    0: "晴", 1: "大致晴朗", 2: "局部多雲", 3: "陰",
    45: "有霧", 48: "霧凇",
    51: "毛毛雨", 53: "毛毛雨", 55: "毛毛雨（較大）",
    56: "凍毛雨", 57: "凍毛雨",
    61: "小雨", 63: "中雨", 65: "大雨",
    66: "凍雨", 67: "凍雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "陣雨", 81: "陣雨", 82: "強陣雨",
    85: "陣雪", 86: "陣雪",
    95: "雷雨", 96: "雷雨夾冰雹", 99: "雷雨夾冰雹",
}
_WEEKDAY = ("一", "二", "三", "四", "五", "六", "日")


def condition(code: Any) -> str:
    try:
        return _WMO.get(int(code), "天氣狀況不明")
    except Exception:  # noqa: BLE001
        return "天氣狀況不明"


Fetch = Callable[[str, dict], dict]

# The forecast service did not answer a moment ago: for a little while it is not asked
# again. One request waits three seconds for it; the same turn handed to the model asks
# again, and each morning job asks too - every one of them waited the three seconds.
DOWN_REST_S = 120.0
_DOWN_UNTIL = 0.0


def source_resting() -> bool:
    import time

    return time.monotonic() < _DOWN_UNTIL


def _note_down(down: bool) -> None:
    global _DOWN_UNTIL
    import time

    _DOWN_UNTIL = time.monotonic() + DOWN_REST_S if down else 0.0


def _default_fetch(url: str, params: dict) -> dict:
    from app.providers import http_client_factory

    # Weather is an interactive L1 route. A stalled forecast source must fail
    # quickly instead of consuming the entire user-visible task budget.
    with http_client_factory.make_httpx_client(timeout=3.0) as c:
        r = c.get(url, params=params)
        r.raise_for_status()
        return r.json()


def resolve_location(name: str, *, fetch: Optional[Fetch] = None) -> Optional[dict]:
    """Resolve a place name → {name, latitude, longitude, source}. Taiwan gazetteer first
    (accurate + instant), else Open-Meteo geocoding preferring a Taiwan result."""
    hit = tw_places.lookup(name)
    if hit:
        return {"name": hit[0], "latitude": hit[1], "longitude": hit[2],
                "source": "tw_gazetteer", "country": "TW"}
    get = fetch or _default_fetch
    data = get(GEOCODE_URL, {"name": (name or "").strip(), "count": 10,
                             "language": "zh", "format": "json"})
    results = data.get("results") or []
    if not results:
        return None
    tw = [r for r in results if _is_taiwan_hit(r)]
    if tw:
        best = tw[0]
        return {"name": best.get("name") or name, "latitude": best["latitude"],
                "longitude": best["longitude"], "source": "open_meteo_geocode",
                "country": "TW"}
    # Only somewhere abroad has this name. It used to come back under the name that was
    # asked, so 「楊梅」 read as a Taiwanese forecast for 广东. Say where it is instead.
    best = results[0]
    country = str(best.get("country") or best.get("country_code") or "國外").strip()
    place = str(best.get("name") or name).strip()
    return {"name": f"{place}（{country}）", "latitude": best["latitude"],
            "longitude": best["longitude"], "source": "open_meteo_geocode",
            "country": best.get("country_code"), "outside_taiwan": True}


def _is_taiwan_hit(result: dict) -> bool:
    """A geocoder hit in Taiwan: its country code says so, or - when it has none - its
    coordinates fall inside Taiwan. The box alone is not enough: it also covers 廈門."""
    code = str(result.get("country_code") or "").upper()
    if code:
        return code == "TW"
    try:
        return tw_places.in_taiwan(float(result["latitude"]), float(result["longitude"]))
    except (KeyError, TypeError, ValueError):
        return False


def forecast(latitude: float, longitude: float, *, days: int = 3,
             fetch: Optional[Fetch] = None) -> dict:
    """Raw daily forecast block from Open-Meteo."""
    get = fetch or _default_fetch
    days = max(1, min(7, int(days)))
    data = get(FORECAST_URL, {
        "latitude": latitude, "longitude": longitude,
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
        "timezone": TIMEZONE, "forecast_days": days})
    return data.get("daily") or {}


def _weekday(date_str: str) -> str:
    try:
        import datetime

        y, m, d = (int(x) for x in date_str.split("-"))
        return _WEEKDAY[datetime.date(y, m, d).weekday()]
    except Exception:  # noqa: BLE001
        return ""


def lookup(name: str, *, days: int = 3, fetch: Optional[Fetch] = None) -> dict:
    """Resolve + forecast in one call. Returns a structured, model-friendly dict:
    {ok, location, source, days:[{date, weekday, temp_max, temp_min, rain_prob, condition}]}
    or {ok: False, error}."""
    try:
        loc = resolve_location(name, fetch=fetch)
    except Exception as e:  # noqa: BLE001
        logger.warning("geocode failed: %s", e)
        return {"ok": False, "error": "weather_source_unreachable"}
    if not loc:
        return {"ok": False, "error": "location_not_found"}
    try:
        days = int(days)                      # a model's 「三天」 is not the service being down
    except (TypeError, ValueError):
        days = 3
    real = fetch is None
    if real and source_resting():
        return {"ok": False, "error": "weather_source_unreachable", "resting": True}
    try:
        daily = forecast(loc["latitude"], loc["longitude"], days=days, fetch=fetch)
    except Exception as e:  # noqa: BLE001
        logger.warning("forecast failed: %s", e)
        if real:
            _note_down(True)
        return {"ok": False, "error": "weather_source_unreachable"}
    if real:
        _note_down(False)
    times = daily.get("time") or []
    if not times:
        return {"ok": False, "error": "weather_source_unreachable"}
    tmax = daily.get("temperature_2m_max") or []
    tmin = daily.get("temperature_2m_min") or []
    pop = daily.get("precipitation_probability_max") or []
    codes = daily.get("weather_code") or []
    out_days = []
    for i, date in enumerate(times):
        out_days.append({
            "date": date,
            "weekday": _weekday(date),
            "temp_max": tmax[i] if i < len(tmax) else None,
            "temp_min": tmin[i] if i < len(tmin) else None,
            "rain_prob": pop[i] if i < len(pop) else None,
            "condition": condition(codes[i]) if i < len(codes) else "",
        })
    return {"ok": True, "location": loc["name"], "source": loc["source"], "days": out_days,
            "outside_taiwan": bool(loc.get("outside_taiwan"))}
