"""What the owner's mail says about money that keeps going out, and what fills the mailbox.

Owner, 2026-11-15, choosing from the pain points found online: 「不小心按了免費試用，每個月
被扣錢」 and 「Gmail 收不到信，說空間滿了」 - things an ordinary person notices only when the
bank statement or the bounce arrives.

Pure functions over the rows Gmail's own search shows (sender, subject, time, preview -
app/mail/gmail.rows_from): no money is moved and no mail is changed here.

* `subscriptions(rows)` - receipts, renewals and trial endings grouped by who sent them;
  a sender that charged in two different months, or says 訂閱 / 續訂 / 月費 / renew, is a
  subscription; a 「試用」 / trial ending is said first. Amounts are taken from the words
  only where a currency is written (NT$ 290 / US$9.99 / 290 元).
* `storage(text)` - 「已使用 14.2 GB (94%)」 / 「14.2 GB of 15 GB used」 from the page.
"""
from __future__ import annotations

import re
from typing import Any

# Gmail's own search for mail about money that repeats (receipts, renewals, trials).
SUBSCRIPTION_QUERY = (
    "(訂閱 OR 續訂 OR 自動續約 OR 自動扣款 OR 扣款成功 OR 付款成功 OR 收據 OR 月費 OR 年費 OR 試用 OR "
    "subscription OR renewal OR renew OR receipt OR invoice OR \"free trial\" OR \"trial ends\" OR "
    "\"your plan\" OR billing) newer_than:13m -in:spam")
# Gmail's own size search, largest first.
SIZE_QUERIES = (("larger:20M", "20 MB 以上"), ("larger:10M smaller:20M", "10～20 MB"),
                ("larger:5M smaller:10M", "5～10 MB"))

_MONEY_RE = re.compile(
    r"(?:NT\$|NTD|新台幣|TWD|US\$|USD|HK\$|\$|¥|JPY|€|EUR)\s?([\d,]+(?:\.\d{1,2})?)"
    r"|([\d,]+(?:\.\d{1,2})?)\s?(?:元|塊|NTD|TWD|USD)", re.I)
_RECURRING_RE = re.compile(r"訂閱|續訂|續約|自動扣款|月費|年費|每月|每年|subscription|renew|recurring|"
                           r"membership|會員費", re.I)
# 「plan / 方案」 alone says nothing about money: a free plan's
# welcome mail says 「Your plan: FREE」. It counts only beside an amount.
_PLAN_RE = re.compile(r"\bplan\b|方案", re.I)
_FREE_PLAN_RE = re.compile(r"\bfree\b|免費方案|免費版", re.I)
# Things bought once and delivered: a shop that mails a receipt for every parcel is not a
# subscription however many months it shows up in (measured: 蝦皮店到店 pickup receipts,
# 代收款繳款證明, in October and November).
_ONE_OFF_RE = re.compile(r"訂單|取件|取貨|包裹|配送|出貨|物流|代收|到店|宅配|運送|"
                         r"\border\b|shipped|shipping|delivery|delivered|parcel|package", re.I)
_TRIAL_RE = re.compile(r"試用|免費體驗|trial", re.I)
_TRIAL_ENDING_RE = re.compile(r"試用.{0,8}(?:結束|到期|即將|剩)|trial.{0,12}(?:end|expir|over)", re.I)
_RECEIPT_RE = re.compile(r"收據|發票|扣款|付款成功|已付款|購買|receipt|invoice|payment|charged|order", re.I)
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep",
                                       "oct", "nov", "dec"), 1)}


def _parts(row: str) -> dict[str, str]:
    """sender, subject, when, preview of one Gmail row ("" for what is missing)."""
    text = re.sub(r"^(?:未讀取|Unread|未读)\s*[，,]\s*", "", str(row or "")).strip().rstrip(".")
    parts = [p.strip() for p in re.split(r"\s*[,，]\s*", text) if p.strip()]
    when_at = next((i for i, p in enumerate(parts) if _looks_like_a_date(p)), -1)
    if when_at > 0:
        return {"sender": parts[0], "subject": "，".join(parts[1:when_at]), "when": parts[when_at],
                "preview": "，".join(parts[when_at + 1:])}
    return {"sender": parts[0] if parts else "", "subject": "，".join(parts[1:2]),
            "when": "", "preview": "，".join(parts[2:])}


