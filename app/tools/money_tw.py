"""Everyday money questions in Taiwan: exchange rates and 統一發票對獎.

exchange_rate reads a free daily market rate (open.er-api.com; the Bank of Taiwan's own
pages answer scripts with a challenge page) and says it is a market reference, not
the bank's buying / selling price. invoice_lottery checks numbers against the
Ministry of Finance's two latest periods (app.agent.invoice_lottery).
"""

from __future__ import annotations

import re

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_CURRENCY = {"美金": "USD", "美元": "USD", "日圓": "JPY", "日幣": "JPY", "日元": "JPY", "歐元": "EUR",
             "人民幣": "CNY", "港幣": "HKD", "韓元": "KRW", "韓幣": "KRW", "英鎊": "GBP", "澳幣": "AUD",
             "加幣": "CAD", "新幣": "SGD", "新加坡幣": "SGD", "泰銖": "THB", "越南盾": "VND", "台幣": "TWD",
             "新台幣": "TWD", "瑞士法郎": "CHF", "紐幣": "NZD", "馬幣": "MYR", "菲律賓披索": "PHP",
             "印尼盾": "IDR"}


def _code(name: str) -> str:
    n = (name or "").strip()
    if re.fullmatch(r"[A-Za-z]{3}", n):
        return n.upper()
    for word, code in _CURRENCY.items():
        if word in n:
            return code
    return ""


def _available() -> bool:
    return True


def _rate(payload: dict) -> ToolResult:
    import httpx

    base = _code(payload.get("from_currency") or "USD")
    target = _code(payload.get("to_currency") or "TWD") or "TWD"
    if not base:
        return results.fail("unknown_currency", "我不認得這個幣別，請說美金、日圓、歐元這類名稱或 USD 這種代碼。")
    try:
        data = httpx.get(f"https://open.er-api.com/v6/latest/{base}", timeout=20).json()
    except Exception as e:  # noqa: BLE001
        return results.fail("rate_unavailable", f"現在連不到匯率資料（{type(e).__name__}）。")
    rate = (data.get("rates") or {}).get(target)
    if data.get("result") != "success" or not rate:
        return results.fail("rate_unavailable", "匯率資料暫時拿不到。")
    amount = payload.get("amount")
    when = str(data.get("time_last_update_utc") or "")[:16]
    out = {"from": base, "to": target, "rate": rate, "updated": when,
           "source": "exchangerate-api.com 市場參考匯率"}
    # This summary is the reply (the tool answers by itself), so it is said the way a
    # person would: it read 「1 USD ≈ 32.7809 TWD；100.00 USD ≈ 3,278.09 TWD（市場參考匯率，
    # 更新於 Tue, 10 Nov 2026 UTC；銀行實際買賣價會有價差）。」 (owner, 2026-11-10:
    # 「回復對話口語化一點 不要太像機器人」).
    a, b = _CURRENCY_ZH.get(base, base), _CURRENCY_ZH.get(target, target)
    line = f"現在 1 {a}大概是 {_plain(rate, 4)} {b}"
    if amount not in (None, ""):
        try:
            value = float(amount) * float(rate)
            out["amount"], out["converted"] = float(amount), round(value, 2)
            line = f"{_plain(float(amount), 2)} {a}大概是 {_plain(value, 2)} {b}（1 {a}約 {_plain(rate, 4)} {b}）"
        except (TypeError, ValueError):
            pass
    return results.ok(f"{line}。這是市場的參考匯率，銀行實際換的價格會差一點。", out,
                      executed=True, verified=True, verification_evidence=["rate_source_read"])


_CURRENCY_ZH = {"TWD": "台幣", "USD": "美金", "JPY": "日圓", "EUR": "歐元", "CNY": "人民幣", "HKD": "港幣",
                "KRW": "韓元", "GBP": "英鎊", "AUD": "澳幣", "CAD": "加幣", "SGD": "新幣", "THB": "泰銖",
                "VND": "越南盾", "MYR": "馬幣", "CHF": "瑞士法郎", "NZD": "紐幣", "PHP": "披索", "IDR": "印尼盾"}


def _plain(value, places: int) -> str:
    """A number without zeros it does not need: 3,278.09 / 100 / 32.78 / 0.2104."""
    text = f"{float(value):,.{places}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _months_of(period: str) -> tuple[int, int] | None:
    """「9-10月」「09-10月」「115年09-10月」 -> (9, 10)."""
    m = re.search(r"(\d{1,2})\s*[-–~～至到]\s*(\d{1,2})\s*月?", period or "")
    if not m:
        return None
    a, b = int(m.group(1)), int(m.group(2))
    return (a, b) if 1 <= a <= 12 and b == a + 1 and a % 2 == 1 else None


