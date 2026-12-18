"""Text with emoji in it, drawn the way it reads: words in the chosen typeface, emoji
in Windows' own colour emoji font (Segoe UI Emoji).

The Chinese typefaces carry no emoji, so 「🎉 歡樂尾牙派對精華 🎉」 came out of the
owner's party film as 「□ 歡樂尾牙派對精華 □」 - the model writes emoji into titles and
subtitles, and nothing drew them. Each run is drawn in its own font on one shared
baseline. Without the emoji font the emoji are left out rather than drawn as boxes.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Optional

_EMOJI_SCALE = 0.86          # Segoe's emoji are wider than a CJK character at one size
_JOINERS = {0x200D, 0xFE0F, 0xFE0E}


def is_emoji(ch: str) -> bool:
    cp = ord(ch)
    return (0x1F000 <= cp <= 0x1FAFF or 0x2600 <= cp <= 0x27BF or 0x2B00 <= cp <= 0x2BFF
            or 0x2300 <= cp <= 0x23FF or 0x1F1E6 <= cp <= 0x1F1FF or cp in _JOINERS
            or 0xE0020 <= cp <= 0xE007F)


def has_emoji(text: str) -> bool:
    return any(is_emoji(ch) for ch in str(text or ""))


@lru_cache(maxsize=32)
def emoji_font(size: int):
    from PIL import ImageFont

    path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "seguiemj.ttf"
    try:
        return ImageFont.truetype(str(path), max(8, int(size * _EMOJI_SCALE)))
    except OSError:
        return None


def runs(text: str) -> list[tuple[str, bool]]:
    """The text cut into (piece, is_emoji) runs; joiners stay with their emoji."""
    out: list[tuple[str, bool]] = []
    for ch in str(text or ""):
        e = is_emoji(ch)
        if out and out[-1][1] == e:
            out[-1] = (out[-1][0] + ch, e)
        else:
            out.append((ch, e))
    return out


def _size(font) -> int:
    return int(getattr(font, "size", 0) or 16)


def length(draw, text: str, font) -> float:
    """Width of the whole text, emoji measured in the emoji font."""
    if not has_emoji(text):
        return draw.textlength(text, font=font)
    total = 0.0
    efont = emoji_font(_size(font))
    for piece, emoji in runs(text):
        if emoji:
            if efont is not None:
                visible = "".join(ch for ch in piece if ord(ch) not in _JOINERS) or piece
                total += draw.textlength(visible, font=efont)
        else:
            total += draw.textlength(piece, font=font)
    return total


def draw_text(draw, xy, text: str, font, fill=None, *, stroke_width: int = 0,
              stroke_fill=None, skip_emoji: bool = False) -> None:
    """draw.text that can draw emoji. Same top-left placement as draw.text.
    `skip_emoji` leaves their space empty (a shadow or mask layer)."""
    if not has_emoji(text):
        draw.text(xy, text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=stroke_fill)
        return
    x, y = float(xy[0]), float(xy[1])
    ascent = font.getmetrics()[0] if hasattr(font, "getmetrics") else _size(font)
    baseline = y + ascent
    efont = emoji_font(_size(font))
    for piece, emoji in runs(text):
        if emoji:
            if efont is None:
                continue                      # no emoji font: left out, never a box
            if not skip_emoji:
                draw.text((x, baseline), piece, font=efont, anchor="ls", embedded_color=True)
            x += draw.textlength(piece, font=efont)
        else:
            draw.text((x, baseline), piece, font=font, fill=fill, anchor="ls",
                      stroke_width=stroke_width, stroke_fill=stroke_fill)
            x += draw.textlength(piece, font=font)


def bbox(draw, xy, text: str, font) -> tuple[float, float, float, float]:
    """Ink box of the text placed like draw.text at `xy`."""
    l, t, r, b = draw.textbbox(xy, "".join(ch for ch in text if not is_emoji(ch)) or " ", font=font)
    return l, t, max(r, xy[0] + length(draw, text, font)), b


def without_emoji(text: str) -> str:
    """For places that cannot draw them (a font without the emoji font present)."""
    return "".join(ch for ch in str(text or "") if not is_emoji(ch)).strip()


def available() -> Optional[bool]:
    return emoji_font(32) is not None
