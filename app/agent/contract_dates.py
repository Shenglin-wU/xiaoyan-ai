"""Pull the dates that matter out of a Taiwanese property contract.

An estate agent's week runs on dates: 斡旋有效期, 簽約, 用印, 完稅, 交屋, 租約起訖,
專任委託期限. Missing one costs money or a client, and they are buried in a PDF nobody
re-reads.

Pure and offline. It reads dates and the words around them and reports what it found,
with the line it came from — it never books anything and never guesses a date that is
not written down. The caller shows the list, the owner confirms, and only then does
anything get scheduled: a reminder for a date 小言 misread is worse than no reminder,
because it is trusted.

民國 years are the normal form on these documents (115年3月5日 = 2026-03-05), and both
that and the Western form appear on the same page often enough that both are read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Optional

# 民國 1 = 1912. A year under 200 on a Taiwanese contract is 民國; over 1900 it is CE.
ROC_OFFSET = 1911
MAX_DATES = 20
CONTEXT_CHARS = 24


@dataclass(frozen=True)
class FoundDate:
    on: date
    label: str                 # what this date is, in the owner's words
    quote: str                 # the line it came from, so it can be checked
    kind: str                  # slug: signing / handover / lease_start / …

    def public(self) -> dict[str, Any]:
        return {"date": self.on.isoformat(), "label": self.label,
                "quote": self.quote, "kind": self.kind}


# The words that say what a date IS. Ordered: the first one found near the date wins,
# so a more specific phrase beats a general one.
_KINDS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("orbit_deadline", "斡旋有效期限", ("斡旋", "要約期限", "有效期限", "承諾期限")),
    ("lease_end", "租約到期", ("租賃期間至", "租期至", "租約至", "屆滿",
                             "租賃期滿", "起至")),
    ("lease_start", "租約起日", ("租賃期間自", "租期自", "租約自", "起租")),
    ("mandate_end", "委託期限屆滿", ("委託期限", "專任約", "一般約", "委任期間")),
    ("handover", "交屋", ("交屋", "點交", "交付日")),
    ("tax_clear", "完稅", ("完稅", "稅款繳納")),
    ("seal", "用印", ("用印",)),
    ("signing", "簽約", ("簽約", "訂約", "立約")),
    ("payment", "付款", ("付款", "給付", "支付", "價金")),
    ("deadline", "期限", ("期限前", "之前完成", "截止")),
)

# Cues that only describe a date they come BEFORE.
_LEADING_ONLY = frozenset({"起至"})
_CLAUSE_BREAK_RE = re.compile("[" + "，,、。；;" + chr(10) + "]")

_ROC_RE = re.compile(r"(?:民國)?\s*(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日號]")
_CE_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*[日號]")
_SLASH_RE = re.compile(r"(?<![\d/])(\d{2,4})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{1,2})(?![\d/])")


def _as_date(year: int, month: int, day: int) -> Optional[date]:
    if year < 200:
        year += ROC_OFFSET          # 民國
    if not (1900 <= year <= 2200):
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None                 # 2月30日 is not a date, it is a typo


def _classify(body: str, start: int, end: int) -> tuple[str, str]:
    """What this date is, decided by the NEAREST describing word.

    Taking the first cue in list order that appeared anywhere in the window put
    「完稅」 on the signing date and 「斡旋」 on the handover date, because a contract
    packs several clauses into two lines. Chinese contracts name the thing before
    the date — 「完稅日期為115年4月10日」 — so a cue in front counts for more than the
    same cue behind, and distance breaks the rest.
    """
    before = body[max(0, start - CONTEXT_CHARS):start]
    after = body[end:end + CONTEXT_CHARS]
    best: tuple[float, str, str] | None = None
    for kind, label, cues in _KINDS:
        for cue in cues:
            index = before.rfind(cue)
            if index >= 0:
                score = len(before) - index          # characters back from the date
            elif cue in _LEADING_ONLY:
                continue                             # 「自 A 起至 B」: 起至 describes B, not A
            else:
                index = after.find(cue)
                if index < 0:
                    continue
                # A word after the date belongs to it only within the same clause.
                # 「完稅日期為<date>，交屋日訂於…」 gave the completion date the
                # handover label, because 交屋 sat one character past the comma.
                if _CLAUSE_BREAK_RE.search(after[:index]):
                    continue
                score = index + 2                   # adjacency matters more than side
            if best is None or score < best[0]:
                best = (score, kind, label)
    return (best[1], best[2]) if best else ("date", "文件中的日期")


def _tidy(text: str) -> str:
    return " ".join((text or "").split())


def find_dates(text: str, *, limit: int = MAX_DATES) -> list[FoundDate]:
    """Every date in the document, with what the surrounding words call it.

    Duplicates on the same day AND the same meaning are collapsed: a contract
    repeats 交屋日 in the terms and again in the schedule, and listing it twice
    makes the owner check the same thing twice.
    """
    body = text or ""
    found: list[FoundDate] = []
    seen: set[tuple[str, str]] = set()
    for pattern, reader in ((_CE_RE, lambda m: (int(m.group(1)), int(m.group(2)), int(m.group(3)))),
                            (_ROC_RE, lambda m: (int(m.group(1)), int(m.group(2)), int(m.group(3)))),
                            (_SLASH_RE, lambda m: (int(m.group(1)), int(m.group(2)), int(m.group(3))))):
        for match in pattern.finditer(body):
            parsed = _as_date(*reader(match))
            if parsed is None:
                continue
            start = max(0, match.start() - CONTEXT_CHARS)
            context = body[start:match.end() + CONTEXT_CHARS]
            kind, label = _classify(body, match.start(), match.end())
            key = (parsed.isoformat(), kind)
            if key in seen:
                continue
            seen.add(key)
            found.append(FoundDate(on=parsed, label=label,
                                   quote=_tidy(context), kind=kind))
    found.sort(key=lambda f: f.on)
    return found[:limit]


def upcoming(dates: list[FoundDate], *, today: Optional[date] = None) -> list[FoundDate]:
    """Only the ones still ahead. A reminder for a date that has passed is noise."""
    now = today or date.today()
    return [d for d in dates if d.on >= now]


def describe(dates: list[FoundDate], *, today: Optional[date] = None) -> str:
    """The list, as a person would read it, with the line each date came from."""
    now = today or date.today()
    lines = []
    for item in dates:
        days = (item.on - now).days
        when = ("今天" if days == 0 else
                f"還有 {days} 天" if days > 0 else f"已經過了 {-days} 天")
        lines.append(f"・{item.on.isoformat()}（{when}）{item.label}")
        lines.append(f"    原文：{item.quote}")
    return chr(10).join(lines)
