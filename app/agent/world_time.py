"""What time it is somewhere else, computed locally.

「現在美國紐約幾點」 (2026-10-25) took four model rounds, a web search and 8 s: the date
tool knew no time zones and Windows' Python ships without the zone database (tzdata is
now a requirement). Daylight saving comes from the database, never from a table here.
A country with several zones answers for the city most people mean and says so.
"""

from __future__ import annotations

import datetime as dt
from typing import Optional

HOME_ZONE = "Asia/Taipei"

# Everyday names -> IANA zone. A country with several zones names the city it means.
_PLACES: dict[str, tuple[str, str]] = {
    "台灣": ("Asia/Taipei", ""), "臺灣": ("Asia/Taipei", ""), "台北": ("Asia/Taipei", ""),
    "紐約": ("America/New_York", ""), "華盛頓": ("America/New_York", ""),
    "波士頓": ("America/New_York", ""), "邁阿密": ("America/New_York", ""),
    "芝加哥": ("America/Chicago", ""), "休士頓": ("America/Chicago", ""),
    "達拉斯": ("America/Chicago", ""), "德州": ("America/Chicago", "以休士頓、達拉斯為準"),
    "丹佛": ("America/Denver", ""), "鳳凰城": ("America/Phoenix", ""),
    "洛杉磯": ("America/Los_Angeles", ""), "舊金山": ("America/Los_Angeles", ""),
    "西雅圖": ("America/Los_Angeles", ""), "矽谷": ("America/Los_Angeles", ""),
    "拉斯維加斯": ("America/Los_Angeles", ""), "加州": ("America/Los_Angeles", ""),
    "夏威夷": ("Pacific/Honolulu", ""), "檀香山": ("Pacific/Honolulu", ""),
    "美國": ("America/New_York", "美國有好幾個時區，這是東岸（紐約）；西岸洛杉磯再晚 3 小時"),
    "溫哥華": ("America/Vancouver", ""), "多倫多": ("America/Toronto", ""),
    "加拿大": ("America/Toronto", "加拿大有好幾個時區，這是多倫多；溫哥華再晚 3 小時"),
    "墨西哥": ("America/Mexico_City", ""), "巴西": ("America/Sao_Paulo", "以聖保羅為準"),
    "倫敦": ("Europe/London", ""), "英國": ("Europe/London", ""),
    "巴黎": ("Europe/Paris", ""), "法國": ("Europe/Paris", ""),
    "柏林": ("Europe/Berlin", ""), "德國": ("Europe/Berlin", ""),
    "羅馬": ("Europe/Rome", ""), "義大利": ("Europe/Rome", ""),
    "馬德里": ("Europe/Madrid", ""), "西班牙": ("Europe/Madrid", ""),
    "阿姆斯特丹": ("Europe/Amsterdam", ""), "荷蘭": ("Europe/Amsterdam", ""),
    "瑞士": ("Europe/Zurich", ""), "蘇黎世": ("Europe/Zurich", ""),
    "莫斯科": ("Europe/Moscow", ""), "俄羅斯": ("Europe/Moscow", "以莫斯科為準"),
    "杜拜": ("Asia/Dubai", ""), "以色列": ("Asia/Jerusalem", ""),
    "印度": ("Asia/Kolkata", ""), "新德里": ("Asia/Kolkata", ""),
    "東京": ("Asia/Tokyo", ""), "日本": ("Asia/Tokyo", ""), "大阪": ("Asia/Tokyo", ""),
    "首爾": ("Asia/Seoul", ""), "韓國": ("Asia/Seoul", ""),
    "北京": ("Asia/Shanghai", ""), "上海": ("Asia/Shanghai", ""), "中國": ("Asia/Shanghai", ""),
    "大陸": ("Asia/Shanghai", ""), "深圳": ("Asia/Shanghai", ""),
    "香港": ("Asia/Hong_Kong", ""), "澳門": ("Asia/Macau", ""),
    "新加坡": ("Asia/Singapore", ""), "吉隆坡": ("Asia/Kuala_Lumpur", ""),
    "馬來西亞": ("Asia/Kuala_Lumpur", ""), "曼谷": ("Asia/Bangkok", ""),
    "泰國": ("Asia/Bangkok", ""), "越南": ("Asia/Ho_Chi_Minh", ""),
    "胡志明市": ("Asia/Ho_Chi_Minh", ""), "河內": ("Asia/Ho_Chi_Minh", ""),
    "菲律賓": ("Asia/Manila", ""), "馬尼拉": ("Asia/Manila", ""),
    "印尼": ("Asia/Jakarta", "以雅加達為準"), "雅加達": ("Asia/Jakarta", ""),
    "峇里島": ("Asia/Makassar", ""),
    "雪梨": ("Australia/Sydney", ""), "墨爾本": ("Australia/Melbourne", ""),
    "布里斯本": ("Australia/Brisbane", ""), "伯斯": ("Australia/Perth", ""),
    "澳洲": ("Australia/Sydney", "澳洲有好幾個時區，這是雪梨"),
    "紐西蘭": ("Pacific/Auckland", ""), "奧克蘭": ("Pacific/Auckland", ""),
}


def _zone(name: str):
    from zoneinfo import ZoneInfo

    return ZoneInfo(name)


def lookup(place: str) -> Optional[tuple[str, str, str]]:
    """(the name as matched, IANA zone, note) or None. An IANA id is taken as it is."""
    text = (place or "").strip()
    if not text:
        return None
    if "/" in text:
        try:
            _zone(text)
            return text, text, ""
        except Exception:  # noqa: BLE001
            return None
    for name in sorted(_PLACES, key=len, reverse=True):   # 「美國紐約」 is New York
        if name in text:
            zone, note = _PLACES[name]
            return name, zone, note
    return None


def now_in(place: str, now: Optional[dt.datetime] = None) -> Optional[dict]:
    """The current time in `place`, with the difference from Taiwan. None if unknown
    (or the zone database is missing - never a guessed offset)."""
    found = lookup(place)
    if not found:
        return None
    name, zone, note = found
    try:
        there_tz, home_tz = _zone(zone), _zone(HOME_ZONE)
    except Exception:  # noqa: BLE001 - no tzdata: say it cannot be computed
        return None
    base = now or dt.datetime.now(dt.timezone.utc)
    there = base.astimezone(there_tz)
    home = base.astimezone(home_tz)
    diff_h = (there.utcoffset() - home.utcoffset()).total_seconds() / 3600
    if diff_h == 0:
        relation = "和台灣同一個時間"
    else:
        hours = f"{abs(diff_h):g}"
        relation = f"比台灣{'快' if diff_h > 0 else '慢'} {hours} 小時"
    weekday = "一二三四五六日"[there.weekday()]
    return {"place": place, "matched": name, "zone": zone, "note": note,
            "local_time": there.strftime("%Y-%m-%d %H:%M"),
            "weekday": f"星期{weekday}", "daylight_saving": bool(there.dst()),
            "hours_from_taiwan": diff_h, "relation": relation}
