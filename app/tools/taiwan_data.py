"""台灣在地資料工具 — 免金鑰的官方/公開資料源。

- ``taiwan_earthquake``:台灣周邊近期有感地震(USGS 官方 geojson,免金鑰)。問「最近有沒有地震」
  「台灣地震」直接用這個,不要開瀏覽器。

之後可再擴充(空品/發票對獎等)。中央氣象署颱風/雷雨警報需要免費授權碼(使用者申請後另接)。
"""
from __future__ import annotations

import time

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_USGS = "https://earthquake.usgs.gov/fdsnws/event/1/query"
# 台灣本島中心點 + 半徑,涵蓋台灣及近海(宜蘭/花蓮/台東外海、與那國島一帶)。
_TW_LAT, _TW_LON, _TW_RADIUS_KM = 23.7, 121.0, 450


def _available() -> bool:
    try:
        from app.providers import http_client_factory  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _taiwan_earthquake(payload: dict) -> ToolResult:
    from app.providers import http_client_factory

    try:
        min_mag = float(payload.get("min_magnitude") or 4.0)
    except (TypeError, ValueError):
        min_mag = 4.0
    limit = max(1, min(int(payload.get("limit") or 5), 20))
    params = {"format": "geojson", "minmagnitude": min_mag, "latitude": _TW_LAT,
              "longitude": _TW_LON, "maxradiuskm": _TW_RADIUS_KM,
              "orderby": "time", "limit": limit}
    try:
        with http_client_factory.make_httpx_client(timeout=15.0) as c:
            r = c.get(_USGS, params=params)
        if r.status_code != 200:
            return results.fail("source_unreachable", "查地震的資料源暫時連不上，等一下再試。")
        feats = (r.json() or {}).get("features") or []
    except Exception:  # noqa: BLE001
        return results.fail("source_unreachable", "查地震的資料源暫時連不上，等一下再試。")

    quakes = []
    for f in feats:
        p = f.get("properties") or {}
        geo = ((f.get("geometry") or {}).get("coordinates") or [None, None, None])
        when = p.get("time")
        quakes.append({
            "magnitude": p.get("mag"),
            "place": p.get("place", ""),
            "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(when / 1000)) if when else "",
            "depth_km": geo[2] if len(geo) > 2 else None,
            "url": p.get("url", ""),
        })
    if not quakes:
        return results.ok(
            f"台灣周邊近期沒有規模 {min_mag:g} 以上的地震紀錄。",
            {"count": 0, "min_magnitude": min_mag, "quakes": []},
            executed=True, verified=True, verification_evidence=["usgs_geojson:0"])

    lines = [f"・M{q['magnitude']} {q['place']}（{q['time']}，深度約 {q['depth_km']:.0f} 公里）"
             if q.get("depth_km") is not None else
             f"・M{q['magnitude']} {q['place']}（{q['time']}）" for q in quakes]
    summary = (f"台灣周邊近期規模 {min_mag:g} 以上地震（USGS 官方資料，共 {len(quakes)} 筆）：\n"
               + "\n".join(lines))
    return results.ok(summary, {"count": len(quakes), "min_magnitude": min_mag, "quakes": quakes,
                                "source": "USGS"},
                      executed=True, verified=True,
                      verification_evidence=[f"usgs_geojson:{len(quakes)}"])


def _m_eq(args: dict) -> dict:
    return {"min_magnitude": args.get("min_magnitude"), "limit": args.get("limit")}


_SPECS = [
    ToolSpec(
        name="taiwan_earthquake",
        description=("查台灣周邊近期有感地震（規模、地點、時間、深度）。問「最近有沒有地震」"
                     "「台灣地震」用這個直接取得結果，不要開瀏覽器。資料來自 USGS 官方，免金鑰。"),
        parameters_schema={"type": "object", "properties": {
            "min_magnitude": {"type": "number", "description": "最小規模，預設 4.0"},
            "limit": {"type": "integer", "description": "最多回幾筆，預設 5"}}},
        handler=_taiwan_earthquake, capability=_available, payload_mapper=_m_eq,
        risk_level="low", state=STABLE, has_integration_test=True, domain="research",
        capability_category="query",
    ),
]

for _spec in _SPECS:
    register(_spec)
