"""The look of one deck - designed for that deck, not picked from a shelf.

Owner, 2026-11-15: 「他只有一種風格…我要他做任何風格他只有小言風格」, then 「不要寫死板型，
小言要會動腦，API 要能真實協作」. Every deck used to come out navy / blue / cyan with the
same rings on its cover, whatever it was about and whatever was asked for.

So there is no list of themes here. The MODEL designs the deck it is making - its colours,
its typefaces, how titles are marked, how round the shapes are, what decorates the page -
from what the owner asked for and what the deck is about, and writes that down as `design`.
This module only turns that into something that can be drawn, and keeps it readable:

* a colour is whatever was written (#rrggbb); the ones left out are derived from the ones
  given, so three colours are a complete design;
* text that would not be readable on its background is put right (WCAG contrast), and
  what was changed is said in the result - a pale yellow title on white is a mistake, not
  a style;
* a typeface is a role (黑體 / 細黑 / 粗黑 / 明體 / 楷體 / 圓體) or any font name;
* decorations are shapes placed in percent of the slide, so the page can carry any motif;
* a COMPOSITION says how the pages are built - where the title lives (along the top, in a
  side panel, on a sheet of paper, beside a rail, inside a frame), how the cover and the
  chapter pages are composed, which way cards run. Owner, the same day: 「不是卡在一種版本內
  換顏色就是風格」 - two styles are two skeletons, not one skeleton in two colours.

When no design is given at all, one is still made for THIS deck from its own title (a hue,
light or dark, a typeface, a way of marking titles): two decks never come out the same.
"""
from __future__ import annotations

import colorsys
import hashlib
import re
from dataclasses import dataclass, field
from typing import Optional

RGB = tuple  # (r, g, b) 0-255

FONT_ROLES = {
    "黑體": ("Microsoft JhengHei", False), "細黑": ("Microsoft JhengHei Light", False),
    "粗黑": ("Microsoft JhengHei", True), "明體": ("PMingLiU", False), "楷體": ("DFKai-SB", False),
    "圓體": ("Microsoft JhengHei UI", False),
    "sans": ("Microsoft JhengHei", False), "serif": ("PMingLiU", False), "kai": ("DFKai-SB", False),
    "light": ("Microsoft JhengHei Light", False), "bold": ("Microsoft JhengHei", True),
}
TITLE_MARKS = ("bar", "underline", "band", "dot", "none")
BULLETS = ("dot", "dash", "square", "number", "check", "none")
CARD_STYLES = ("fill", "outline", "soft", "open")
# How a deck is COMPOSED - what makes two styles two styles and not one in two colours.
PAGES = ("plain", "side", "paper", "rail", "frame")        # how a content page is built
COVERS = ("full", "split", "poster", "frame", "band")      # how the cover is composed
SECTIONS = ("full", "number", "watermark")                 # how a chapter page is composed
CARD_FLOWS = ("columns", "rows", "grid")                   # which way cards run
FOOTERS = ("none", "line")
PAGE_NUMBERS = ("plain", "fraction", "pill", "none")
_PAGE_WORDS = {"plain": "標題在上", "side": "標題在側欄", "paper": "紙張內頁", "rail": "左側邊欄", "frame": "細線外框"}
_COVER_WORDS = {"full": "滿版", "split": "色塊分割", "poster": "海報大字", "frame": "外框置中", "band": "橫向色帶"}
SHAPES = ("rect", "ellipse", "triangle", "line", "ring", "pill", "diamond")
MAX_DECORATIONS = 10
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")
_NAMED = {"white": "#FFFFFF", "black": "#000000", "白": "#FFFFFF", "黑": "#000000"}


def rgb(value, default: Optional[RGB] = None) -> Optional[RGB]:
    """A colour as written (#rrggbb, #rgb, white / black), or `default`."""
    s = _NAMED.get(str(value or "").strip().lower(), str(value or "").strip())
    m = _HEX_RE.match(s)
    if not m:
        return default
    h = m.group(1)
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def hex_of(c: RGB) -> str:
    return "#%02X%02X%02X" % tuple(int(max(0, min(255, v))) for v in c)


