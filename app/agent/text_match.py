"""Site-agnostic text matching for goal/candidate relevance.

Tokenizes mixed Chinese/English/numeric text (alnum words + CJK unigrams +
CJK bigrams) and scores token overlap. No site-specific logic.
"""

from __future__ import annotations

import re


def tokens(text: str) -> set[str]:
    s = (text or "").lower().strip()
    out = set(re.findall(r"[a-z0-9]+", s))
    cjk = [ch for ch in s if "一" <= ch <= "鿿"]
    out |= set(cjk)
    for i in range(len(cjk) - 1):
        out.add(cjk[i] + cjk[i + 1])
    out.discard("")
    return out


def relevance(query: str, text: str) -> float:
    """Token-overlap relevance of `text` to `query`, 0..1."""
    q = tokens(query)
    if not q:
        return 0.0
    t = tokens(text)
    if not t:
        return 0.0
    overlap = len(q & t) / len(q)
    return max(0.0, min(1.0, overlap))