def _looks_like_a_date(p: str) -> bool:
    return bool(re.fullmatch(r"(?:\d{4}/)?\d{1,2}/\d{1,2}|\d{1,2}月\d{1,2}日|(?:上午|下午)\d{1,2}:\d{2}|"
                             r"\d{1,2}:\d{2}(?:\s?[AP]M)?|[A-Za-z]{3}\s\d{1,2}|\d{1,2}\s[A-Za-z]{3}|"
                             r"\d{4}年\d{1,2}月\d{1,2}日", p.strip()))


def month_of(when: str) -> str:
    """A month key for a row's time ("" when it is today's clock or unreadable)."""
    w = (when or "").strip()
    m = re.match(r"(?:(\d{4})/)?(\d{1,2})/\d{1,2}$", w) or re.match(r"(?:(\d{4})年)?(\d{1,2})月", w)
    if m:
        return f"{m.group(1) or ''}-{int(m.group(2)):02d}"
    m = re.match(r"([A-Za-z]{3})\s\d{1,2}$|\d{1,2}\s([A-Za-z]{3})$", w)
    if m:
        return f"-{_MONTHS.get((m.group(1) or m.group(2)).lower()[:3], 0):02d}"
    return "now" if re.search(r"\d{1,2}:\d{2}", w) else ""


def _service(sender: str) -> str:
    s = re.sub(r"<[^>]*>|\"", "", sender or "").strip()
    s = re.sub(r"\s*(?:團隊|Team|Support|客服|帳單|Billing|No-?reply|noreply|通知)$", "", s, flags=re.I)
    return s or "（寄件者不明）"


def amounts(text: str) -> list[str]:
    out = []
    for m in _MONEY_RE.finditer(text or ""):
        raw = m.group(0).strip()
        if raw not in out:
            out.append(raw)
    return out[:3]


def subscriptions(rows: list[str]) -> list[dict[str, Any]]:
    """Senders that look like money going out again and again, the likeliest first."""
    groups: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        p = _parts(row)
        words = f"{p['subject']} {p['preview']}"
        if not (_RECURRING_RE.search(words) or _TRIAL_RE.search(words) or _RECEIPT_RE.search(words)
                or _PLAN_RE.search(words)):
            continue
        name = _service(p["sender"])
        g = groups.setdefault(name, {"service": name, "mails": 0, "months": set(), "amounts": [],
                                     "recurring_words": False, "trial": False, "trial_ending": False,
                                     "plan": False, "free_plan": False, "one_off": 0,
                                     "last": "", "subjects": []})
        g["mails"] += 1
        month = month_of(p["when"])
        if month:
            g["months"].add(month)
        for a in amounts(words):
            if a not in g["amounts"]:
                g["amounts"].append(a)
        recurring = bool(_RECURRING_RE.search(words))
        g["recurring_words"] = g["recurring_words"] or recurring
        g["plan"] = g["plan"] or bool(_PLAN_RE.search(words))
        g["free_plan"] = g["free_plan"] or bool(_FREE_PLAN_RE.search(words))
        if _ONE_OFF_RE.search(words) and not recurring:
            g["one_off"] += 1
        g["trial"] = g["trial"] or bool(_TRIAL_RE.search(words))
        g["trial_ending"] = g["trial_ending"] or bool(_TRIAL_ENDING_RE.search(words))
        if not g["last"]:
            g["last"] = p["when"]                    # rows come newest first
        if len(g["subjects"]) < 2 and p["subject"]:
            g["subjects"].append(p["subject"][:60])
    out = []
    for g in groups.values():
        months = len(g["months"] - {"now"}) + (1 if "now" in g["months"] else 0)
        bought_once_each_time = g["one_off"] == g["mails"]      # every mail is an order / a parcel
        repeat = months >= 2 and not bought_once_each_time
        priced_plan = g["plan"] and bool(g["amounts"]) and not g["free_plan"]
        if not (repeat or g["recurring_words"] or g["trial"] or priced_plan):
            continue                                  # one purchase, parcels, or a free plan
        kind = ("試用快到期" if g["trial_ending"] else "試用中" if g["trial"] and not repeat
                else "定期扣款" if repeat else "可能是訂閱")
        out.append({"service": g["service"], "kind": kind, "mails": g["mails"], "months_seen": months,
                    "amounts": g["amounts"][:3], "last": g["last"], "subjects": g["subjects"]})
    order = {"試用快到期": 0, "定期扣款": 1, "試用中": 2, "可能是訂閱": 3}
    out.sort(key=lambda s: (order[s["kind"]], -s["months_seen"], -s["mails"]))
    return out


