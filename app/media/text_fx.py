"""Text effects drawn on the glyphs themselves - not a coloured box behind the words.

Owner, 2026-10-09: 「文字為什麼一直會有背景色？你文字沒有文字特效 只有簡單顏色變色加上文字背景色
這樣不合格」. Every viral subtitle sat on a dark band or an accent block and the only
"effect" was a word changing colour. High-view short videos dress the LETTERS: the
variety-show word (thick double outline with a 3D drop), neon glow, gradient fill,
a stacked 3D extrusion, sticker words with a fat white rim, a soft halo for calm films.
Each look reads on a busy picture by itself, so no background is needed.

`compose` gets a `paint` callable that draws the lines in place (the layout, the
characters lit for a mark and a typewriter reveal stay with the caller) and builds the
look from stacked silhouettes: offsets for depth, blur for glow, a vertical gradient for
the fill. Everything is drawn on the text's own band, not the whole frame.
"""

from __future__ import annotations

from typing import Callable

LOOKS = ("variety", "neon", "gradient", "extrude", "sticker", "glow", "outline")
SHINE_STEPS = 12                         # a light sweep across the letters, in steps

ZH = {"variety": "綜藝字（粗雙層描邊加立體陰影）", "neon": "霓虹發光字", "gradient": "漸層字",
      "extrude": "立體字", "sticker": "貼紙字（粗白邊加投影）", "glow": "柔光字", "outline": "白字黑邊"}


def _darker(rgb, k: float) -> tuple:
    return tuple(int(c * k) for c in rgb[:3])


def _lighter(rgb, k: float) -> tuple:
    return tuple(int(c + (255 - c) * k) for c in rgb[:3])


def pop_colour(tone) -> tuple:
    """A colour for lit words that stands apart from the accent (yellow, or a warm red
    when the accent is itself yellow)."""
    r, g, b = tone[:3]
    return (255, 92, 64) if r > 170 and g > 150 and b < 140 else (255, 226, 60)


def body_fill(look: str, fill, tone) -> tuple:
    """The letters' own colour: sticker words are coloured inside their white rim (white
    on white would vanish); the others keep the caller's colour."""
    if look == "sticker" and sum(fill[:3]) / 3 > 200:
        return vivid(tone) + (255,)
    return tuple(fill)


def vivid(tone) -> tuple:
    """The accent as a strong sticker colour: full saturation at a depth white letters'
    rim stands out from. A yellow or olive accent darkened turns muddy, so those hues
    move to a warm orange-red."""
    import colorsys

    r, g, b = (c / 255 for c in tone[:3])
    hue, _l, sat = colorsys.rgb_to_hls(r, g, b)
    if sat < 0.15:
        hue = 0.97                      # a grey picture: a hot pink
    elif 0.1 < hue < 0.2:
        hue = 0.03                      # yellow / olive: orange-red
    r, g, b = colorsys.hls_to_rgb(hue, 0.45, 0.9)
    return int(r * 255), int(g * 255), int(b * 255)


