"""Chinese numerals 零 … 九十九 (and ASCII / full-width digits) -> int. The ONE copy.

Eight modules each carried their own 一..十 table and four had their own 「十」 rule,
and they disagreed: 「十二」 was 12 in the reminder parser, 2 in the ordinal parser
(第十二個 picked the second item) and unknown in the news counter. A number is a
number; every caller now asks here and keeps only its own default for 「not a number」.
"""

from __future__ import annotations

DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4,
          "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def to_int(text: str) -> int | None:
    """十 -> 10, 十五 -> 15, 二十 -> 20, 二十五 -> 25, 八 -> 8, 12 -> 12; else None."""
    s = (text or "").strip()
    if not s:
        return None
    if s.isdecimal():
        return int(s)
    if s == "十":
        return 10
    if "十" in s:
        head_s, tail_s = s.split("十", 1)
        head = DIGITS.get(head_s) if head_s else 1
        tail = DIGITS.get(tail_s) if tail_s else 0
        if head is None or tail is None:
            return None
        return head * 10 + tail
    return DIGITS.get(s)
