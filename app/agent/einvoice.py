"""Taiwan e-invoice QR codes (電子發票證明聯) read into invoices.

The paper proof carries two QR codes. The LEFT one holds, at fixed places, the invoice
number (2 letters + 8 digits), the date (ROC yyyMMdd), the random code, the amount
before tax and the total (8 hex digits each), the buyer's and the seller's 統編 and a
24-character check; after it, colon-separated: the seller's own 10 characters, how many
items are in this code, how many in all, how the item names are encoded (0 Big5,
1 UTF-8, 2 Base64), then name:quantity:unit price for each item. The RIGHT one starts
with 「**」 and carries the items that did not fit (Ministry of Finance, 電子發票證明聯
一維及二維條碼規格說明).

OpenCV hands back valid UTF-8 as text and any other bytes one character per byte, so a
Big5 name is recovered exactly by encoding to latin-1 and decoding as Big5.
"""

from __future__ import annotations

import base64
import re
from datetime import date
from typing import Any

_NUMBER_RE = re.compile(r"^[A-Z]{2}\d{8}$")
_LEFT_RE = re.compile(r"^[A-Z]{2}\d{8}\d{7}\d{4}[0-9A-Fa-f]{8}[0-9A-Fa-f]{8}\d{8}\d{8}")


def is_left(text: str) -> bool:
    return bool(_LEFT_RE.match(str(text or "")))


def is_right(text: str) -> bool:
    return str(text or "").startswith("**")


def _text(field: str, encoding: str) -> str:
    """One item field in readable text, by the code's own encoding flag."""
    if encoding == "0" and all(ord(c) < 256 for c in field):
        try:
            return field.encode("latin-1").decode("big5")
        except UnicodeError:
            return field
    if encoding == "2":
        try:
            return base64.b64decode(field + "=" * (-len(field) % 4)).decode("utf-8")
        except (ValueError, UnicodeError):
            return field
    if all(ord(c) < 256 for c in field) and any(ord(c) > 127 for c in field):
        # UTF-8 bytes that came back one per character
        try:
            return field.encode("latin-1").decode("utf-8")
        except UnicodeError:
            return field
    return field


def _number(text: str) -> float | None:
    try:
        v = float(str(text).replace(",", ""))
    except ValueError:
        return None
    return int(v) if v == int(v) else v


def _items(fields: list[str], encoding: str) -> list[dict]:
    """name:qty:price triples; a Base64 code may carry the whole list as one field."""
    if encoding == "2" and len(fields) == 1:
        decoded = _text(fields[0], "2")
        if decoded != fields[0]:
            fields, encoding = decoded.split(":"), "1"
    out = []
    for i in range(0, len(fields) - 2, 3):
        name = _text(fields[i], encoding).strip()
        qty, price = _number(fields[i + 1]), _number(fields[i + 2])
        if name and qty is not None and price is not None:
            out.append({"name": name, "quantity": qty, "unit_price": price})
    return out


def parse_left(text: str) -> dict[str, Any] | None:
    """The invoice the left code describes, or None when it is not one."""
    s = str(text or "")
    if not is_left(s):
        return None
    number, roc, random_code = s[0:10], s[10:17], s[17:21]
    try:
        sales, total = int(s[21:29], 16), int(s[29:37], 16)
        day = date(int(roc[0:3]) + 1911, int(roc[3:5]), int(roc[5:7]))
    except ValueError:
        return None
    inv: dict[str, Any] = {"number": number, "date": day.isoformat(), "roc_date": roc,
                           "random_code": random_code, "sales_amount": sales, "total": total,
                           "buyer": s[37:45], "seller": s[45:53], "items": [],
                           "items_in_code": 0, "items_total": 0, "encoding": ""}
    rest = s[77:].split(":") if len(s) > 77 else []
    if len(rest) >= 5:
        inv["items_in_code"] = int(rest[2]) if rest[2].isdigit() else 0
        inv["items_total"] = int(rest[3]) if rest[3].isdigit() else 0
        inv["encoding"] = rest[4]
        inv["_fields"] = rest[5:]
        inv["items"] = _items(rest[5:], rest[4])
    return inv


