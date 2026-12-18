"""Screen shapes: every name a person uses for one, and any W:H.

「剪成抖音的」「也要一份 YouTube 的」「IG 貼文用」「電影那種寬螢幕」「2.35:1」 - the
editor used to take five fixed strings and drop anything else to the source shape.
One parser for the editor, the designer, the cover and the film maker.
"""

from __future__ import annotations

import re
from typing import Optional

NAMED = {"9:16": (9, 16), "16:9": (16, 9), "1:1": (1, 1), "4:5": (4, 5), "3:4": (3, 4),
         "4:3": (4, 3), "21:9": (21, 9), "2:3": (2, 3), "3:2": (3, 2), "5:4": (5, 4)}

# Where a video is going decides its shape; these are the words people use for it.
_PLATFORMS = (
    (("抖音", "tiktok", "reels", "reel", "shorts", "限時動態", "story", "直式", "直的", "直版", "手機"), "9:16"),
    (("ig貼文", "ig 貼文", "instagram 貼文", "instagram貼文", "ig post", "fb貼文", "臉書貼文"), "4:5"),
    (("方形", "正方形", "square"), "1:1"),
    (("電影", "寬螢幕", "cinema", "cinematic", "超寬"), "21:9"),
    (("youtube", "yt", "橫式", "橫的", "橫版", "電視", "電腦", "landscape", "簡報"), "16:9"),
    (("舊電視", "4:3"), "4:3"),
)
_RATIO_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[:：x×/比]\s*(\d+(?:\.\d+)?)")
MIN_RATIO, MAX_RATIO = 1 / 4, 4.0


def ratio(aspect) -> Optional[tuple[float, float]]:
    """(w, h) for a named shape, a platform word or any W:H; None for 「original」
    (keep the source's shape) or something that is not a shape."""
    text = str(aspect or "").strip()
    if not text or text.lower() in ("original", "原始", "原本", "原尺寸", "auto"):
        return None
    if text in NAMED:
        return NAMED[text]
    m = _RATIO_RE.search(text)
    if m:
        w, h = float(m.group(1)), float(m.group(2))
        if w > 0 and h > 0 and MIN_RATIO <= w / h <= MAX_RATIO:
            return (w, h)
        return None
    low = text.lower()
    for words, shape in _PLATFORMS:
        if any(word in low for word in words):
            return NAMED[shape]
    return None


def normalize(aspect) -> str:
    """The shape as 「W:H」 (a named one when it is one), or 「original」."""
    r = ratio(aspect)
    if r is None:
        return "original"
    for name, shape in NAMED.items():
        if abs(shape[0] / shape[1] - r[0] / r[1]) < 0.005:
            return name
    w, h = r
    return f"{w:g}:{h:g}"


def value(aspect) -> Optional[float]:
    """Width over height, or None for the source's own shape."""
    r = ratio(aspect)
    return r[0] / r[1] if r else None


def nearest(aspect, allowed) -> str:
    """The closest of `allowed` (e.g. the shapes an image model can draw) to `aspect`."""
    want = value(aspect)
    if want is None:
        return list(allowed)[0]
    return min(allowed, key=lambda a: abs((value(a) or 1.0) - want))
