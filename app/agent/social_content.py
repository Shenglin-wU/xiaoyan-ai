"""Utilities for separating social-post body text from assistant framing.

The user-facing draft may include review instructions ("tell me OK to publish"),
section separators, markdown styling, or status notes. Those belong in Xiaoyan's UI,
never in the text pasted into Facebook / Threads / IG.
"""

from __future__ import annotations

import re


_DROP_SUBSTRINGS = (
    "\u8349\u7a3f",          # draft
    "\u8acb\u78ba\u8a8d",    # please confirm
    "\u78ba\u8a8d\u5167\u5bb9",
    "\u544a\u8a34\u6211",    # tell me
    "\u8ddf\u6211\u8aaa",    # tell me
    "\u8abf\u6574\u98a8\u683c",
    "\u66f4\u6eab\u99a8",
    "\u66f4\u5e7d\u9ed8",
    "\u500b\u4eba\u6545\u4e8b",
    "\u6539\u7528\u82f1\u6587",
    "\u99ac\u4e0a\u6539\u7248",
    "\u518d\u5e6b\u4f60",    # then help you
    "\u767c\u6587\u6846",
    "\u9001\u51fa",
    "\u767c\u51fa",
    "\u767c\u4f48",
    "\u767c\u5e03",
    "\u5c1a\u672a\u767c",
    "\u72c0\u614b",
    "\u8aaa\u660e",
    "\u53ef\u7de8\u8f2f",
    "\u8907\u88fd\u6587\u7ae0",
)

_DROP_LINE_PATTERNS = (
    re.compile(r"^\s*[-*_]{3,}\s*$"),
    re.compile(r"^\s*(?:\ud83d\udccb\s*)?(?:facebook|fb)?\s*[\u767c\u8cbc]?\u6587?\u8349\u7a3f\s*$", re.I),
    re.compile(r"^\s*(?:hashtag|hashtags?)\s*[:：]?\s*$", re.I),
    re.compile(r"^\s*(?:\u6a19\u984c|\u958b\u5834|\u6b63\u6587)\s*[:：]?\s*$"),
)


def _strip_md(line: str) -> str:
    line = re.sub(r"^\s*>\s?", "", line)
    # Markdown headings use "# " with a space. Hashtags like #端午節 are content.
    line = re.sub(r"^\s*#{1,6}\s+", "", line)
    line = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line)
    line = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
    line = re.sub(r"__([^_]+)__", r"\1", line)
    line = line.replace("**", "")
    return line.strip()


def _should_drop(line: str) -> bool:
    plain = _strip_md(line).strip()
    if not plain:
        return False
    if any(p.match(plain) for p in _DROP_LINE_PATTERNS):
        return True
    low = plain.lower()
    if "ok" in low and any(s in plain for s in ("\u767c", "\u78ba\u8a8d", "\u544a\u8a34\u6211")):
        return True
    return any(s in plain for s in _DROP_SUBSTRINGS)


def clean_social_post_body(text: str) -> str:
    """Return only the body that should be pasted/published on a social platform."""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    kept: list[str] = []
    for raw in lines:
        line = _strip_md(raw)
        if not line:
            if kept and kept[-1] != "":
                kept.append("")
            continue
        if _should_drop(line):
            continue
        kept.append(line)

    while kept and kept[0] == "":
        kept.pop(0)
    while kept and kept[-1] == "":
        kept.pop()
    out = "\n".join(kept)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out
