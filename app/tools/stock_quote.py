"""stock_quote — Taiwan stock prices from the exchanges' own published data.

「台積電最近股價走勢如何」 was answered from three web searches whose results were a
warrant page, a gossip item and articles with no date (judge: 2.6/5): a share price
is a number the exchange publishes, not something to piece together from news. This
reads TWSE / TPEx open data - names and codes for every listed and OTC stock, the
latest trade (mis.twse.com.tw), and for listed stocks the daily closes of the month -
and always says which trading day and time the numbers are from. Read-only, no key.
"""

from __future__ import annotations

import json
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

TAIPEI = timezone(timedelta(hours=8))
_UA = {"User-Agent": "Mozilla/5.0 (Xiaoyan AI)"}
_LISTS: dict = {"at": 0.0, "by_code": {}, "by_name": {}}
_LIST_TTL_S = 6 * 3600


def _get_json(url: str, timeout: float = 10.0):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _load_lists() -> None:
    """Every listed (tse) and OTC (otc) code and name, cached for a few hours."""
    if _LISTS["by_code"] and time.time() - _LISTS["at"] < _LIST_TTL_S:
        return
    by_code, by_name = {}, {}
    for row in _get_json("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL"):
        code, name = str(row.get("Code") or ""), str(row.get("Name") or "")
        if code:
            by_code[code] = ("tse", name)
            by_name.setdefault(name, code)
    try:
        for row in _get_json("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes"):
            code = str(row.get("SecuritiesCompanyCode") or "")
            name = str(row.get("CompanyName") or "")
            if code and code not in by_code:
                by_code[code] = ("otc", name)
                by_name.setdefault(name, code)
    except Exception:  # noqa: BLE001 - listed stocks still work without the OTC list
        pass
    _LISTS.update(at=time.time(), by_code=by_code, by_name=by_name)


def _resolve(term: str) -> Optional[tuple[str, str, str]]:
    """(market, code, name) for a code or a name (exact first, then contained)."""
    t = re.sub(r"\s+|股價|股票|的", "", term or "").upper().removesuffix(".TW")
    if not t:
        return None
    if t in _LISTS["by_code"]:
        market, name = _LISTS["by_code"][t]
        return market, t, name
    code = _LISTS["by_name"].get(t)
    if code is None:
        hits = [(name, c) for name, c in _LISTS["by_name"].items() if t in name]
        hits.sort(key=lambda h: len(h[0]))
        code = hits[0][1] if hits else None
    if code is None:
        return None
    market, name = _LISTS["by_code"][code]
    return market, code, name


def _num(value) -> Optional[float]:
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _quotes(targets: list[tuple[str, str, str]]) -> dict:
    channels = "|".join(f"{m}_{c}.tw" for m, c, _ in targets)
    data = _get_json(f"https://mis.twse.com.tw/stock/api/getStockInfo.jsp?ex_ch={channels}&json=1&delay=0")
    return {str(row.get("c")): row for row in data.get("msgArray", [])}


def _roc_to_iso(day: str) -> str:
    """The exchange writes dates in the ROC calendar: 115/10/02 -> 2026-10-02."""
    parts = day.split("/")
    try:
        return f"{int(parts[0]) + 1911}-{int(parts[1]):02d}-{int(parts[2]):02d}"
    except (IndexError, ValueError):
        return day


def _recent_days(code: str, today: datetime, days: int = 10) -> list[tuple[str, float, float | None]]:
    """(date, close, volume in lots) of a listed stock, newest last (this and last month)."""
    out: list[tuple[str, float, float | None]] = []
    for back in (1, 0):
        first = (today.replace(day=1) - timedelta(days=1)).replace(day=1) if back else today.replace(day=1)
        try:
            data = _get_json("https://www.twse.com.tw/exchangeReport/STOCK_DAY?response=json"
                             f"&date={first:%Y%m%d}&stockNo={code}", timeout=8)
        except Exception:  # noqa: BLE001
            continue
        for row in data.get("data") or []:
            close = _num(row[6]) if len(row) > 6 else None
            shares = _num(row[1]) if len(row) > 1 else None
            if close is not None:
                out.append((_roc_to_iso(str(row[0])), close,
                            round(shares / 1000) if shares is not None else None))
    return out[-days:]


def _session(q: dict, now: datetime) -> str:
    """收盤 once the 13:30 close has printed (or the quote is from an earlier day), else 盤中.

    「台積電最近走勢」 called a 13:30 price the close and also an intraday one - the reply
    has to know which it is holding.
    """
    day, clock = str(q.get("d") or ""), str(q.get("t") or "")
    if day and day < f"{now:%Y%m%d}":
        return "收盤"
    return "收盤" if clock >= "13:30:00" else "盤中"


def _range_line(days: list[tuple[str, float, float | None]]) -> tuple[dict, str]:
    """What the recent days actually show, so a reply does not invent 「帶量」 or 「新高」."""
    closes = [c for _d, c, _v in days]
    volumes = [v for _d, _c, v in days if v]
    stats = {"days": len(days), "from": days[0][0], "to": days[-1][0],
             "first_close": closes[0], "last_close": closes[-1],
             "high_close": max(closes), "low_close": min(closes)}
    line = (f"近 {len(days)} 個交易日（{days[0][0][5:]}～{days[-1][0][5:]}）收盤在 "
            f"{min(closes):g}～{max(closes):g} 元之間，從 {closes[0]:g} 到 {closes[-1]:g}")
    if volumes:
        stats["avg_volume_lots"] = round(sum(volumes) / len(volumes))
        line += f"，日均量約 {stats['avg_volume_lots']:,} 張"
    return stats, line