def _joined_items(inv: dict, right: str) -> list[dict]:
    """The item list carried on across both codes, joined BEFORE it is read: the break
    can fall inside an item (or inside a Big5 character, or a Base64 run), and reading
    each side alone lost that item and shifted every one after it."""
    fields, rest, enc = list(inv.get("_fields") or []), right[2:], inv.get("encoding", "")
    if enc == "2":
        return _items(["".join(fields) + rest], "2")
    if not fields:
        joined = rest
    elif len(fields) % 3 == 0:
        joined = ":".join(fields) + ":" + rest
    else:
        joined = ":".join(fields) + rest
    return _items([f for f in joined.split(":")], enc)


def _place(code) -> tuple[str, tuple[float, float] | None]:
    if isinstance(code, (tuple, list)) and code:
        where = code[1] if len(code) > 1 else None
        return str(code[0]), (tuple(where) if where is not None else None)
    return str(code), None


def read(codes: list) -> list[dict]:
    """Every invoice in a photo's decoded codes (text, or (text, (x, y)) with the code's
    centre), each left code joined with the right code beside it."""
    lefts, rights = [], []
    for code in codes:
        text, where = _place(code)
        if is_left(text):
            inv = parse_left(text)
            if inv:
                lefts.append((inv, where))
        elif is_right(text):
            rights.append((text, where))
    for inv, where in lefts:
        if not rights or len(inv["items"]) >= inv["items_total"]:
            continue
        # Two receipts in one photo: the right code is the one just to the right of
        # this left code, never simply the next one detected.
        if where and all(w for _, w in rights):
            def gap(r):
                (x, y), (rx, ry) = where, r[1]
                return (0 if rx > x else 1, abs(ry - y) + abs(rx - x))
            pick = min(rights, key=gap)
        else:
            pick = rights[0]
        rights.remove(pick)
        inv["items"] = _joined_items(inv, pick[0])
    for inv, _ in lefts:
        inv.pop("_fields", None)
    return [inv for inv, _ in lefts]


def period_label(roc_date: str) -> str:
    """The lottery period of an invoice date: 「114年09-10月」."""
    y, m = int(roc_date[0:3]), int(roc_date[3:5])
    first = m if m % 2 else m - 1
    return f"{y}年{first:02d}-{first + 1:02d}月"


def items_text(items: list[dict], limit: int = 120) -> str:
    def one(it: dict) -> str:
        q = it.get("quantity")
        return f"{it['name']}×{q}" if q not in (None, 1) else str(it["name"])
    text = "、".join(one(it) for it in items)
    return text if len(text) <= limit else text[:limit - 1] + "…"


_DATE_RE = re.compile(r"^(\d{2,4})\D?(\d{1,2})\D?(\d{1,2})$")


def from_record(record: dict) -> dict[str, Any] | None:
    """An invoice the model read out of an e-mail (財政部 / a shop's 電子發票開立通知):
    {number, date, total, seller?, items?, source?}. Only a real invoice number, a real
    date and an amount make an invoice; anything else is None, never a guessed row."""
    number = re.sub(r"[\s\-]", "", str(record.get("number") or "")).upper()
    if not _NUMBER_RE.match(number):
        return None
    m = _DATE_RE.match(re.sub(r"\s", "", str(record.get("date") or "")))
    if not m:
        return None
    y, mo, d = (int(g) for g in m.groups())
    if y < 1911:
        y += 1911                            # 民國 (115/10/05)
    try:
        day = date(y, mo, d)
    except ValueError:
        return None
    total = _number(str(record.get("total") or "").replace("元", "").replace("NT$", "").strip())
    if total is None or total < 0:
        return None
    seller = re.sub(r"\D", "", str(record.get("seller") or ""))
    items = record.get("items") or ""
    if isinstance(items, str):
        items = [{"name": t.strip(), "quantity": 1} for t in re.split(r"[、,，;；\n]", items) if t.strip()]
    else:
        items = [{"name": str(i.get("name") or ""), "quantity": i.get("quantity", 1)}
                 for i in items if isinstance(i, dict) and i.get("name")]
    roc = f"{day.year - 1911:03d}{day.month:02d}{day.day:02d}"
    return {"number": number, "date": day.isoformat(), "roc_date": roc, "total": total,
            "seller": seller if len(seller) == 8 else "", "items": items,
            "source": str(record.get("source") or "")[:80]}
