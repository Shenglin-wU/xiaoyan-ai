"""Taiwan place → lat/lon gazetteer (for the weather tool).

Why bake a table instead of geocoding every time: Open-Meteo's geocoder is unreliable
for Taiwan — 「楊梅」 resolves to 楊梅 in 广东, China, and 「台北」/「桃園」 return nothing in
zh. So for the common Taiwan cities/districts we keep accurate coordinates here (sourced
from Open-Meteo's English names, validated inside the Taiwan bounding box), and only fall
back to live geocoding for places NOT in this table. This makes 「明天楊梅下雨嗎」 hit the
RIGHT 楊梅 instantly. 中和/永和 are Open-Meteo blind spots, so their coords are pinned.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Optional

# 中文地名 → (緯度, 經度). Cities/counties + the most-asked districts. Coordinates are
# Open-Meteo's own (validated within Taiwan), except 中和/永和 which it lacks (pinned).
TW_PLACES: dict[str, tuple[float, float]] = {
    # 直轄市 / 縣市
    "台北": (25.0531, 121.5264), "新北": (25.0143, 121.4672), "桃園": (24.9937, 121.2970),
    "台中": (24.1469, 120.6839), "台南": (22.9908, 120.2133), "高雄": (22.6163, 120.3133),
    "基隆": (25.1309, 121.7409), "新竹": (24.8036, 120.9686), "苗栗": (24.5643, 120.8237),
    "彰化": (24.0733, 120.5628), "南投": (23.9157, 120.6639), "雲林": (23.7094, 120.5433),
    "嘉義": (23.4792, 120.4489), "屏東": (22.6714, 120.4881), "宜蘭": (24.7570, 121.7530),
    "花蓮": (23.9769, 121.6044), "台東": (22.7599, 121.1446), "澎湖": (23.5654, 119.5863),
    "金門": (24.4458, 118.3761), "連江": (26.1504, 119.9328),
    # 常見行政區 / 鄉鎮
    "楊梅": (24.9097, 121.1461), "中壢": (24.9633, 121.2403), "平鎮": (24.9228, 121.2042),
    "八德": (24.9298, 121.2837), "板橋": (25.0143, 121.4672), "三重": (25.0687, 121.4923),
    "新莊": (25.0383, 121.4506), "新店": (24.9600, 121.5389), "中和": (24.9994, 121.4990),
    "永和": (25.0078, 121.5148), "土城": (24.9760, 121.4414), "蘆洲": (25.0818, 121.4738),
    "汐止": (25.0662, 121.6599), "淡水": (25.1720, 121.4429), "林口": (25.0778, 121.3935),
    "三峽": (24.9345, 121.3714), "鶯歌": (24.9561, 121.3507), "鳳山": (22.6266, 120.3613),
    "員林": (23.9567, 120.5761), "豐原": (24.2500, 120.7169),
}

# Taiwan bounding box — sanity-guards the table (and any geocoding) against a wrong-country
# hit like 楊梅→广东 (lon 112). Includes 金門 (lon ~118.4) and 連江 (lat ~26.2).
TW_BBOX = (21.8, 26.4, 118.0, 122.2)   # (lat_min, lat_max, lon_min, lon_max)

_SUFFIXES = ("市", "縣", "區", "鄉", "鎮", "里", "村")


def _norm(name: str) -> str:
    return (name or "").replace("臺", "台").strip()


def _strip_suffix(name: str) -> str:
    n = name
    while n and n[-1] in _SUFFIXES:
        n = n[:-1]
    return n


def in_taiwan(lat: float, lon: float) -> bool:
    a, b, c, d = TW_BBOX
    return a <= lat <= b and c <= lon <= d


_ADMIN_SUFFIXES = ("市", "縣", "區", "鄉", "鎮")


def _strip_one(name: str) -> str:
    return name[:-1] if len(name) > 2 and name[-1] in _ADMIN_SUFFIXES else name


@lru_cache(maxsize=1)
def _lexicon() -> dict[str, dict]:
    """Every real county and town name (with and without its 市/縣/區/鄉/鎮), normalised
    to 台, -> {level: county|town, key: the name without suffix, full: [official names]}.

    Matching only the table's own keys as substrings found 中和 inside 「台中和平區」 and
    新北 inside 「新北投」: a name has to be read where a real place name stands."""
    from app.research import taiwan_towns

    lex: dict[str, dict] = {}

    def add(form: str, level: str, key: str, full: str) -> None:
        if len(form) < 2:
            return
        entry = lex.setdefault(form, {"level": level, "key": key, "full": []})
        if level == "county":
            entry["level"] = "county"          # 新竹 / 嘉義: the county reading wins
        if full and full not in entry["full"]:
            entry["full"].append(full)

    for county in taiwan_towns.counties():
        n = _norm(county)
        add(n, "county", _strip_one(n), county)
        add(_strip_one(n), "county", _strip_one(n), county)
    payload = taiwan_towns._payload()
    towns = set((payload.get("towns") or {}).keys()) | set((payload.get("ambiguous") or {}).keys())
    for town in towns:
        n = _norm(town)
        add(n, "town", _strip_one(n), town)
        add(_strip_one(n), "town", _strip_one(n), town)
    for key in TW_PLACES:
        if key not in lex:
            add(key, "town", key, "")
    return lex


def _is_cjk(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff"


def _place_tokens(text: str) -> list[tuple[int, int, dict]]:
    """The real place names in `text`, left to right, never one inside another.

    Every lexicon name found is a candidate. A candidate that runs into more letters of
    a word on either side (新北 in 新北投 is followed by 投, which starts no place name)
    loses to an overlapping one that stands on its own; on a tie a district beats a
    county, then the longer name wins."""
    lex = _lexicon()
    n = len(text)
    cands = []
    for i in range(n):
        for j in range(n, i + 1, -1):
            entry = lex.get(text[i:j])
            if entry:
                cands.append((i, j, entry))
    starts = {i for i, _, _ in cands}
    ends = {j for _, j, _ in cands}

    def bounded(i: int, j: int) -> int:
        left = i == 0 or not _is_cjk(text[i - 1]) or text[i - 1] in _ADMIN_SUFFIXES or i in ends
        right = j == n or not _is_cjk(text[j]) or text[j] in _ADMIN_SUFFIXES or j in starts
        return int(left) + int(right)

    ranked = sorted(cands, key=lambda c: (bounded(c[0], c[1]), c[2]["level"] == "town",
                                          c[1] - c[0]), reverse=True)
    picked: list[tuple[int, int, dict]] = []
    for i, j, entry in ranked:
        if all(j <= a or i >= b for a, b, _ in picked):
            picked.append((i, j, entry))
    return sorted(picked, key=lambda c: c[0])


def town_named(text: str) -> str:
    """The official name of the town these words ARE (「楊梅」 / 「楊梅區」 -> 楊梅區), when
    exactly one town has that name; else "". Counties are not towns, and a town inside a
    longer phrase (「從楊梅」, 「看新屋」) is not named by it."""
    entry = _lexicon().get(_norm(text))
    if entry and entry["level"] == "town" and len(entry["full"]) == 1:
        return entry["full"][0]
    return ""


def _hit(key: str) -> Optional[tuple[str, float, float]]:
    return (key, *TW_PLACES[key]) if key in TW_PLACES else None


def lookup(name: str) -> Optional[tuple[str, float, float]]:
    """Resolve a Chinese place name to (canonical_name, lat, lon) from the table.

    Handles 「台北市」→台北, 「楊梅區」→楊梅, and an address like 「桃園市楊梅區」→楊梅 (the
    district, which follows the county). A district the table has no coordinates for
    answers with its county's (「台中和平區」→台中, 「新北投」→台北), never with a table
    key that merely appears inside the text. Returns None for places not in the table
    (the caller then falls back to live geocoding)."""
    t = _norm(name)
    if not t:
        return None
    exact = _strip_suffix(t)
    if exact in TW_PLACES:
        return (exact, *TW_PLACES[exact])
    from app.research import taiwan_towns

    tokens = _place_tokens(t)
    towns = [e for _, _, e in tokens if e["level"] == "town"]
    counties = [e for _, _, e in tokens if e["level"] == "county"]
    if towns:
        hit = _hit(towns[-1]["key"])
        if hit:
            return hit
    if counties:
        hit = _hit(counties[-1]["key"])
        if hit:
            return hit
    if towns:
        owners = set()
        for full in towns[-1]["full"]:
            _, choices = taiwan_towns.county_of(full)
            owners.update(choices)
        if len(owners) == 1:
            return _hit(_strip_one(_norm(owners.pop())))
    return None
