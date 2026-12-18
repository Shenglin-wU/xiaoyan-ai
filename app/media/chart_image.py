"""A chart as a picture, drawn with Pillow (no plotting library is shipped).

The Excel file carries a native chart the owner can edit; this is the preview that
shows in the chat and can be pasted anywhere. Bars for categories, a line for a
series over time, a pie for shares. Labels are set in the Windows Chinese typeface
(app/media/design.font) so 「餐飲」 is never a row of boxes.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Sequence

W, H = 1600, 1000
_BG = (252, 251, 248)
_INK = (40, 42, 48)
_GRID = (225, 223, 218)
_PALETTE = [(46, 117, 182), (232, 112, 58), (88, 166, 92), (196, 78, 82), (140, 102, 186),
            (230, 172, 40), (60, 170, 175), (150, 150, 150)]


_UNIT = {"n": 1.0}


def _fmt(v: float) -> str:
    """One unit for the whole chart (set by render): 「0.9萬」 beside 「3.1萬」, never
    「9,376」 beside 「3.1萬」."""
    unit = _UNIT["n"]
    if unit >= 1e8:
        return f"{v / 1e8:.1f}億"
    if unit >= 1e4:
        return f"{v / 1e4:.1f}萬"
    return f"{v:,.0f}" if abs(v) >= 100 or float(v).is_integer() else f"{v:,.2f}"


def _nice_max(v: float) -> float:
    if v <= 0:
        return 1.0
    step = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * step:
            return m * step
    return 10 * step


def render(kind: str, labels: Sequence[str], series: Sequence[tuple[str, Sequence[float]]],
           title: str, out: Path) -> Path:
    """Draw and save a PNG. kind: bar / line / pie."""
    from PIL import Image, ImageDraw

    from app.media import design

    biggest = max((abs(v) for _name, vs in series for v in vs), default=0.0)
    _UNIT["n"] = 1e8 if biggest >= 1e8 else 1e4 if biggest >= 1e5 else 1.0
    img = Image.new("RGB", (W, H), _BG)
    d = ImageDraw.Draw(img)
    title_font = design.font("粗黑", 54)
    label_font = design.font("黑體", 28)
    small = design.font("黑體", 24)
    d.text((80, 50), title, font=title_font, fill=_INK)
    if kind == "pie":
        _pie(d, labels, series[0][1], label_font, small)
    else:
        _axes_chart(d, kind, labels, series, label_font, small)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "PNG")
    return out


def _axes_chart(d, kind, labels, series, label_font, small) -> None:
    left, top, right, bottom = 190, 170, W - 80, H - 170
    values = [v for _name, vs in series for v in vs]
    low = min(0.0, min(values or [0.0]))
    high = _nice_max(max(values or [1.0]))
    span = (high - low) or 1.0

    def y_of(v: float) -> float:
        return bottom - (v - low) / span * (bottom - top)

    for k in range(6):
        v = low + span * k / 5
        y = y_of(v)
        d.line((left, y, right, y), fill=_GRID, width=2)
        text = _fmt(v)
        tw = d.textlength(text, font=small)
        d.text((left - 16 - tw, y - 14), text, font=small, fill=_INK)
    n = max(1, len(labels))
    slot = (right - left) / n
    every = max(1, math.ceil(n / 14))                  # never more than ~14 labels under the axis
    for i, lab in enumerate(labels):
        if i % every:
            continue
        text = str(lab)
        while d.textlength(text, font=small) > slot * every - 8 and len(text) > 2:
            text = text[:-1]
        tw = d.textlength(text, font=small)
        d.text((left + slot * (i + 0.5) - tw / 2, bottom + 14), text, font=small, fill=_INK)
    if kind == "line":
        for s, (_name, vs) in enumerate(series):
            color = _PALETTE[s % len(_PALETTE)]
            pts = [(left + slot * (i + 0.5), y_of(v)) for i, v in enumerate(vs)]
            if len(pts) > 1:
                d.line(pts, fill=color, width=6, joint="curve")
            for x, y in pts:
                d.ellipse((x - 9, y - 9, x + 9, y + 9), fill=color)
            if n <= 16:
                for (x, y), v in zip(pts, vs):
                    text = _fmt(v)
                    d.text((x - d.textlength(text, font=small) / 2, y - 44), text, font=small, fill=color)
    else:
        k = max(1, len(series))
        bar = slot * 0.7 / k
        for s, (_name, vs) in enumerate(series):
            color = _PALETTE[s % len(_PALETTE)]
            for i, v in enumerate(vs):
                x0 = left + slot * i + slot * 0.15 + bar * s
                y0, y1 = sorted((y_of(v), y_of(0.0)))
                d.rounded_rectangle((x0, y0, x0 + bar - 4, y1), radius=6, fill=color)
                if n * k <= 24:
                    text = _fmt(v)
                    tw = d.textlength(text, font=small)
                    if tw < bar + 30:
                        d.text((x0 + (bar - 4) / 2 - tw / 2, y0 - 34), text, font=small, fill=_INK)
    if len(series) > 1:
        x = left
        for s, (name, _vs) in enumerate(series):
            color = _PALETTE[s % len(_PALETTE)]
            d.rectangle((x, H - 80, x + 28, H - 52), fill=color)
            d.text((x + 40, H - 84), str(name), font=label_font, fill=_INK)
            x += 80 + d.textlength(str(name), font=label_font)


def _pie(d, labels, values, label_font, small) -> None:
    total = sum(v for v in values if v > 0) or 1.0
    cx, cy, r = 560, 560, 330
    start = -90.0
    for i, (lab, v) in enumerate(zip(labels, values)):
        if v <= 0:
            continue
        sweep = 360.0 * v / total
        color = _PALETTE[i % len(_PALETTE)]
        d.pieslice((cx - r, cy - r, cx + r, cy + r), start, start + sweep, fill=color, outline=_BG, width=4)
        start += sweep
    y = 220
    for i, (lab, v) in enumerate(zip(labels, values)):
        if v <= 0 or y > H - 80:
            continue
        color = _PALETTE[i % len(_PALETTE)]
        d.rectangle((1000, y, 1032, y + 32), fill=color)
        d.text((1048, y - 2), f"{lab}  {v / total * 100:.0f}%（{_fmt(v)}）", font=label_font, fill=_INK)
        y += 56
