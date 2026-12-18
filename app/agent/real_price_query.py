"""Real-estate transaction-price query parser (通用 Web Agent §二).

Pure parser: turn "幫我查實價登錄 桃園市楊梅區民生路附近大樓的實價" into a structured
query spec the generic Query Form Agent can fill. Site-agnostic — it produces a field
spec (city / district / keyword / building_type / transaction_type / time_range), not a
per-site selector or flow. Real-estate vocabulary is DATA, not a single-site script.
"""

from __future__ import annotations

from typing import Any

# Taiwan city names (data; the form agent matches them against the page's options).
_CITIES = ("台北市", "臺北市", "新北市", "桃園市", "台中市", "臺中市", "台南市", "臺南市",
           "高雄市", "基隆市", "新竹市", "新竹縣", "苗栗縣", "彰化縣", "南投縣", "雲林縣",
           "嘉義市", "嘉義縣", "屏東縣", "宜蘭縣", "花蓮縣", "台東縣", "臺東縣", "澎湖縣",
           "金門縣", "連江縣")
_BUILDING_TYPES = (("大樓", ("住宅大樓", "大樓", "華廈")), ("華廈", ("華廈", "大樓")),
                   ("公寓", ("公寓",)), ("透天", ("透天厝", "透天")), ("套房", ("套房",)))
_RENT_WORDS = ("租賃", "租屋", "出租", "房租")


def parse(text: str) -> dict[str, Any]:
    """Return {task_type, city, district, keyword, building_type, building_type_options,
    transaction_type, time_range}."""
    t = text or ""
    city = next((c for c in _CITIES if c in t), "")
    district = _district(t, city)
    btype, boptions = "", ()
    for name, opts in _BUILDING_TYPES:
        if name in t:
            btype, boptions = name, opts
            break
    keyword = _keyword(t, city, district, btype)
    transaction = "租賃" if any(w in t for w in _RENT_WORDS) else "買賣"
    return {
        "task_type": "real_price_query",
        "city": city, "district": district, "keyword": keyword,
        "building_type": btype, "building_type_options": list(boptions),
        "transaction_type": transaction, "time_range": "recent_default",
    }


def _district(t: str, city: str) -> str:
    """The 區/鄉/鎮 in the sentence - with or without a county in front of it.

    「幫我找湖口鄉成功路周邊的透天成交價」 names no county, and the district came back
    empty because the search only looked at the first characters after a county.
    """
    from app.research import taiwan_towns

    for i, ch in enumerate(t):
        if ch not in "區鄉鎮市":
            continue
        for length in (3, 2, 4):          # 三重區 / 東區 / 太麻里鄉
            cand = t[max(0, i - length + 1):i + 1]
            if len(cand) == length and taiwan_towns.is_town(cand):
                return cand
    # the district is the token ending in 區/鄉/鎮/市 right after the city.
    rest = t.split(city, 1)[1] if city and city in t else t
    for suffix in ("區", "鄉", "鎮"):
        idx = rest.find(suffix)
        if 0 < idx <= 4:
            start = max(0, idx - 3)
            cand = rest[start:idx + 1]
            # take the trailing 2-3 chars + suffix (e.g. 楊梅區)
            return cand[-3:] if len(cand) >= 3 else cand
    return ""


def _keyword(t: str, city: str, district: str, btype: str) -> str:
    """A road/lane/community keyword like 民生路 / 中山路. Heuristic: a token ending in
    街/路/巷/段/里/社區 near the location."""
    import re
    for m in re.finditer(r"([一-鿿0-9]{1,6}(?:街|路|巷|段|大道|里|社區))", t):
        kw = m.group(1)
        # 「幫我找湖口鄉成功路」 -> 成功路, not 找湖口鄉成功路.
        for lead in ("幫我", "找", "查", "看", "的", "周邊", "附近"):
            if lead in kw:
                kw = kw.split(lead)[-1]
        # strip a leading city/district the greedy match may have absorbed
        # (e.g. "楊梅區民生路" -> "民生路").
        for loc in (district, city):
            if loc and loc in kw:
                kw = kw.split(loc, 1)[1]
        if kw and kw not in (city, district):
            return kw
    return ""


def field_spec(parsed: dict) -> list[dict]:
    """The ordered fields the Query Form Agent should fill (§2.3). building_type is
    optional (relax if not found); city/district/keyword/search are the core."""
    p = parsed or {}
    spec: list[dict] = []
    if p.get("city"):
        spec.append({"name": "city", "value": p["city"], "kind": "select", "required": True})
    if p.get("district"):
        spec.append({"name": "district", "value": p["district"], "kind": "select",
                     "required": True})
    if p.get("keyword"):
        spec.append({"name": "keyword", "value": p["keyword"], "kind": "text",
                     "required": False})
    if p.get("building_type"):
        spec.append({"name": "building_type", "value": p["building_type"], "kind": "select",
                     "options": p.get("building_type_options", []), "required": False})
    spec.append({"name": "search", "value": "", "kind": "button", "required": True})
    return spec
