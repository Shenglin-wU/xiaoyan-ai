"""A place name is read where a real place name stands: 中和 is not inside 「台中和平區」,
新北 is not inside 「新北投」. And a geocoder hit abroad is never passed off as Taiwan.
"""
from __future__ import annotations

import pytest

from app.research import tw_places, weather


@pytest.mark.parametrize("text, key", [
    ("台中和平區", "台中"),         # 和平區 has no row of its own; its county does
    ("臺中市和平區", "台中"),
    ("新北投", "台北"),             # 北投 is in 臺北市, not 新北
    ("新北市板橋區", "板橋"),
    ("桃園市楊梅區", "楊梅"),
    ("中和", "中和"),
    ("楊梅那邊", "楊梅"),
    ("香山區", "新竹"),
])
def test_the_longest_real_place_name_wins(text, key):
    hit = tw_places.lookup(text)
    assert hit is not None and hit[0] == key


def test_an_unknown_place_is_still_unknown():
    assert tw_places.lookup("火星") is None
    assert tw_places.lookup("東京") is None


def _geocode(results):
    def fetch(url, params):
        if url == weather.GEOCODE_URL:
            return {"results": results}
        return {"daily": {"time": ["2026-09-25"], "temperature_2m_max": [30],
                          "temperature_2m_min": [22], "precipitation_probability_max": [10],
                          "weather_code": [1]}}
    return fetch


def test_a_taiwan_hit_is_preferred():
    fetch = _geocode([
        {"name": "某地", "latitude": 34.0, "longitude": 113.0, "country_code": "CN",
         "country": "中國"},
        {"name": "某地", "latitude": 24.5, "longitude": 121.0, "country_code": "TW",
         "country": "台灣"},
    ])
    loc = weather.resolve_location("某地", fetch=fetch)
    assert loc["country"] == "TW" and loc["latitude"] == 24.5


def test_a_foreign_only_hit_says_where_it_is():
    fetch = _geocode([{"name": "某地", "latitude": 23.1, "longitude": 113.3,
                       "country_code": "CN", "country": "中國"}])
    res = weather.lookup("某地", days=1, fetch=fetch)
    assert res["ok"] and res["outside_taiwan"] is True
    assert "中國" in res["location"]


def test_the_taiwan_box_alone_does_not_make_xiamen_taiwanese():
    fetch = _geocode([{"name": "廈門", "latitude": 24.48, "longitude": 118.09,
                       "country_code": "CN", "country": "中國"}])
    loc = weather.resolve_location("廈門", fetch=fetch)
    assert loc.get("outside_taiwan") is True
