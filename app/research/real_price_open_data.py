"""實價登錄 from the ministry's own open data, instead of driving its query form.

「幫我找湖口鄉成功路周邊的透天成交價」 came back as 「找不到縣市欄位」. The reason is
structural: the query page keeps its whole form inside an iframe (/jsp/index.jsp, 196
controls), and reading a page's DOM needs a debug channel into the owner's everyday
Chrome, which it does not expose. Windows UIA and Vision then have to guess at a form
they cannot see properly.

The same ministry publishes every transaction as a seasonal CSV per county
(plvr.land.moi.gov.tw/DownloadSeason), which needs no browser at all - the project's own
ladder puts official structured data above driving a page. One file is ~1 MB and covers
a whole county for a season; it is cached, because a closed season never changes again.

Honest: no rows is reported as no rows (never 「大約 1,600 萬」 from a search snippet),
every figure carries the seasons it came from, and a failed download says so.
"""
from __future__ import annotations

import csv
import io
import re
import statistics
from datetime import date
from pathlib import Path
from typing import Any

from app.logging_setup import get_logger

logger = get_logger("app.research.real_price")

_BASE = "https://plvr.land.moi.gov.tw/DownloadSeason"
# The ministry's own county letters (its file names), 臺/台 both spellings accepted.
COUNTY_CODE = {
    "臺北市": "A", "台北市": "A", "臺中市": "B", "台中市": "B", "基隆市": "C",
    "臺南市": "D", "台南市": "D", "高雄市": "E", "新北市": "F", "宜蘭縣": "G",
    "桃園市": "H", "嘉義市": "I", "新竹縣": "J", "苗栗縣": "K", "南投縣": "M",
    "彰化縣": "N", "新竹市": "O", "雲林縣": "P", "嘉義縣": "Q", "屏東縣": "T",
    "花蓮縣": "U", "臺東縣": "V", "台東縣": "V", "金門縣": "W", "澎湖縣": "X",
    "連江縣": "Z",
}
SALE, RENT, PRESALE = "A", "C", "B"          # 成交 / 租賃 / 預售屋, the ministry's file letters
_PING = 0.3025                                # 1 m² in 坪
MAX_SEASONS = 4                               # about a year back
MIN_ROWS_FOR_STATS = 3


def county_code(city: str) -> str:
    return COUNTY_CODE.get((city or "").strip(), "")


def recent_seasons(today: date | None = None, count: int = MAX_SEASONS) -> list[str]:
    """Season ids newest first, e.g. 115S2 - the newest PUBLISHED season.

    A season is published about a month after it ends, so the season in progress and
    the one just finished are not asked for.
    """
    today = today or date.today()
    roc = today.year - 1911
    season = (today.month - 1) // 3 + 1
    seasons = []
    # A season is published about a month after it ends, so in the first month of a
    # season the one just finished is not there yet - asking for it only costs a
    # failed download (2026/1/5 must start at 114S3, not 114S4).
    skip = 2 if (today.month - 1) % 3 == 0 else 1
    for _ in range(count + skip):
        season -= 1
        if season < 1:
            season, roc = 4, roc - 1
        seasons.append(f"{roc}S{season}")
    return seasons[skip - 1:skip - 1 + count]


def _cache_dir() -> Path:
    from app import paths

    folder = Path(paths.DATA_ROOT) / "real_price"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# Every county-season file starts with these columns (the Chinese header row; the
# English one follows it). A 200 response without them is not the file - an error page
# or a maintenance notice - and caching it would serve it as that season forever.
_REQUIRED_COLUMNS = ("鄉鎮市區", "土地位置建物門牌")


def _looks_like_season_csv(text: str) -> bool:
    first = (text or "").lstrip("\ufeff").split("\n", 1)[0]
    if "<" in first[:200]:
        return False
    header = next(csv.reader(io.StringIO(first)), [])
    return all(col in header for col in _REQUIRED_COLUMNS)