# Where the account's storage is said in full. Measured 2026-11-15 on the owner's account:
# the Gmail page itself carries no storage line any more (no GB / % anywhere in its text or
# controls), while Google One's storage page says 「已使用 5.4 GB (共 15 GB)」 and each part
# (「Google 雲端硬碟4.41 GB」「Gmail0.55 GB」「Google 相簿0.42 GB」).
STORAGE_URL = "https://one.google.com/storage"

_STORAGE_RES = (
    re.compile(r"已使用\s*([\d.,]+)\s*(GB|MB|TB)\s*[（(]\s*(\d{1,3})\s*%"),
    re.compile(r"(?:已使用\s*)?([\d.,]+)\s*(GB|MB|TB)\s*(?:/|中的|of|[（(]\s*共)\s*([\d.,]+)\s*(GB|TB)", re.I),
    re.compile(r"(\d{1,3})\s*%\s*(?:已使用|used)", re.I),
)
_PART_RE = re.compile(r"(Google\s*雲端硬碟|Google\s*Drive|Gmail|Google\s*相簿|Google\s*Photos)\s*"
                      r"([\d.,]+)\s*(KB|MB|GB|TB)", re.I)
_PART_NAMES = {"drive": "雲端硬碟", "雲端硬碟": "雲端硬碟", "gmail": "Gmail", "相簿": "相簿", "photos": "相簿"}


def _gb(v: str, unit: str) -> float:
    n = float(v.replace(",", ""))
    u = unit.upper()
    return n / (1024 * 1024) if u == "KB" else n / 1024 if u == "MB" else n * 1024 if u == "TB" else n


def storage(text: str) -> dict[str, Any]:
    """How full the Google account's storage is, as the page says it; {} unknown.
    `parts` (largest first) say what takes the room: 雲端硬碟 / Gmail / 相簿."""
    t = text or ""
    out: dict[str, Any] = {}
    m = _STORAGE_RES[0].search(t)
    if m:
        out = {"used": f"{m.group(1)} {m.group(2)}", "percent": int(m.group(3))}
    elif (m := _STORAGE_RES[1].search(t)):
        used, total = _gb(m.group(1), m.group(2)), _gb(m.group(3), m.group(4))
        out = {"used": f"{m.group(1)} {m.group(2)}", "total": f"{m.group(3)} {m.group(4)}",
               "percent": int(round(100 * used / total)) if total else None}
    elif (m := _STORAGE_RES[2].search(t)):
        out = {"percent": int(m.group(1))}
    parts: dict[str, float] = {}
    for p in _PART_RE.finditer(t):
        key = next(v for k, v in _PART_NAMES.items() if k in p.group(1).lower())
        parts.setdefault(key, _gb(p.group(2), p.group(3)))
    if parts:
        out["parts"] = [{"name": k, "gb": round(v, 2)} for k, v in sorted(parts.items(), key=lambda kv: -kv[1])]
    return out
