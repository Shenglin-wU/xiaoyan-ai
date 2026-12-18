"""A reply that says how many it lists says the number it lists.

「下載資料夾裡有跟契約有關的 PDF，共有以下 6 個：」 followed by eight numbered files, on
the free key; 「共有 7 個」 over eight on the paid one (benchmark, 2026-11-05). The model
counts its own list wrong. A count is corrected only when the list right after it is
numbered 1..M with no gap and holds MORE items than the count said - a list SHORTER than
its count may be the first page of a longer result (「找到 103 個：」 then 15), and is left
as it is.
"""

from __future__ import annotations

import re

_COUNT_RE = re.compile(
    r"(共有?|總共(?:有)?|一共(?:有)?)(\s*以下\s*|\s*)"
    r"(\d+|[一二兩三四五六七八九十]+)(\s*)(個|份|筆|則|項|支|張|篇|件|封|首|家|間|位|種|點)")
_INTRODUCES_RE = re.compile(r"^\s*(?:檔案|檔|資料|結果|項目|地方)?\s*(?:，|,)?\s*(?:如下|以下|分別是|是|有)?\s*[：:]?\s*$")
_ITEM_RE = re.compile(r"^\s*(\d+)[.、)）]\s*\S")


def _number(word: str) -> int | None:
    if word.isdigit():
        return int(word)
    from app.agent import zh_numbers

    try:
        return zh_numbers.to_int(word)
    except Exception:  # noqa: BLE001 - not a number we can read: leave it
        return None


def _listed_after(text: str, at: int) -> int:
    """How many items the numbered list starting soon after `at` holds (1..M, no gap)."""
    lines = text[at:].splitlines()[1:]
    expected, started = 1, False
    for line in lines[:80]:
        m = _ITEM_RE.match(line)
        if m:
            if int(m.group(1)) != expected:
                return 0 if not started else expected - 1
            started, expected = True, expected + 1
            continue
        if not line.strip():
            continue
        if started:
            break
        if len(line.strip()) > 40:      # prose in between: not this count's list
            return 0
    return expected - 1 if started else 0


def correct_stated_count(text: str) -> str:
    if not text or "\n" not in text:
        return text
    out, last = [], 0
    for m in _COUNT_RE.finditer(text):
        said = _number(m.group(3))
        line_end = text.find("\n", m.end())
        if said is None or line_end < 0:
            continue
        # Only a count that introduces the list: 「這個社區總共有 2 間店面，附近生活機能
        #如下：」 is about the shops, and the list after it is something else (review,
        # 2026-11-07). After the unit only 「：」 / 如下 / 以下 / 是 may stand.
        if not _INTRODUCES_RE.match(text[m.end():line_end]):
            continue
        listed = _listed_after(text, line_end)
        if listed > said:
            out.append(text[last:m.start(3)] + str(listed))
            last = m.end(3)
    if not out:
        return text
    return "".join(out) + text[last:]