def luminance(c: RGB) -> float:
    def lin(v):
        v = v / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = c
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast(a: RGB, b: RGB) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def mix(a: RGB, b: RGB, t: float) -> RGB:
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def is_dark(c: RGB) -> bool:
    return luminance(c) < 0.32


def readable(fg: RGB, bg: RGB, least: float = 4.5) -> RGB:
    """`fg` when it can be read on `bg`; else the same hue pushed toward black or white
    until it can; else plain black or white."""
    if contrast(fg, bg) >= least:
        return fg
    toward = (255, 255, 255) if is_dark(bg) else (0, 0, 0)
    for t in (0.25, 0.45, 0.65, 0.8):
        c = mix(fg, toward, t)
        if contrast(c, bg) >= least:
            return c
    return toward


def _turn(c: RGB, degrees: float, lightness: Optional[float] = None, saturation: Optional[float] = None) -> RGB:
    h, l, s = colorsys.rgb_to_hls(*(v / 255.0 for v in c))
    h = (h + degrees / 360.0) % 1.0
    r, g, b = colorsys.hls_to_rgb(h, l if lightness is None else lightness, s if saturation is None else saturation)
    return (int(r * 255), int(g * 255), int(b * 255))


@dataclass
class Look:
    bg: RGB
    surface: RGB
    text: RGB
    muted: RGB
    primary: RGB
    accent: RGB
    on_primary: RGB
    cover_bg: RGB
    cover_text: RGB
    cover_accent: RGB
    palette: list
    bg_to: Optional[RGB] = None            # a gradient on content slides: bg -> bg_to
    bg_angle: float = 90.0
    cover_to: Optional[RGB] = None
    cover_angle: float = 135.0
    cover_align: str = "left"
    cover_image: str = ""
    title_font: str = "Microsoft JhengHei"
    title_bold: bool = True
    body_font: str = "Microsoft JhengHei"
    title_align: str = "left"
    title_size: int = 28
    title_mark: str = "bar"
    title_color: RGB = (0, 0, 0)
    corner: float = 0.08
    card_style: str = "fill"
    bullet: str = "dot"
    decorations: list = field(default_factory=list)
    motion: bool = True
    concept: str = ""
    given: bool = False                    # the model wrote the design (else it was made here)
    logo: str = ""                         # the brand's own logo: on the cover and in the corner
    art: bool = False                      # the page's decorations were made here (design named none)
    page: str = "plain"                    # how a content page is built (PAGES)
    outer: RGB = (40, 40, 40)              # what a sheet of paper lies on (page "paper")
    cover_layout: str = "full"             # COVERS
    section_layout: str = "full"           # SECTIONS
    card_flow: str = "columns"             # CARD_FLOWS
    footer: str = "none"                   # FOOTERS
    page_number: str = "plain"             # PAGE_NUMBERS
    panel_side: str = "left"               # which side a title panel / rail stands on
    panel_width: float = 28.0              # a title panel's width, percent of the slide
    from_logo: bool = False                # the colours were taken from the logo
    notes: list = field(default_factory=list)   # what was put right for readability

    def on(self, bg: RGB, want: Optional[RGB] = None, least: float = 4.5) -> RGB:
        """A text colour for this background: `want` (or the body text) made readable."""
        return readable(want if want is not None else self.text, bg, least)

    def colour(self, name, default: Optional[RGB] = None) -> RGB:
        """A colour by role name (primary / accent / text / muted / surface / background /
        on_primary) or as written."""
        key = str(name or "").strip().lower()
        roles = {"primary": self.primary, "accent": self.accent, "text": self.text, "muted": self.muted,
                 "surface": self.surface, "background": self.bg, "bg": self.bg, "on_primary": self.on_primary,
                 "cover": self.cover_bg}
        if key in roles:
            return roles[key]
        return rgb(name, default if default is not None else self.accent)


