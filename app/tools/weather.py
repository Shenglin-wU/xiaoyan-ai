"""Weather tool — direct forecast, no browser (查天氣 16s → <1s).

Wraps the Open-Meteo client (`app.research.weather`) as a registry tool so the model can
get a real forecast directly instead of opening a browser to read Google. Read-only, free,
no API key. Honest: an unresolvable place or an unreachable source fails with a clear
reason — never a fabricated forecast.
"""

from __future__ import annotations

import time

from app.research import weather as wx
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    return True


def _summarize(res: dict) -> str:
    """A DATED multi-day forecast — each line is tagged with its real date + 今天/明天 so the
    model answers for the day the user ASKED (the old 「今天…明天…」 lead made 明天 queries get
    today's data). The loop's time-scope directive tells the model which date to pick."""
    import datetime

    days = res.get("days") or []
    loc = res.get("location") or "該地點"
    if not days:
        return f"{loc}目前查不到預報。"
    today = datetime.date.today()
    lines = []
    for d in days[:5]:
        ds = d.get("date") or ""
        label = ""
        mmdd = ds
        try:
            y, m, dd = (int(x) for x in ds.split("-"))
            dt = datetime.date(y, m, dd)
            mmdd = f"{m}/{dd}"
            delta = (dt - today).days
            label = {0: "今天", 1: "明天", 2: "後天"}.get(delta, "")
        except (ValueError, AttributeError):
            pass
        tag = f"{mmdd}（週{d.get('weekday', '')}）" + (("・" + label) if label else "")
        lines.append(f"{tag}：{d.get('condition', '')}，"
                     f"{d.get('temp_min')}–{d.get('temp_max')}°C，降雨機率 {d.get('rain_prob')}%")
    return f"{loc}未來幾天天氣預報（請依使用者問的日期回答對應那一天）：\n" + "\n".join(lines)


def _taiwan_web_forecast(location: str, *, timeout_s: float = 0.8) -> ToolResult | None:
    """For a TAIWAN place, prefer a WEB SEARCH of local forecasts — Open-Meteo's global model
    is unreliable for Taiwan (使用者:台灣天氣上網搜尋就好). Returns a ToolResult with the search
    snippets for the model to read, or None to fall back to Open-Meteo (not Taiwan / search down)."""
    from app.research import tw_places, web_search as ws

    if not tw_places.lookup(location):        # not a recognised Taiwan place → caller uses Open-Meteo
        return None
    try:
        if not ws.engine_available():
            return None
        # Tight timeout (使用者:速度要快) — weather must be snappy; a slow search falls back to
        # Open-Meteo rather than hanging. Fewer results = less to read = faster reply.
        sr = ws.search(f"{location} 一週天氣預報 今天 明天 氣溫 降雨機率",
                       max_results=4, timeout_s=timeout_s)
    except Exception:  # noqa: BLE001 — search down → fall back to Open-Meteo, never fail the tool
        return None
    rows = (sr.get("results") or []) if isinstance(sr, dict) and sr.get("ok") else []
    if not rows:
        return None
    snippets = "\n".join(f"- {(r.get('title') or '').strip()}：{(r.get('snippet') or '').strip()}"
                         f"（{r.get('url', '')}）" for r in rows[:4])
    summary = ("以下是網路搜尋到的『" + location + "』台灣在地天氣資料，已足夠回答，"
               "請『直接』用這些資料回答，不要再開瀏覽器或另外查 CWA。"
               "請『簡短』回答使用者問的那一天：只說 天氣狀況＋氣溫範圍＋降雨機率，"
               "一兩句講完，最多附一個來源連結。不要列一堆連結、不要寫『如果你需要更詳細』"
               "『我會再幫你留意』這類廢話。資料裡讀不到該日就一句話老實說，不要編造：\n" + snippets)
    return results.ok(summary, data={"location": location, "source": "web_search",
                                     "results": rows[:6]},
                      executed=True, verified=True,
                      verification_evidence=["web_search_taiwan_weather"])


_POINTING_FRAGMENTS = {"邊", "裡", "裏", "這", "那", "附近", "這邊", "這裡", "這裏",
                       "本區", "附近地區", "目前位置"}


