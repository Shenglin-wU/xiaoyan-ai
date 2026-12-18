"""統一發票對獎 — the winning numbers from the Ministry of Finance, checked locally.

The two latest periods are read from invoice.etax.nat.gov.tw (index.html is the
newest, lastNumber.html the one before); a number is checked against them here, the
way the printed rules on that page say: 特別獎 / 特獎 need all 8 digits, 頭獎 all 8,
二獎 to 六獎 the last 7 down to the last 3 digits of a 頭獎 number. Only the last 3
digits given can only say 「maybe - check the whole number」.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Optional

_PAGES = ("https://invoice.etax.nat.gov.tw/index.html",
          "https://invoice.etax.nat.gov.tw/lastNumber.html")
_PRIZES = ((8, "頭獎", "20 萬元"), (7, "二獎", "4 萬元"), (6, "三獎", "1 萬元"),
           (5, "四獎", "4 千元"), (4, "五獎", "1 千元"), (3, "六獎", "200 元"))


def parse(html: str) -> dict[str, Any]:
    """{period, special, grand, first[], claim} from one numbers page; {} when unreadable."""
    period = ""
    m = re.search(r'class="etw-on"[^>]*title="([^"]*?)中獎號碼單"', html or "")
    if m:
        period = m.group(1).strip()
    flat = re.sub(r"<[^>]+>", "", html or "")
    flat = re.sub(r"(?<=\d)\s+(?=\d)", "", flat)        # 「54348 835」 is one number split in spans
    flat = re.sub(r"\s+", " ", flat)
    special = re.search(r"特別獎\s*(\d{8})", flat)
    grand = re.search(r"特獎\s*(\d{8})", flat)
    first_block = re.search(r"頭獎\s*((?:\d{8}\s*){1,6})", flat)
    if not (special and grand and first_block):
        return {}
    first = re.findall(r"\d{8}", first_block.group(1))
    claim = re.search(r"領獎期間自([^止]{6,40})止", flat)
    return {"period": period, "special": special.group(1), "grand": grand.group(1),
            "first": first, "claim": (claim.group(1).strip() + "止") if claim else ""}


def fetch(get: Optional[Callable[[str], str]] = None) -> list[dict]:
    """The latest two periods, newest first ([] when the site cannot be read)."""
    if get is None:
        import httpx

        def get(url: str) -> str:
            return httpx.get(url, timeout=20, follow_redirects=True).text
    out = []
    for url in _PAGES:
        try:
            parsed = parse(get(url))
        except Exception:  # noqa: BLE001 - one page missing is not both
            parsed = {}
        if parsed:
            out.append(parsed)
    return out


def check(number: str, period: dict) -> dict[str, Any]:
    """What one invoice number wins in one period."""
    digits = re.sub(r"\D", "", number or "")
    if len(digits) == 8:
        if digits == period["special"]:
            return {"won": True, "prize": "特別獎", "amount": "1,000 萬元"}
        if digits == period["grand"]:
            return {"won": True, "prize": "特獎", "amount": "200 萬元"}
        for size, prize, amount in _PRIZES:
            if any(digits[-size:] == f[-size:] for f in period["first"]):
                return {"won": True, "prize": prize, "amount": amount}
        return {"won": False}
    if len(digits) == 3:
        if any(digits == f[-3:] for f in period["first"]):
            return {"won": None, "maybe": True,
                    "note": "末三碼和頭獎一樣，至少中六獎 200 元；給我完整 8 碼可以看是不是更大的獎"}
        return {"won": False, "note": "末三碼沒對中（特別獎、特獎要看完整 8 碼）"}
    return {"won": None, "note": "發票號碼要 8 位數字（或末 3 碼）"}
