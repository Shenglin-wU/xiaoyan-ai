"""A Windows path written inside a sentence - the one reader.

Seven places each had a pattern of their own (survey, 2026-11-11). They disagreed:
「打開 C:/Users/example/Desktop/報價單.xlsx」 was a path to three of them and nothing to two
(forward slashes); 「…\\剪影片(最終版)\\a.mp4」 was whole for one, cut at 「(最終版」 by
another and at 「剪影片」 by a third. A bracket belongs to the path when it is closed
inside it, and to the sentence when it is not (「（存在 C:\\x\\y.txt）」).

Known limit, the same everywhere: a path with a space in it ends at the space unless it
is one of the document forms below, which run to their extension.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

_STOP = r"\s\"'<>|?*，。、；：「」『』`"
# Drive-rooted (C:\… or C:/…) or UNC (\\…). The drive letter must not follow another
# letter, so a URL scheme (https://) is never a drive.
PATH_RE = re.compile(r"(?<![A-Za-z])([A-Za-z]:[\\/][^" + _STOP + r"]*|\\\\[^" + _STOP + r"]+)")
# What says WHERE rather than what the job is: a link or a path (for comparing requests).
PATH_OR_LINK_RE = re.compile(r"https?://\S+|" + PATH_RE.pattern)

_CLOSERS = {")": "(", "）": "（", "]": "[", "】": "【"}
_TRAILING = ".。,，;；!！"


def trimmed(candidate: str) -> str:
    """The candidate without what belongs to the sentence around it: closing punctuation,
    and a closing bracket that was not opened inside the path."""
    out = candidate
    # A bracket closed without having been opened inside the path closes something in the
    # sentence: the path ends before it (「（C:\x\Downloads）裡」).
    opened = {opener: 0 for opener in _CLOSERS.values()}
    for at, ch in enumerate(out):
        if ch in opened:
            opened[ch] += 1
        elif ch in _CLOSERS:
            if opened[_CLOSERS[ch]] == 0:
                out = out[:at]
                break
            opened[_CLOSERS[ch]] -= 1
    return out.rstrip(_TRAILING)


def find(text: str) -> list[str]:
    """Every path in the text, in order, trimmed."""
    return [p for p in (trimmed(m.group(1)) for m in PATH_RE.finditer(str(text or ""))) if len(p) > 3]


def existing(text: str) -> list[Path]:
    """The paths in the text that are really there, in order."""
    out = []
    for raw in find(text):
        try:
            candidate = Path(raw)
            if candidate.exists():
                out.append(candidate)
        except OSError:
            continue
    return out


def replace(text: str, say: Callable[[str], str]) -> str:
    """The text with each path replaced by `say(path)`; what was trimmed off stays."""
    def one(match: re.Match) -> str:
        whole = match.group(1)
        path = trimmed(whole)
        if len(path) <= 3:
            return match.group(0)
        return say(path) + whole[len(path):]

    return PATH_RE.sub(one, str(text or ""))


def document_path_re(extensions: str) -> re.Pattern:
    """A path that ends in one of these extensions (a regex alternation, e.g.
    ``docx|pdf|txt``). It runs to the extension, so a file name with spaces is whole.
    The extension ends there: 「.doc」 is not found inside 「.docx」 or 「my.documents」."""
    return re.compile(
        r'["\']?((?:(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\)[^"\'<>|?*\n]+?\.(?:' + extensions
        + r')(?![A-Za-z0-9]))["\']?',
        re.IGNORECASE)