def _not_drawn_yet(want: str, periods: list[dict]) -> str:
    """The sentence for a period the two latest draws do not hold, or ''.

    「統一發票9-10月中獎號碼」 (2026-10-25) was answered with 07-08 and 05-06 and no word
    that 09-10 is drawn on 11/25. A period is drawn on the 25th of the month after it."""
    months = _months_of(want)
    if not months or any(_months_of(p.get("period", "")) == months for p in periods):
        return ""
    from datetime import date

    today = date.today()
    # The period meant is the latest one with these months that has already begun: asked in
    # January, 「11-12月」 is the one that ended weeks ago (it was read as next year's and
    # said to be drawn a year later).
    year = today.year if months[0] <= today.month else today.year - 1
    draw_month = months[1] + 1
    draw = date(year + (1 if draw_month > 12 else 0), (draw_month - 1) % 12 + 1, 25)
    label = f"{months[0]}-{months[1]}月"
    if draw > today:
        return f"{label}那一期還沒開獎，{draw.month}/{draw.day} 才開獎。"
    return f"{label}那一期不在最近兩期裡，這裡只查得到最近兩期。"


def _invoice(payload: dict) -> ToolResult:
    from app.agent import invoice_lottery

    periods = invoice_lottery.fetch()
    if not periods:
        return results.fail("invoice_site_unavailable", "財政部的中獎號碼網頁現在讀不到，等一下再試。")
    numbers = payload.get("numbers") or []
    if isinstance(numbers, str):
        numbers = re.findall(r"\d{3,8}", numbers)
    pending = _not_drawn_yet(str(payload.get("period") or ""), periods)
    if pending and not numbers:
        lines = [f"{p['period']}：特別獎 {p['special']}、特獎 {p['grand']}、頭獎 {'、'.join(p['first'])}"
                 for p in periods[:1]]
        text = pending + "最近一期是 " + "；".join(lines) + "。"
        return results.ok(text, {"periods": periods, "not_drawn": True, "answer_ready": True,
                                 "answer_text": text},
                          executed=True, verified=True, verification_evidence=["mof_numbers_read"])
    if not numbers:
        lines = [f"{p['period']}：特別獎 {p['special']}、特獎 {p['grand']}、頭獎 {'、'.join(p['first'])}"
                 + (f"（領獎 {p['claim']}）" if p.get("claim") else "") for p in periods]
        return results.ok("最新中獎號碼：" + "；".join(lines), {"periods": periods},
                          executed=True, verified=True, verification_evidence=["mof_numbers_read"])
    want = str(payload.get("period") or "")
    if pending:
        # An invoice from a period not drawn yet cannot win in an older one: a match
        # there would be a false 「中獎了」.
        text = pending + "到時候再跟我說一次，我幫你對。"
        return results.ok(text, {"periods": periods, "not_drawn": True, "answer_ready": True,
                                 "answer_text": text},
                          executed=True, verified=True, verification_evidence=["mof_numbers_read"])
    checked = []
    for p in periods:
        if want and want not in p["period"]:
            continue
        for n in numbers:
            checked.append({"number": n, "period": p["period"], **invoice_lottery.check(str(n), p)})
    won = [c for c in checked if c.get("won")]
    maybe = [c for c in checked if c.get("maybe")]
    if won:
        head = "中獎了：" + "、".join(f"{c['number']}（{c['period']} {c['prize']} {c['amount']}）" for c in won)
    elif maybe:
        head = "末三碼有對到：" + "、".join(f"{c['number']}（{c['period']}）" for c in maybe)
    else:
        head = f"這 {len(numbers)} 張在最近兩期都沒有中獎。"
    return results.ok(head, {"checked": checked, "periods": periods}, executed=True, verified=True,
                      verification_evidence=["mof_numbers_read", f"checked:{len(checked)}"])


def _m_rate(args: dict) -> dict:
    return {k: args.get(k) for k in ("from_currency", "to_currency", "amount")}


def _m_invoice(args: dict) -> dict:
    return {"numbers": args.get("numbers") or [], "period": args.get("period") or ""}


for _spec in (
    ToolSpec(
        name="exchange_rate", capability_category="research",
        description="查外幣匯率或換算金額（美金、日圓、歐元、人民幣…對台幣或彼此）。結果是每日更新的市場"
                    "參考匯率，回覆要說明銀行實際買賣價會不同。",
        parameters_schema={"type": "object", "properties": {
            "from_currency": {"type": "string", "description": "原幣別，例如 美金、日圓、USD"},
            "to_currency": {"type": "string", "description": "換成的幣別（預設台幣）"},
            "amount": {"type": "number", "description": "要換算的金額（選填）"}}},
        handler=_rate, capability=_available, payload_mapper=_m_rate,
        risk_level="low", state=STABLE, has_integration_test=True, domain="research",
    ),
    ToolSpec(
        name="invoice_lottery", capability_category="research",
        description="統一發票對獎：用財政部最新兩期中獎號碼核對使用者的發票號碼（8 碼或末 3 碼）；"
                    "不給號碼就列出最新中獎號碼。",
        parameters_schema={"type": "object", "properties": {
            "numbers": {"type": "array", "items": {"type": "string"},
                        "description": "發票號碼（8 位數或末 3 碼），可多張"},
            "period": {"type": "string",
                       "description": "使用者講到哪一期就放，例如「9-10月」；沒講就不放"}}},
        handler=_invoice, capability=_available, payload_mapper=_m_invoice,
        risk_level="low", state=STABLE, has_integration_test=True, domain="research",
    ),
):
    register(_spec)