def compose(paint: Callable, size: tuple, look: str, fill, hot, tone, px: int, shine: int = -1):
    """The band of text in `look` (an RGBA PIL image of `size`).

    paint(draw, colour, stroke_width, stroke_colour, dx, dy): colour None draws each
    character in its own fill / lit colour; a colour draws the silhouette in it.
    `shine` 0..SHINE_STEPS-1 lays a slanted band of light across the letters, left to
    right over the steps (-1: none) - the gleam a hook title or a key line gets."""
    from PIL import Image, ImageDraw, ImageFilter

    w, h = size
    tone = tuple(tone[:3])
    # The depth, rim and glow colours come from the accent made vivid: taken straight
    # from a party's yellow light the 3D drop came out a muddy olive.
    tone = vivid(tone) if look in ("variety", "extrude", "gradient", "neon") else tone
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    def layer(colour=None, stroke=0, stroke_colour=None, dx=0, dy=0):
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        paint(ImageDraw.Draw(im), colour, stroke, stroke_colour or colour, dx, dy)
        return im

    def shadow(stroke, colour, off, blur, strength=1.0):
        im = layer(colour, stroke).filter(ImageFilter.GaussianBlur(max(1, blur)))
        if strength != 1.0:
            a = im.getchannel("A").point(lambda v: min(255, int(v * strength)))
            im.putalpha(a)
        out.alpha_composite(im, (off, off))

    if look == "variety":
        outer, inner = max(6, px // 5), max(3, px // 10)
        depth = max(4, px // 9)
        rim = _solid(layer((255, 255, 255, 255), outer))
        deep = _solid(layer(_darker(tone, 0.38) + (255,), outer))
        for k in range(depth, 0, -1):
            out.alpha_composite(deep, (k, k))
        out.alpha_composite(rim)
        out.alpha_composite(layer(_darker(tone, 0.8) + (255,), inner))
        out.alpha_composite(layer())
    elif look == "sticker":
        rim = max(5, px // 6)
        shadow(rim, (0, 0, 0, 200), max(3, px // 16), px // 10)
        out.alpha_composite(_solid(layer((255, 255, 255, 255), rim)))
        out.alpha_composite(layer())
    elif look == "neon":
        halo = layer(tone + (255,), max(3, px // 9)).filter(ImageFilter.GaussianBlur(max(4, px // 4)))
        out.alpha_composite(halo)
        out.alpha_composite(halo)
        out.alpha_composite(layer(_lighter(tone, 0.25) + (255,), max(2, px // 16)))
        out.alpha_composite(layer())
    elif look == "gradient":
        shadow(max(2, px // 12), (0, 0, 0, 210), max(2, px // 14), px // 9)
        out.alpha_composite(layer(_darker(tone, 0.35) + (255,), max(3, px // 12)))
        body = layer()
        # A vertical sweep over the letters: light at the top into the film's accent.
        bbox = body.getbbox()
        if bbox:
            import numpy as np

            arr = np.asarray(body).astype(np.float32)
            top, bottom = bbox[1], max(bbox[1] + 1, bbox[3])
            rows = np.clip((np.arange(h, dtype=np.float32) - top) / (bottom - top), 0.0, 1.0)[:, None, None]
            light, deep = np.array(_lighter(tone, 0.9), np.float32), np.array(_darker(tone, 0.85), np.float32)
            sweep = light * (1 - rows) + deep * rows
            arr[..., :3] = arr[..., :3] * 0.15 + sweep * 0.85
            body = Image.fromarray(arr.clip(0, 255).astype("uint8"), "RGBA")
        out.alpha_composite(body)
    elif look == "extrude":
        depth = max(5, px // 5)
        side = layer(_darker(tone, 0.45) + (255,), max(2, px // 20))
        for k in range(depth, 0, -1):
            out.alpha_composite(side, (k, k))
        out.alpha_composite(layer(_darker(tone, 0.25) + (255,), max(2, px // 18)))
        out.alpha_composite(layer())
    elif look == "outline":
        # White with a black edge - the subtitle most high-view Shorts use - drawn as
        # the plain path drew it (dark words get a white edge), so letters can move and
        # gleam in this look too.
        edge = (255, 255, 255, 255) if sum(fill[:3]) / 3 < 110 else (0, 0, 0, 255)
        out.alpha_composite(layer(edge, max(2, px // 12)))
        out.alpha_composite(layer())
    else:  # glow: a soft dark halo that lets plain words read over anything
        shadow(max(3, px // 9), (0, 0, 0, 255), 0, max(4, px // 5), 0.85)
        out.alpha_composite(layer((0, 0, 0, 150), max(1, px // 28)))
        out.alpha_composite(layer())
    if 0 <= shine < SHINE_STEPS:
        out.alpha_composite(_shine(layer(), shine, px, fill, tone))
    return out


def _solid(rim):
    """A rim with the small spaces enclosed inside each character filled in its own
    colour. The stroke closes most of them, but a counter a little wider than the rim
    (the boxes inside 誰) stayed open and the shadow under it showed through as black
    squares on a cover."""
    from PIL import Image, ImageDraw, ImageFilter

    w, h = rim.size
    alpha = rim.getchannel("A").point(lambda v: 255 if v > 40 else 0)
    mask = Image.new("L", (w + 2, h + 2), 0)
    mask.paste(alpha, (1, 1))
    ImageDraw.floodfill(mask, (0, 0), 128)               # everything reachable from outside
    # Grown by a pixel or two: the rim's soft edge round a hole let the shadow through as
    # a faint grey line.
    holes = mask.crop((1, 1, w + 1, h + 1)).point(lambda v: 255 if v == 0 else 0).filter(ImageFilter.MaxFilter(5))
    if not holes.getbbox():
        return rim
    colour = next((px for px in rim.getdata() if px[3] == 255), (255, 255, 255, 255))
    out = rim.copy()
    out.paste(Image.new("RGBA", (w, h), colour), (0, 0), holes)
    return out


def _shine(body, step: int, px: int, fill=(255, 255, 255), tone=(255, 200, 0)):
    """A slanted band of light over the letters' own shape, at sweep step `step`:
    white over coloured letters, a warm gold over white ones (white on white would
    not show)."""
    import numpy as np
    from PIL import Image

    alpha = np.asarray(body.getchannel("A"), dtype=np.float32) / 255.0
    cols = np.flatnonzero(alpha.max(axis=0) > 0)
    if cols.size == 0:
        return Image.new("RGBA", body.size, (0, 0, 0, 0))
    h, w = alpha.shape
    band = max(6.0, px * 0.55)
    x0, x1 = cols[0] - band * 2, cols[-1] + band * 2
    centre = x0 + (x1 - x0) * (step + 0.5) / SHINE_STEPS
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    light = np.exp(-(((xx + (yy - h / 2) * 0.45) - centre) / band) ** 2)
    out = np.zeros((h, w, 4), np.uint8)
    out[..., :3] = (255, 214, 90) if sum(fill[:3]) / 3 > 200 else (255, 255, 255)
    out[..., 3] = np.clip(alpha * light * 235, 0, 255).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def choose(kind: str, energy: str, mood: str, luma: float, key_seed: int) -> tuple[str, str]:
    """(title look, subtitle look) for this film, from what it shows: dark footage
    glows (neon for a lively one), a party or a fast montage gets the variety-show and
    sticker words, a talk the sticker / gradient that reads on a face, a calm film the
    soft halo or a gradient. The film's own seed picks among the ones that suit, and
    the title gets a heavier look than the subtitles where it can."""
    # Weighted by what 100 high-view Shorts use for their subtitles (white with a black
    # edge 30, coloured outline 21, variety-show 16 - docs/short_video_reference.md):
    # the plain readable one comes up most, the dressed ones by the footage.
    calm = mood in ("calm", "warm", "emotional", "lofi", "tender", "relaxing", "romantic") or \
        energy in ("low", "calm") or kind in ("scenic",)
    if luma < 60:
        pool = ("glow", "gradient") if calm else ("neon", "sticker", "variety")
    elif calm:
        pool = ("glow", "gradient", "outline")
    elif mood == "tech" or kind == "screen":
        pool = ("neon", "gradient", "sticker")
    elif kind in ("talking_head", "narrated"):
        pool = ("sticker", "variety", "gradient")
    else:
        pool = ("sticker", "variety", "gradient", "extrude")
    sub = pool[key_seed % len(pool)]
    # The title is the hook - the big words 81 of the 100 put up in the first three
    # seconds - and gets a dressed look.
    heavy = [p for p in ("variety", "sticker", "extrude", "neon", "gradient", "glow")
             if p != sub and (p in pool or p in ("variety", "sticker"))]
    title = heavy[(key_seed // 3) % len(heavy)]
    return title, sub