def _quote(payload: dict) -> ToolResult:
    terms = [str(s).strip() for s in (payload.get("stocks") or []) if str(s).strip()][:5]
    if not terms:
        return results.fail("no_stock", "要查哪一檔？給我股票名稱或代號，例如「台積電」「2330」。")
    try:
        _load_lists()
    except Exception as exc:  # noqa: BLE001
        return results.fail("source_unreachable", f"證交所的資料暫時連不上（{type(exc).__name__}），沒有拿到股價。")
    targets, unknown = [], []
    for term in terms:
        found = _resolve(term)
        (targets.append(found) if found else unknown.append(term))
    if not targets:
        return results.fail("stock_not_found", f"上市櫃股票裡找不到：{'、'.join(unknown)}。")
    try:
        live = _quotes(targets)
    except Exception as exc:  # noqa: BLE001
        return results.fail("source_unreachable", f"即時股價暫時連不上（{type(exc).__name__}）。")
    now = datetime.now(TAIPEI)
    lines, rows = [], []
    for market, code, name in targets:
        q = live.get(code) or {}
        last, prev = _num(q.get("z")), _num(q.get("y"))
        price = last if last is not None else _num((q.get("b") or "").split("_")[0])
        stamp = f"{q.get('d', '')[:4]}-{q.get('d', '')[4:6]}-{q.get('d', '')[6:8]} {q.get('t', '')}".strip()
        row = {"code": code, "name": name, "market": "上市" if market == "tse" else "上櫃",
               "price": price, "previous_close": prev, "open": _num(q.get("o")),
               "high": _num(q.get("h")), "low": _num(q.get("l")), "as_of": stamp,
               "session": _session(q, now), "volume_lots": _num(q.get("v"))}
        if price is not None and prev:
            row["change"] = round(price - prev, 2)
            row["change_pct"] = round((price - prev) / prev * 100, 2)
        recent_line = ""
        if payload.get("history", True) and market == "tse":
            days = _recent_days(code, now)
            row["recent_closes"] = [(d, c) for d, c, _v in days]
            if days:
                row["recent"], recent_line = _range_line(days)
        rows.append(row)
        if price is None:
            lines.append(f"{name}（{code}）目前沒有成交價（{stamp}）")
            continue
        change = (f"，比前一交易日 {row['change']:+g}（{row['change_pct']:+.2f}%）" if "change" in row else "")
        volume = f"，成交量 {row['volume_lots']:,.0f} 張" if row["volume_lots"] else ""
        lines.append(f"{name}（{code}）{row['session']} {price:g} 元{change}{volume}，資料時間 {stamp}"
                     + (f"；{recent_line}" if recent_line else ""))
    summary = "；".join(lines) + "。"
    # 「台積電今天股價多少」 on a Sunday was answered with Thursday's close and no word
    # that the market was shut (2026-10-25): the day of the data is said when it is
    # not today.
    days_seen = {str(r.get("as_of") or "")[:10] for r in rows if r.get("as_of")}
    if days_seen and now.strftime("%Y-%m-%d") not in days_seen:
        last = sorted(days_seen)[-1]
        if len(last) == 10:
            summary = (f"今天沒有開盤，以下是最近一個交易日（{int(last[5:7])}/{int(last[8:10])}）的資料："
                       + summary)
    if unknown:
        summary += f" 找不到：{'、'.join(unknown)}。"
    return results.ok(summary, {"quotes": rows, "not_found": unknown, "source": "TWSE/TPEx 公開資料"},
                      executed=True, verified=True, verification_evidence=["exchange_open_data"])


def _map(args: dict) -> dict:
    stocks = args.get("stocks")
    if isinstance(stocks, str):
        stocks = re.split(r"[、,，\s]+", stocks)
    return {"stocks": stocks or [], "history": args.get("history", True)}


_SPECS = [
    ToolSpec(
        name="stock_quote",
        description=("台股（上市、上櫃）股價，直接讀證交所／櫃買中心公開資料："
                     "最新成交價（標明盤中或收盤）、前一交易日收盤、漲跌、成交量、資料時間，"
                     "上市股還附近 10 個交易日的收盤區間與日均量可看走勢。"
                     "問股價、漲跌、走勢一律先用這個，不要用網路搜尋拼湊；回覆要講資料是哪一天、幾點的，"
                     "量能、高低點只講工具給的數字，沒給的（例如歷史新高）不要自己說。"
                     "stocks 只放使用者問到的股票（1–5 個名稱或代號），例如問台積電就是 [\"台積電\"]。"),
        parameters_schema={"type": "object", "required": ["stocks"], "properties": {
            "stocks": {"type": "array", "items": {"type": "string"}},
            "history": {"type": "boolean", "description": "要不要附近 10 個交易日收盤（預設要）"}}},
        handler=_quote, capability=lambda: True, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="research",
        capability_category="query",
    ),
]

for _spec in _SPECS:
    register(_spec)
