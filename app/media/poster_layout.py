"""Words laid onto a picture in a real font: posters, cards, covers.

An image model draws text as shapes that look like writing - 「全台」 came back
「金台」 in the owner's tests - so the picture is drawn without words and the words
are set here: a title that fills the width it is given, a subtitle, a few detail
lines (date, place, phone), on a soft band so they read on any background.
"""

from __future__ import annotations

from typing import Optional

from app.media import text_draw as _td  # emoji drawn in the emoji font

POSITIONS = ("top", "center", "bottom")


STYLES = ("band", "box", "shadow", "outline", "accent", "underline", "plain")


def _fit_font(draw, text: str, max_width: int, start: int, minimum: int, role: str = ""):
    from app.media import design
    from app.media.video_editor import _font

    pick = (lambda px: design.font(role, px)) if role else _font
    size = start
    while size > minimum:
        font = pick(size)
        if _td.length(draw, text, font) <= max_width:
            return font
        size -= max(1, size // 12)
    return pick(minimum)


def _wrap(draw, text: str, font, width: int) -> list[str]:
    from app.media.video_editor import _wrap as wrap

    return wrap(draw, text, font, width)


def lay_out(img, *, title: str = "", subtitle: str = "", lines: Optional[list] = None,
            position: str = "bottom", color: str = "white", band: bool = True, font: str = "",
            align: str = "center", style: str = "", accent: str = ""):
    """The picture with the words set on it (a new RGB image).

    Nothing here is one fixed look: `position` may be "auto" (the calmest part of the
    picture, never over its subject), `color` "auto" (light or dark by what is behind
    the words), `accent` "" (the picture's own strongest colour), `font` a typeface
    role (黑體 / 細黑 / 粗黑 / 明體 / 楷體), `align` left / center / right, and `style`
    how the words stand off the picture (band / box / shadow / outline / accent /
    underline / plain). `band` is the older switch: False means outline."""
    from PIL import Image, ImageDraw, ImageFilter

    from app.media import design
    from app.media.video_editor import _font, _rgb

    base = img.convert("RGB")
    W, H = base.size
    unit = min(W, H)
    margin = int(W * 0.07)
    width = W - 2 * margin
    look = style if style in STYLES else ("band" if band else "outline")
    if position not in POSITIONS:
        position = design.calm_position(base)
    tone = _rgb(accent) if accent else _rgb(design.accent_color(base) or "#f5b942")
    probe = ImageDraw.Draw(base)
    role = design.font_role(font) if font else ""
    body = (lambda px: design.font(role if role in ("明體", "楷體") else "細黑" if role else "", px)
            if role else _font(px))
    blocks = []                                        # (lines, font, gap, kind)
    if title:
        tfont = _fit_font(probe, title, width, int(unit * 0.13), int(unit * 0.05), role)
        blocks.append((_wrap(probe, title, tfont, width), tfont, int(tfont.size * 0.15), "title"))
    if subtitle:
        sfont = body(max(14, int(unit * 0.05)))
        blocks.append((_wrap(probe, subtitle, sfont, width), sfont, int(sfont.size * 0.25), "subtitle"))
    detail = [str(x).strip() for x in (lines or []) if str(x).strip()]
    if detail:
        dfont = body(max(12, int(unit * 0.038)))
        wrapped = []
        for d in detail:
            wrapped += _wrap(probe, d, dfont, width)
        blocks.append((wrapped, dfont, int(dfont.size * 0.35), "detail"))
    if not blocks:
        return base
    spacing = int(unit * 0.03)
    heights = [len(ls) * f.size + max(0, len(ls) - 1) * g for ls, f, g, _k in blocks]
    total = sum(heights) + spacing * (len(blocks) - 1)
    pad = int(unit * 0.045)
    if position == "top":
        y0 = margin
    elif position == "center":
        y0 = (H - total) // 2
    else:
        y0 = H - margin - total
    if str(color or "").lower() == "auto":
        color = "#1e1e1e" if look in ("plain", "shadow", "underline") and design.light_behind(base, position) \
            else "white"
    fill = _rgb(color)
    dark_text = sum(fill) / 3 < 110
    widest = max(_td.length(probe, ln, f) for ls, f, _g, _k in blocks for ln in ls)

    def x_of(w: float) -> float:
        if align == "left":
            return margin
        if align == "right":
            return W - margin - w
        return (W - w) / 2

    out = base.copy()
    if look in ("band", "box"):
        # A soft band behind the words: dark under light text, light under dark text.
        shade = Image.new("L", (W, H), 0)
        x0 = (margin - pad) if look == "band" else x_of(widest) - pad
        x1 = (W - margin + pad) if look == "band" else x_of(widest) + widest + pad
        ImageDraw.Draw(shade).rounded_rectangle((x0, y0 - pad, x1, y0 + total + pad), radius=pad,
                                                fill=175 if look == "band" else 190)
        if look == "band":
            shade = shade.filter(ImageFilter.GaussianBlur(pad // 3 or 1))
        tint = Image.new("RGB", (W, H), (255, 255, 255) if dark_text else (0, 0, 0))
        out = Image.composite(tint, out, shade)
    if look in ("shadow", "underline", "accent"):
        ghost = Image.new("L", (W, H), 0)
        gd = ImageDraw.Draw(ghost)
        y = y0
        for (ls, f, gap, _k), _h in zip(blocks, heights):
            for ln in ls:
                off = max(2, f.size // 16)
                _td.draw_text(gd, (x_of(_td.length(probe, ln, f)) + off, y + off), ln, f, fill=200,
                              skip_emoji=True)
                y += f.size + gap
            y += spacing - gap
        ghost = ghost.filter(ImageFilter.GaussianBlur(max(2, unit // 160)))
        shadow = Image.new("RGB", (W, H), (255, 255, 255) if dark_text else (0, 0, 0))
        out = Image.composite(shadow, out, ghost)
    draw = ImageDraw.Draw(out)
    y = y0
    stroke = (255, 255, 255) if dark_text else (0, 0, 0)
    for (ls, font_, gap, kind), _h in zip(blocks, heights):
        for ln in ls:
            w = _td.length(draw, ln, font_)
            x = x_of(w)
            ink = fill
            if look == "accent" and kind == "title":
                bp = int(font_.size * 0.18)
                draw.rounded_rectangle((x - bp, y - bp * 0.6, x + w + bp, y + font_.size + bp),
                                       radius=max(4, bp // 2), fill=tone)
                ink = design.contrast_on(tone)
            elif kind == "subtitle" and look in ("underline", "accent"):
                ink = tone if sum(tone) / 3 > 90 or not dark_text else fill
            _td.draw_text(draw, (x, y), ln, font_, fill=ink,
                          stroke_width=max(2, font_.size // 14) if look == "outline" else 0, stroke_fill=stroke)
            if look == "underline" and kind == "title":
                bar = max(4, font_.size // 10)
                draw.rectangle((x, y + font_.size + bar // 2, x + w, y + font_.size + bar // 2 + bar), fill=tone)
            y += font_.size + gap
        y += spacing - gap
    return out


def gradient(size: tuple[int, int], top: tuple, bottom: tuple):
    """A plain two-colour background, for a text-only card when no picture is drawn."""
    import numpy as np
    from PIL import Image

    W, H = size
    t = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None, None]
    col = np.asarray(top, np.float32) * (1 - t) + np.asarray(bottom, np.float32) * t
    return Image.fromarray(np.repeat(col, W, axis=1).clip(0, 255).astype(np.uint8), "RGB")