def colours_of_logo(path: str) -> dict:
    """The brand's colours, read off its logo: {primary, second, ink} (any may be missing).

    A deck asked for 「in <a company>'s style」 came out orange with green - a guess; that
    company's own logo is a red ring beside charcoal lettering (2026-11-15). Whatever the
    brand, its style is what its logo shows, not what a model remembers. The most common strong colour is the brand colour, a
    second strong colour of another hue is its partner, the most common dark neutral is
    the lettering."""
    try:
        from collections import Counter

        from PIL import Image

        img = Image.open(path).convert("RGBA")
        img = Image.alpha_composite(Image.new("RGBA", img.size, (255, 255, 255, 255)), img).convert("RGB")
        # The pixels as they are: shrunk with averaging, a red mark beside charcoal
        # lettering came out as a dull maroon blend of the two (measured: 200,49,66 read
        # as 125,54,62) and the deck took the blend for the brand's colour.
        scale = min(1.0, 400.0 / max(img.size))
        small = img.resize((max(1, int(img.size[0] * scale)), max(1, int(img.size[1] * scale))), Image.NEAREST)
        counted = Counter(small.tobytes()[i:i + 3] for i in range(0, small.size[0] * small.size[1] * 3, 3))
        buckets: dict = {}
        for raw, count in counted.items():
            key = (raw[0] >> 4, raw[1] >> 4, raw[2] >> 4)
            best = buckets.get(key)
            buckets[key] = (count + (best[0] if best else 0), raw if not best or count > best[2] else best[1],
                            max(count, best[2] if best else 0))
        found = sorted(((n, tuple(raw)) for n, raw, _top in buckets.values()), reverse=True)[:24]
    except Exception:  # noqa: BLE001 - unreadable: no colours from it
        return {}
    out: dict = {}
    strong = []
    for count, c in found:
        h, l, s = colorsys.rgb_to_hls(*(v / 255.0 for v in c))
        if l > 0.9:
            continue
        if s >= 0.35 and 0.15 < l < 0.8:
            strong.append((count * s * s, c, h))
        elif l < 0.32 and s < 0.3 and "ink" not in out:
            out["ink"] = c
    # The brand's colour is the vivid one: each candidate counts by how much of it there
    # is and how pure it is. A second strong colour of another hue is its partner.
    strong.sort(reverse=True)
    if strong:
        out["primary"] = strong[0][1]
        hue = strong[0][2]
        for score, c, h in strong[1:]:
            if min(abs(h - hue), 1 - abs(h - hue)) > 0.11 and score >= strong[0][0] * 0.04:
                out["second"] = c
                break
    return out


def _is_picture(path: str) -> bool:
    try:
        from pathlib import Path

        f = Path(str(path or ""))
        return bool(str(path or "").strip()) and f.is_file() and f.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp", ".gif"}
    except Exception:  # noqa: BLE001
        return False


def _font(value, default=("Microsoft JhengHei", False)) -> tuple:
    name = str(value or "").strip()
    if not name:
        return default
    return FONT_ROLES.get(name) or FONT_ROLES.get(name.lower()) or (name[:60], False)


def _number(value, low, high, default):
    try:
        return max(low, min(high, float(value)))
    except (TypeError, ValueError):
        return default


def _decorations(items, look: Look) -> list:
    out = []
    for item in (items or [])[:MAX_DECORATIONS]:
        if not isinstance(item, dict):
            continue
        shape = str(item.get("shape") or "rect").lower()
        if shape not in SHAPES:
            continue
        w, h = _number(item.get("w"), 0.2, 140, 0), _number(item.get("h"), 0.2, 140, 0)
        if not w or not h:
            continue
        out.append({"shape": shape, "x": _number(item.get("x"), -40, 140, 0), "y": _number(item.get("y"), -40, 140, 0),
                    "w": w, "h": h, "color": look.colour(item.get("color"), look.accent),
                    "opacity": _number(item.get("opacity"), 3, 100, 100),
                    "rotate": _number(item.get("rotate"), -360, 360, 0),
                    "on": str(item.get("on") or "all").lower()})
    return out


ART_KINDS = ("orbs", "bands", "rings", "corner", "bars", "arcs")


