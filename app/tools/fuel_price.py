"""fuel_price - today's CPC pump prices, read from CPC's own price service.

「這週油價會漲還是跌」 (2026-10-25) took four model rounds and three web searches, and the
reply cited articles from early October and July. CPC publishes its list prices as XML
(getCPCMainProdListPrice: product, price, unit, the moment the price took effect). Every
price seen is kept, so a later question can say how much it moved; the history service
refuses scripts, so the comparison starts from what this computer has seen.
"""

from __future__ import annotations

import json
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

SOURCE = "https://vipmbr.cpc.com.tw/cpcstn/listpricewebservice.asmx/getCPCMainProdListPrice"
# What people put in a car, in the order they ask.
PUMP = ("92無鉛汽油", "95無鉛汽油", "98無鉛汽油", "酒精汽油", "超級柴油")
_SHORT = {"92無鉛汽油": "92", "95無鉛汽油": "95", "98無鉛汽油": "98", "酒精汽油": "酒精汽油",
          "超級柴油": "柴油"}


def parse(xml_bytes: bytes) -> dict[str, dict]:
    """{product: {price, unit, since}} for the pump products."""
    root = ET.fromstring(xml_bytes)
    out: dict[str, dict] = {}
    for table in root.iter():
        if not table.tag.endswith("tbTable"):
            continue
        row = {c.tag.split("}")[-1]: (c.text or "").strip() for c in table}
        name = row.get("產品名稱", "")
        if name in PUMP and row.get("參考牌價"):
            out[name] = {"price": round(float(row["參考牌價"]), 1),
                         "unit": row.get("計價單位", "").replace(" ", ""),
                         "since": row.get("牌價生效時間", "")[:10]}
    if len(out) < 3:
        raise ValueError("fuel_prices_missing")
    return out


def _history_file() -> Path:
    from app import paths

    return Path(paths.DATA_ROOT) / "fuel_prices.json"


def _remember(prices: dict[str, dict]) -> dict[str, dict]:
    """Keep this week's prices; return the last different week seen before it."""
    path = _history_file()
    try:
        history = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        history = []
    since = next(iter(prices.values()))["since"]
    earlier = [h for h in history if h.get("since") != since]
    previous = earlier[-1]["prices"] if earlier else {}
    if not any(h.get("since") == since for h in history):
        history.append({"since": since, "prices": prices, "seen": time.time()})
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(history[-60:], ensure_ascii=False), encoding="utf-8")
    return previous


def _fetch() -> bytes:
    import urllib.request

    from app.providers import http_client_factory

    req = urllib.request.Request(SOURCE, headers={"User-Agent": "Mozilla/5.0 XiaoyanAI"})
    with urllib.request.urlopen(req, timeout=20, context=http_client_factory.urllib_context()) as r:
        return r.read()


def _price(payload: dict, *, fetch=None) -> ToolResult:
    try:
        prices = parse((fetch or _fetch)())
    except Exception as exc:  # noqa: BLE001
        return results.fail("source_unreachable", f"中油的牌價暫時讀不到（{type(exc).__name__}）。")
    previous = _remember(prices)
    since = next(iter(prices.values()))["since"]
    parts, moved = [], []
    for name in PUMP:
        p = prices.get(name)
        if not p:
            continue
        parts.append(f"{_SHORT[name]} {p['price']:g} 元")
        before = (previous.get(name) or {}).get("price")
        if before is not None and abs(p["price"] - before) >= 0.05:
            moved.append(p["price"] - before)
    y, m, d = since.split("-")
    text = f"中油牌價（{int(m)}/{int(d)} 起，每公升）：" + "、".join(parts) + "。"
    if previous:
        if not moved:
            text += "跟上一期比沒有調整。"
        else:
            avg = sum(moved) / len(moved)
            text += f"跟上一期比{'漲' if avg > 0 else '降'}了約 {abs(avg):.1f} 元。"
    text += "（下週價格中油通常週日中午公布；台塑石化可能差 0.1 元）"
    return results.ok(text, {"prices": prices, "since": since, "previous": previous,
                             "source": "台灣中油 牌價服務"},
                      executed=True, verified=True, verification_evidence=["cpc_list_price"])


register(ToolSpec(
    name="fuel_price",
    description=("台灣中油目前的加油站牌價（92／95／98 無鉛、酒精汽油、超級柴油，每公升）與生效日期，"
                 "直接讀中油官方牌價；這台電腦看過上一期的話也會說漲跌。問油價一律先用這個，"
                 "要猜下週漲跌才另外查新聞，並說明是預估。"),
    parameters_schema={"type": "object", "properties": {}},
    handler=_price, capability=lambda: True, payload_mapper=lambda a: {},
    risk_level="low", state=STABLE, has_integration_test=True, domain="research",
    capability_category="query",
))
