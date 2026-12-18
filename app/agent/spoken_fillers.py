"""Hesitation sounds removed from a request before it is routed.

Spoken requests carry them - 「嗯 那個 幫我查一下明天台北天氣」 - and they travelled
into the answers: the weather came back as 「嗯那個台北明天…」 and a reminder was
titled 「把那個 呃 報告的截止日期」. Only a sound that stands on its own is removed
(start of the sentence or between pauses), and 那個 / 就是 only at the very start
before a pause; 「那個檔案打開」 keeps its 那個. A message that is nothing but a
filler is returned unchanged, so 「嗯」 still reaches whatever answers it.
"""

from __future__ import annotations

import re

_SEP = r"[\s,，、…\.。~～]"
_HESITATION = r"(?:嗯+|呃+|欸+|誒+|唔+|ㄜ+|um+|uh+|erm+)"
_STANDALONE_RE = re.compile(rf"(?:(?<=^)|(?<={_SEP})){_HESITATION}(?={_SEP}|$)", re.I)
_LEADING_FILLER_RE = re.compile(rf"^(?:那個|就是|然後|這個)(?={_SEP})")
_EDGE = " ,，、…。~～"


def strip(text: str) -> str:
    original = text or ""
    t = original
    for _ in range(4):
        new = _STANDALONE_RE.sub("", t).lstrip(_EDGE)
        new = _LEADING_FILLER_RE.sub("", new).lstrip(_EDGE)
        if new == t:
            break
        t = new
    # Only the gap a removed sound leaves on one line; newlines are content (a pasted
    # post keeps its lines).
    t = re.sub(r"[ \t]{2,}", " ", t).strip()
    if t != original.strip():
        # 「明天，呃，下午兩點」 left 「明天，，下午兩點」: the two pauses around it are one.
        t = re.sub(r"([，,、])[ \t]*[，,、]", r"\1", t)
    return t or original