def art(look: "Look", seed: str) -> list:
    """Background art for a deck whose design names no decorations: a few large, quiet
    shapes in the deck's own colours, placed by the deck's own seed.

    Owner, 2026-11-15, on three decks 小言 made: 「背景很單調…很敷衍」 - every page was one
    flat colour, because the model wrote colours and left the page bare. The shapes keep
    to the corners and edges of a content page (never under the words) and are large on
    the cover and the chapter pages."""
    n = int(hashlib.sha1(("art" + str(seed or "deck")).encode("utf-8")).hexdigest(), 16)

    def pick(shift, *options):
        return options[(n >> shift) % len(options)]

    dark = is_dark(look.bg)
    tone = look.accent if contrast(look.accent, look.bg) >= 1.25 else look.primary
    other = look.primary if contrast(look.primary, look.bg) >= 1.25 else mix(look.text, look.bg, 0.5)
    on_cover = look.cover_accent
    faint = 24 if dark else 17              # (10 % could not be seen at all on a white page)
    j = (n >> 20) % 7                      # a few percent of jitter, so no two decks align
    kind = pick(3, *ART_KINDS)
    out: list = []

    def add(shape, x, y, w, h, color, opacity, on, rotate=0):
        out.append({"shape": shape, "x": x, "y": y, "w": w, "h": h, "color": color, "opacity": opacity,
                    "rotate": rotate, "on": on})

    if kind == "orbs":
        add("ellipse", 72 + j, -24, 38, 68, on_cover, 20, "cover")
        add("ellipse", 60 + j, 58, 20, 36, on_cover, 12, "cover")
        add("ellipse", 87 + j * 0.5, 68, 24, 43, tone, faint, "content")
        add("ellipse", 80, 88, 11, 20, other, faint, "content")
        add("ellipse", -12, 50 + j, 36, 64, tone, faint + 3, "section")
    elif kind == "bands":
        for k in range(3):
            add("rect", 58 + k * 9 + j, -20, 5, 150, on_cover, 16 - k * 3, "cover", rotate=28)
        add("rect", 90 + j * 0.4, 62, 2.2, 60, tone, faint + 4, "content", rotate=28)
        add("rect", 95 + j * 0.4, 62, 2.2, 60, other, faint, "content", rotate=28)
        add("rect", 70 + j, -20, 6, 150, tone, faint + 2, "section", rotate=28)
    elif kind == "rings":
        add("ring", 62 + j, -34, 56, 100, on_cover, 20, "cover")
        add("ring", 86 + j * 0.5, 64, 26, 46, tone, faint + 3, "content")
        add("ring", -14, 40 + j, 40, 71, tone, faint + 3, "section")
    elif kind == "corner":
        add("rect", 74 + j, -46, 60, 80, on_cover, 16, "cover", rotate=34)
        add("rect", 91, 78 + j * 0.5, 22, 40, tone, faint + 2, "content", rotate=45)
        add("rect", -16, 66, 30, 54, tone, faint + 2, "section", rotate=45)
    elif kind == "bars":                   # rising bars: a deck about how things are going
        for k in range(5):
            add("rect", 64 + k * 6.6 + j * 0.5, 100 - (18 + k * 11), 4.6, 18 + k * 11, on_cover, 13 + k * 2, "cover")
        for k in range(4):
            add("rect", 88.5 + k * 2.6, 100 - (5 + k * 4.2), 1.9, 5 + k * 4.2, tone, faint + 4, "content")
        for k in range(4):
            add("rect", 80 + k * 5, 100 - (14 + k * 9), 3.6, 14 + k * 9, tone, faint + 2, "section")
    else:                                   # arcs: rings inside one another, off the corner
        for k in range(3):
            size = 54 - k * 15
            add("ring", 100 - size * 0.62 + j * 0.4, 100 - size * 1.1, size, size * 1.78, on_cover, 18 - k * 3, "cover")
        for k in range(2):
            size = 22 - k * 8
            add("ring", 100 - size * 0.6, 100 - size * 1.05, size, size * 1.78, tone, faint + 3, "content")
        add("ring", 70, -40 + j, 46, 82, tone, faint + 2, "section")
    return out