def _resolve_pointing(location: str) -> str:
    """Turn a pointing word into the owner's own region, or nothing.

    「這邊天氣」 arrived here as the location 「邊」 - the model had stripped the
    pointing word and passed the fragment - and the reply was 「我找不到「邊」這個
    地點」, which tells the owner nothing they can act on. A fragment is not a
    place: use the region they already told us, or ask properly.
    """
    name = (location or "").strip()
    if name not in _POINTING_FRAGMENTS and len(name) > 1:
        return name
    try:
        from app.db import database

        return str(database.get_setting("user_default_region", None) or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _place_parts(location: str) -> list[str]:
    import re

    text = location.replace("臺", "台")
    return [p for p in re.split(r"[市縣區鄉鎮里\s,，]+", text) if len(p) >= 2]


def _owner_named(location: str) -> bool:
    """Did the owner name this Taiwan place - this message, their recent messages, the
    home region they set, or a fact they asked 小言 to remember? 「今天 天氣」 with no
    home region was answered for 台北, a place nobody had said (review, 2026-10-21)."""
    try:
        from app.agent import cancellation, turn_context
        from app.db import database

        said = [turn_context.owner_text() or ""]
        cid = cancellation.active() or ""
        if cid:
            said += [str(m.get("content") or "") for m in database.recent_messages(cid, limit=10)
                     if m.get("role") == "user"]
        said.append(str(database.get_setting("user_default_region", None) or ""))
        said += [str(m.get("value") or "") for m in database.list_user_memories()]
    except Exception:  # noqa: BLE001 - when it cannot be told, it is not refused
        return True
    words = " ".join(said).replace("臺", "台")
    if not words.strip():
        return True
    return any(part in words for part in _place_parts(location))


def _home_region() -> str:
    try:
        from app.db import database

        return str(database.get_setting("user_default_region", None) or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _weather(payload: dict) -> ToolResult:
    location = (payload.get("location") or "").strip()
    days = payload.get("days") or 3
    home, home_note = _home_region(), ""
    if not location and home:
        location, home_note = home, f"你沒說哪裡，我查的是你住的{home}。"
    if not location:
        return results.fail("no_location", "請告訴我要查哪個地點的天氣。")
    location = _resolve_pointing(location)
    if not location:
        return results.fail(
            "no_location",
            "你說的是哪一區呢？給我縣市或鄉鎮市區的名字就行。")
    from app.research import tw_places

    if tw_places.lookup(location) and not _owner_named(location):
        if home and home != location:
            # 「今天天氣怎麼樣」 with the forecast service slow: the model filled in 台北 for
            # someone who lives in 楊梅, was refused, and searched the web for 台北 (21 s,
            # 「部分完成」, live 2026-11-15). The place they live is the place meant.
            location, home_note = home, f"你沒說哪裡，我查的是你住的{home}。"
        else:
            # Said to the owner as it is on the weather shortcut, so it is written to them.
            return results.fail(
                "location_not_said",
                "你要查哪個地方的天氣呢？跟我說「我住○○」，我就會記住，之後不用再問。")
    # Resolve Taiwan locations through the baked gazetteer first. This prevents
    # same-name drift such as 楊梅 -> another country/city and keeps the result
    # structured for the agent. Web snippets are only a fallback when structured
    # forecast lookup is unavailable.
    started = time.monotonic()
    known_down = wx.source_resting()
    res = wx.lookup(location, days=days)
    if not res.get("ok"):
        # Only try the secondary source when the structured source failed fast.
        # A network timeout has already consumed the L1 budget and must not be
        # followed by another long wait. When the service was already known to be down
        # nothing was waited for, so the search gets the time a search here takes
        # (1.6-2.2 s measured; 0.8 s gave up on nearly every one).
        tw = (_taiwan_web_forecast(location, timeout_s=4.0 if known_down else 0.8)
              if time.monotonic() - started < 0.9 else None)
        if tw is not None:
            if home_note and tw.success:
                tw.summary = home_note + tw.summary
            return tw
        if res.get("error") == "location_not_found":
            return results.fail("location_not_found",
        # An example here would be one machine's home town written into everyone
        # else's product; the shape of the answer is what the user needs to know.
        f"我找不到「{location}」這個地點。給我縣市或鄉鎮市區的名字就行。")
        # Read by the model as well as by people: it says the way on, not 「等一下再試」
        # (which the model passed on as the whole answer).
        return results.fail("weather_source_unreachable",
                            f"查天氣的服務暫時連不上。可以改用網路搜尋查「{location} 天氣預報」來回答。")
    return results.ok(home_note + _summarize(res), data=res, verified=True,
                      verification_evidence=["open-meteo_forecast"])


def _map(args: dict) -> dict:
    return {"location": args.get("location") or args.get("city") or args.get("place") or "",
            "days": args.get("days") or 3}


_SPECS = [
    ToolSpec(
        name="weather",
        description="直接查詢某地點的即時天氣與未來幾天預報（溫度、降雨機率、天氣狀況）。"
                    "問天氣時用這個直接取得結果，不要開瀏覽器看 Google。"
                    "台灣地名可直接用中文（例如 台北、台中、高雄、花蓮）。",
        parameters_schema={"type": "object", "properties": {
            "location": {"type": "string",
                         "description": ("地點名稱，台灣地名可用中文（例如 台北市、台中、高雄）。"
                                         "使用者沒說哪裡就留空，會查他住的地方，不要自己填一個城市")},
            "days": {"type": "integer",
                     "description": "要查未來幾天（1–7，預設 3）"}},
            },
        handler=_weather, capability=_available, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="research",
        capability_category="query",
    ),
]

for _spec in _SPECS:
    register(_spec)