def _fetch_csv(season: str, code: str, kind: str = SALE) -> str:
    """One county-season CSV, from the cache when it is already there."""
    name = f"{season}_{code}_lvr_land_{kind}.csv"
    cached = _cache_dir() / name
    if cached.is_file() and cached.stat().st_size > 512:
        text = cached.read_text(encoding="utf-8", errors="replace")
        if _looks_like_season_csv(text):
            return text
        cached.unlink(missing_ok=True)      # a page that was cached by mistake
    from app.providers import http_client_factory

    url = f"{_BASE}?season={season}&fileName={code}_lvr_land_{kind}.csv"
    with http_client_factory.make_httpx_client(timeout=40, follow_redirects=True) as client:
        response = client.get(url)
    if response.status_code != 200 or len(response.content) < 512:
        raise RuntimeError(f"download_failed_{response.status_code}")
    text = response.content.decode("utf-8-sig", errors="replace")
    if not _looks_like_season_csv(text):
        raise RuntimeError("download_not_a_season_file")
    cached.write_text(text, encoding="utf-8")
    return text


def _rows(text: str) -> list[dict]:
    reader = list(csv.reader(io.StringIO(text)))
    if len(reader) < 3:
        return []
    header = reader[0]
    return [dict(zip(header, row)) for row in reader[2:] if len(row) >= len(header) - 2]