def own(seed: str) -> dict:
    """A design made for this deck when none was written: decided from the deck's own
    title, so two decks differ (and the same deck asked again looks the same)."""
    n = int(hashlib.sha1(str(seed or "deck").encode("utf-8")).hexdigest(), 16)
    hue = (n % 360) / 360.0
    dark = (n >> 9) % 6 == 0
    # Calm colours: a look nobody asked for should not shout.
    r, g, b = colorsys.hls_to_rgb(hue, 0.30 if not dark else 0.68, 0.42 if not dark else 0.38)
    primary = (int(r * 255), int(g * 255), int(b * 255))
    accent = _turn(primary, (150, 30, 200, 60)[(n >> 12) % 4], 0.50 if not dark else 0.64, 0.52)
    bg = (18, 20, 26) if dark else mix((255, 255, 255), primary, 0.03)
    return {
        "colors": {"background": hex_of(bg), "primary": hex_of(primary), "accent": hex_of(accent)},
        "fonts": {"title": ("黑體", "明體", "粗黑", "楷體", "細黑")[(n >> 16) % 5],
                  "body": ("黑體", "黑體", "細黑")[(n >> 20) % 3]},
        "title": {"mark": TITLE_MARKS[(n >> 23) % 4], "align": ("left", "left", "center")[(n >> 26) % 3]},
        "shape": {"corner": (0.0, 0.06, 0.14, 0.3)[(n >> 28) % 4], "style": CARD_STYLES[(n >> 31) % 4]},
        "bullet": BULLETS[(n >> 34) % 5],
        "cover": {"align": ("left", "center")[(n >> 37) % 2]},
        # A deck nobody designed still gets a composition of its own, not one skeleton.
        "composition": {"page": PAGES[(n >> 55) % len(PAGES)],
                        "cover": ("full", "poster", "frame", "band", "split")[(n >> 58) % 5],
                        "section": SECTIONS[(n >> 61) % len(SECTIONS)],
                        "cards": ("columns", "columns", "rows")[(n >> 64) % 3],
                        "footer": FOOTERS[(n >> 66) % 2],
                        "side": ("left", "left", "right")[(n >> 70) % 3],
                        "panel_width": (24, 28, 32)[(n >> 72) % 3],
                        "page_number": ("plain", "fraction", "pill")[(n >> 68) % 3]},
    }


