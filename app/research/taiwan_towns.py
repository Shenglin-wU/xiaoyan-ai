"""Which county a Taiwanese town/district belongs to (official list, bundled).

「幫我找湖口鄉成功路周邊的透天成交價」 names no county, and the official price files are
per county - so 湖口鄉 has to resolve to 新竹縣 before anything can be looked up. Eight
names belong to more than one county (大安區 in 臺北市 and 臺中市, 中正區/中山區/信義區 in
臺北市 and 基隆市, 南區 in 臺中市 and 臺南市, 北區 also in 新竹市, 東區 in 臺中市/臺南市/
嘉義市/新竹市, 西區 in 臺中市 and 嘉義市); those are reported as ambiguous and never
guessed. 新竹市 and 嘉義市 were first stored as one 'town' named after themselves, so
「西區」 resolved to 臺中市 without asking and 香山區 did not resolve at all.

Source: api.nlsc.gov.tw ListCounty / ListTown (內政部國土測繪中心), fetched once into
data/taiwan_towns.json - the list changes at most when a municipality is reorganised.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).resolve().parent / "data" / "taiwan_towns.json"


@lru_cache(maxsize=1)
def _payload() -> dict:
    try:
        return json.loads(_DATA.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - without the file every answer is 「unknown」
        return {"counties": [], "towns": {}, "ambiguous": {}}


def counties() -> list[str]:
    return list(_payload().get("counties") or [])


def county_of(town: str) -> tuple[str, list[str]]:
    """(county, choices). A town in two counties returns ("", [both]); unknown ("", [])."""
    name = (town or "").strip()
    if not name:
        return "", []
    both = (_payload().get("ambiguous") or {}).get(name)
    if both:
        return "", list(both)
    county = (_payload().get("towns") or {}).get(name, "")
    return county, ([county] if county else [])


def is_town(name: str) -> bool:
    name = (name or "").strip()
    return bool(name) and (name in (_payload().get("towns") or {})
                           or name in (_payload().get("ambiguous") or {}))