def _number(value: str) -> float | None:
    try:
        n = float(str(value or "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


_ROC_DATE = re.compile(r"^(\d{2,3})(\d{2})(\d{2})$")
_WRITTEN_DATE = re.compile(r"^(\d{3,4})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})$")


def _date_parts(value: str) -> tuple[int, int, int] | None:
    """(year, month, day) of a ROC 1140920, a written 2025/9/20 or a ROC 114/9/20."""
    text = str(value or "").strip()
    m = _ROC_DATE.match(text) or _WRITTEN_DATE.match(text)
    if not m:
        return None
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if year < 1911:
        year += 1911                     # 民國年
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return year, month, day


def _date_label(value: str) -> str:
    parts = _date_parts(value)
    return f"{parts[0]}/{parts[1]}/{parts[2]}" if parts else ""


def _date_key(value: str) -> tuple[int, int, int]:
    """A date's order. Sorting the label as text put 2025/9/20 before 2025/12/1."""
    return _date_parts(value) or (0, 0, 0)


# The ministry's own 建物型態 categories (the part before the parenthesis:
# 「住宅大樓(11層含以上有電梯)」 -> 住宅大樓). The words people use map onto them
# EXACTLY: a substring test read 「大樓」 into 辦公商業大樓 and averaged offices with
# homes.
_TYPE_WORDS: dict[str, tuple[str, ...]] = {
    "大樓": ("住宅大樓",), "住宅大樓": ("住宅大樓",), "電梯大樓": ("住宅大樓",),
    "華廈": ("華廈",), "公寓": ("公寓",), "透天": ("透天厝",), "透天厝": ("透天厝",),
    "套房": ("套房",), "店面": ("店面",), "店鋪": ("店面",), "店舖": ("店面",),
    "辦公": ("辦公商業大樓",), "辦公室": ("辦公商業大樓",), "商辦": ("辦公商業大樓",),
    "辦公大樓": ("辦公商業大樓",), "辦公商業大樓": ("辦公商業大樓",),
    "工廠": ("工廠",), "廠辦": ("廠辦",), "倉庫": ("倉庫",), "農舍": ("農舍",),
}
# 交易標的 values that carry no building. Their 單價 is per m² of LAND (or a parking
# space), so they are kept out of building statistics unless asked for by name: with
# no type named, 土地 rows were averaged with houses (median 92.5 instead of ~51).
_NON_BUILDING_TARGETS = ("土地", "車位")


def building_category(kind: str) -> str:
    return re.split(r"[(（]", str(kind or ""), 1)[0].strip()


def _wanted_categories(building_types: tuple[str, ...]) -> set[str]:
    wanted: set[str] = set()
    for word in building_types or ():
        word = str(word or "").strip()
        if word:
            wanted.update(_TYPE_WORDS.get(word, (word,)))
    return wanted


def _in_place(row: dict, district: str, road: str) -> bool:
    where = str(row.get("土地位置建物門牌") or "")
    if district and district not in str(row.get("鄉鎮市區") or "") and district not in where:
        return False
    return not road or road in where


def _matches(row: dict, district: str, road: str, building_types: tuple[str, ...]) -> bool:
    if not _in_place(row, district, road):
        return False
    wanted = _wanted_categories(building_types)
    target = str(row.get("交易標的") or "").strip()
    asked_targets = wanted & set(_NON_BUILDING_TARGETS)
    if asked_targets:
        return target in asked_targets
    if target in _NON_BUILDING_TARGETS:
        return False
    if wanted and building_category(row.get("建物型態")) not in wanted:
        return False
    return True


def _is_non_building(row: dict) -> bool:
    return str(row.get("交易標的") or "").strip() in _NON_BUILDING_TARGETS


def _deal(row: dict) -> dict | None:
    total = _number(row.get("總價元"))
    if total is None:
        return None
    per_m2 = _number(row.get("單價元平方公尺"))
    return {
        "address": str(row.get("土地位置建物門牌") or "").strip(),
        "kind": str(row.get("建物型態") or "").strip(),
        "date": _date_label(row.get("交易年月日")),
        "total_wan": round(total / 10000, 1),
        "unit_wan_per_ping": round(per_m2 / _PING / 10000, 1) if per_m2 else None,
        "area_ping": (round(_number(row.get("建物移轉總面積平方公尺")) * _PING, 1)
                      if _number(row.get("建物移轉總面積平方公尺")) else None),
        "floor": str(row.get("移轉層次") or "").strip(),
        "note": str(row.get("備註") or "").strip(),
    }


# The register also carries transfers that are not ordinary sales - between relatives,
# to employees, a share of a property, a parking space on its own. They sit in the same
# file as the rest (one 透天 on 成功路 shows 44 萬 for 84 坪), so they are named and kept
# out of the averages rather than quietly dragging them down.
_SPECIAL_NOTE_RE = re.compile(r"親友|關係人|員工|債權|抵押|信託|拍賣|分算|持分|瑕疵|建物與土地分次|急買急賣")
PLAUSIBLE_UNIT_MIN = 3.0          # 萬/坪; below this it is not an ordinary home sale


def is_ordinary_sale(deal: dict) -> bool:
    if _SPECIAL_NOTE_RE.search(str(deal.get("note") or "")):
        return False
    unit = deal.get("unit_wan_per_ping")
    return unit is None or unit >= PLAUSIBLE_UNIT_MIN


def summarise(deals: list[dict]) -> dict[str, Any]:
    """Counts, median and range - computed here, never by the model."""
    ordinary = [d for d in deals if is_ordinary_sale(d)]
    totals = [d["total_wan"] for d in ordinary if d.get("total_wan")]
    units = [d["unit_wan_per_ping"] for d in ordinary if d.get("unit_wan_per_ping")]
    out: dict[str, Any] = {"count": len(ordinary), "special_excluded": len(deals) - len(ordinary)}
    if totals:
        out["total_median_wan"] = round(statistics.median(totals), 1)
        out["total_min_wan"], out["total_max_wan"] = min(totals), max(totals)
    if units:
        out["unit_median"] = round(statistics.median(units), 1)
        out["unit_min"], out["unit_max"] = min(units), max(units)
    return out


def lookup(city: str, district: str = "", road: str = "",
           building_types: tuple[str, ...] = (), *, kind: str = SALE,
           seasons: int = MAX_SEASONS, fetch=None) -> dict[str, Any]:
    """Real transactions from the official files. {ok, deals, stats, seasons, source}."""
    code = county_code(city)
    if not code:
        return {"ok": False, "reason": "unknown_city", "city": city}
    fetch = fetch or _fetch_csv
    wanted = recent_seasons(count=max(1, seasons))
    deals: list[dict] = []
    used, failed = [], []
    non_building = 0
    for season in wanted:
        try:
            text = fetch(season, code, kind)
        except Exception as exc:  # noqa: BLE001 - one season missing is not a failure
            failed.append(season)
            logger.info("real price season unavailable season=%s %s", season, type(exc).__name__)
            continue
        used.append(season)
        for row in _rows(text):
            if _matches(row, district, road, building_types):
                deal = _deal(row)
                if deal:
                    deals.append({**deal, "season": season})
            elif _is_non_building(row) and _in_place(row, district, road):
                non_building += 1            # the same place, but land / a parking space alone
    if not used:
        return {"ok": False, "reason": "download_failed", "seasons_tried": wanted}
    deals.sort(key=lambda d: _date_key(d.get("date")), reverse=True)
    return {"ok": True, "deals": deals, "stats": summarise(deals), "seasons": used,
            "seasons_unavailable": failed, "seasons_requested": wanted,
            "non_building_excluded": non_building,
            "city": city, "district": district, "road": road,
            "source": "內政部不動產成交案件實際資訊資料"}