def parse(design, seed: str = "") -> Look:
    """The model's `design` as a Look that can be drawn and read."""
    logo = str((design or {}).get("logo") or "").strip() if isinstance(design, dict) else ""
    brand = colours_of_logo(logo) if _is_picture(logo) else {}
    given = isinstance(design, dict) and bool(design.get("colors") or design.get("fonts")
                                              or design.get("decorations") or design.get("composition")
                                              or brand)
    d = dict(design) if given else own(seed)
    colors = dict(d.get("colors")) if isinstance(d.get("colors"), dict) else {}
    notes: list = []
    if brand.get("primary"):
        # The logo decides the brand's colours; what was written beside it stays only
        # where the logo says nothing.
        colors["primary"] = hex_of(brand["primary"])
        colors["accent"] = hex_of(brand.get("second") or brand["primary"])
        if brand.get("ink"):
            colors["text"] = hex_of(brand["ink"])
        if rgb(colors.get("background")) is None or not is_dark(rgb(colors.get("background"))):
            colors["background"] = "#FFFFFF"
        colors.pop("surface", None)
        colors.pop("outer", None)
        d["colors"] = colors
        d.pop("palette", None)
        if isinstance(d.get("cover"), dict):
            # The cover's colours were written from the same guess at the brand (a
            # sunflower-yellow cover in front of a deck whose logo is red, live): the
            # logo decides them as well.
            d["cover"] = {k: v for k, v in d["cover"].items()
                          if k not in ("background", "to", "title_color", "accent")}

    bg = rgb(colors.get("background") or colors.get("bg"))
    primary = rgb(colors.get("primary"))
    text = rgb(colors.get("text"))
    if bg is None:
        bg = (255, 255, 255) if text is None or is_dark(text) else (16, 18, 24)
    dark = is_dark(bg)
    if primary is None:
        primary = rgb(colors.get("accent")) or ((120, 170, 255) if dark else (30, 80, 160))
    accent = rgb(colors.get("accent")) or _turn(primary, 150, 0.55 if not dark else 0.62, 0.65)
    if text is None:
        text = (236, 238, 242) if dark else (30, 34, 42)
    fixed = readable(text, bg)
    if fixed != text:
        notes.append("內文字色在背景上不夠清楚，已調整")
        text = fixed
    surface = rgb(colors.get("surface")) or mix(bg, (255, 255, 255) if dark else primary, 0.10 if dark else 0.07)
    muted = rgb(colors.get("muted")) or mix(text, bg, 0.42)
    muted = readable(muted, bg, 3.0)
    on_primary = readable(rgb(colors.get("on_primary")) or (255, 255, 255), primary)

    cover = d.get("cover") if isinstance(d.get("cover"), dict) else {}
    cover_bg = rgb(cover.get("background")) or (primary if not dark else bg)
    cover_text = readable(rgb(cover.get("title_color")) or ((255, 255, 255) if is_dark(cover_bg) else text), cover_bg)
    cover_accent = readable(rgb(cover.get("accent")) or accent, cover_bg, 3.0)

    title = d.get("title") if isinstance(d.get("title"), dict) else {}
    # Titles take the deck's own colour wherever it can be read on the background (gold
    # on black, navy on white). One that cannot (orange on white) gives way to the text's
    # colour - darkened until readable it became a muddy brown.
    wanted = rgb(title.get("color")) or primary
    title_color = wanted if contrast(wanted, bg) >= 3.0 else text
    if rgb(title.get("color")) and title_color != rgb(title.get("color")):
        notes.append("標題顏色在背景上不夠清楚，已調整")
    fonts = d.get("fonts") if isinstance(d.get("fonts"), dict) else {}
    title_font, title_bold = _font(fonts.get("title"), ("Microsoft JhengHei", True))
    if str(fonts.get("title") or "") in ("黑體", "sans", ""):
        title_bold = True
    body_font, _b = _font(fonts.get("body"))
    shape = d.get("shape") if isinstance(d.get("shape"), dict) else {}
    back = d.get("background") if isinstance(d.get("background"), dict) else {}

    palette = [rgb(c) for c in (d.get("palette") or [])]
    if not [c for c in palette if c]:
        second = accent if contrast(accent, primary) >= 1.25 else mix(text, bg, 0.35)
        palette = [primary, second, mix(primary, bg, 0.5), mix(text, bg, 0.55), mix(second, bg, 0.5),
                   mix(primary, text, 0.5), mix(text, bg, 0.78)]
    palette = [c for c in palette if c]
    look = Look(
        bg=bg, surface=surface, text=text, muted=muted, primary=primary, accent=accent, on_primary=on_primary,
        cover_bg=cover_bg, cover_text=cover_text, cover_accent=cover_accent, palette=palette,
        bg_to=rgb(back.get("to")), bg_angle=_number(back.get("angle"), 0, 360, 90.0),
        cover_to=rgb(cover.get("to")), cover_angle=_number(cover.get("angle"), 0, 360, 135.0),
        cover_align=str(cover.get("align") or "left").lower() if str(cover.get("align") or "left").lower() in
        ("left", "center", "right") else "left",
        cover_image=str(cover.get("image") or "").strip(),
        title_font=title_font, title_bold=title_bold, body_font=body_font,
        title_align="center" if str(title.get("align") or "").lower() == "center" else "left",
        title_size=int(_number(title.get("size"), 20, 44, 28)),
        title_mark=str(title.get("mark") or "bar").lower() if str(title.get("mark") or "bar").lower() in TITLE_MARKS
        else "bar",
        title_color=title_color,
        corner=_number(shape.get("corner"), 0.0, 0.5, 0.08),
        card_style=str(shape.get("style") or "fill").lower() if str(shape.get("style") or "fill").lower() in CARD_STYLES
        else "fill",
        bullet=str(d.get("bullet") or "dot").lower() if str(d.get("bullet") or "dot").lower() in BULLETS else "dot",
        motion=d.get("motion") is not False and str(d.get("motion") or "").lower() != "none",
        concept=str(d.get("concept") or "").strip()[:200], given=given, notes=notes)
    look.decorations = _decorations(d.get("decorations"), look)
    if "decorations" not in d and str(d.get("art") or "").lower() != "none":
        # The design names no decorations (an empty list is 「none, on purpose」): the
        # page is not left bare.
        look.decorations = art(look, str(seed) + str(d.get("concept") or ""))
        look.art = True
    look.logo = logo if _is_picture(logo) else ""
    look.from_logo = bool(brand.get("primary"))
    # ── composition: how the pages are built ─────────────────────────────────
    comp = d.get("composition") if isinstance(d.get("composition"), dict) else {}
    if not comp and isinstance(d.get("layout"), dict):
        comp = d["layout"]

    def one_of(value, allowed, default):
        v = str(value or "").strip().lower()
        return v if v in allowed else default

    look.page = one_of(comp.get("page"), PAGES, "plain")
    look.card_flow = one_of(comp.get("cards"), CARD_FLOWS, "columns")
    look.footer = one_of(comp.get("footer"), FOOTERS, "none")
    look.page_number = one_of(comp.get("page_number"), PAGE_NUMBERS, "plain")
    look.panel_side = one_of(comp.get("side"), ("left", "right"), "left")
    look.panel_width = _number(comp.get("panel_width"), 20, 40, 28.0)
    outer = rgb(colors.get("outer"))
    if outer is None:
        # Quiet: a sheet inside a border of the brand's full colour was all border.
        outer = mix(bg, (0, 0, 0), 0.5) if dark else mix(bg, primary, 0.2)
    if contrast(outer, bg) < 1.12:              # a sheet nobody can tell from what it lies on
        outer = mix(bg, (0, 0, 0) if not dark else (255, 255, 255), 0.25)
    look.outer = outer
    # A colour that is neither dark nor light (a brand's orange or red) cannot carry a
    # title well: white is too faint on it and black makes it dull. The cover then puts
    # it in a panel BESIDE a light page that carries the words - and always when there
    # is a logo to show, which needs the light page too.
    wants = one_of(comp.get("cover") or cover.get("layout"), COVERS, "")
    mid_tone = contrast((255, 255, 255), look.cover_bg) < 3.2 and not is_dark(look.cover_bg)
    if not wants:
        wants = "split" if (not dark and (bool(look.logo) or mid_tone)) else "full"
    elif wants in ("full", "poster", "frame") and look.logo and not dark and not rgb(cover.get("background")):
        # A logo is drawn for a light page: a cover filled with the brand's colour would
        # have nowhere to put it.
        look.cover_bg, look.cover_to = look.bg, None
        look.cover_text = readable(text, look.bg)
        look.cover_accent = readable(primary, look.bg, 2.0)
    look.cover_layout = wants
    if wants == "split" and look.from_logo:
        look.cover_bg, look.cover_to = look.primary, None
    look.section_layout = one_of(comp.get("section"), SECTIONS,
                                 "number" if wants in ("split", "band") else "watermark" if wants == "poster" else "full")
    return look


def describe(look: Look) -> str:
    """The look in a few words, for the reply."""
    kind = "深色" if is_dark(look.bg) else "淺色"
    role = next((k for k, v in FONT_ROLES.items() if v[0] == look.title_font and len(k) == 2
                 and (not v[1] or look.title_bold)), look.title_font)
    return (f"{kind}底（{hex_of(look.bg)}）、主色 {hex_of(look.primary)}、強調色 {hex_of(look.accent)}、"
            f"標題用{role}；版面：{_PAGE_WORDS.get(look.page, look.page)}、封面{_COVER_WORDS.get(look.cover_layout, '')}"
            + ("；顏色取自 logo" if look.from_logo else ""))
