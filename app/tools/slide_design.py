"""A designed deck - designed for what it is about, each time.

「我請他作成精美ppt，結果ppt只有打文字 沒有插圖、動畫」 gave decks a visual language; but it
was ONE language (navy / blue / cyan, the same rings on every cover), whatever was asked:
「我要他做任何風格他只有小言風格…不要寫死板型，小言要會動腦」 (owner, 2026-11-15).

Nothing about the look lives here any more. The model that writes the deck also designs
it (`design`: colours, typefaces, how titles are marked, how round the shapes are, what
decorates the page - see slide_look) and may lay a slide out itself (`canvas`). This module
draws what was designed, with layouts for the common shapes of content:

    bullets  title + points (+ an optional picture on the right)
    cards    2-4 short points as cards
    stats    「label: value」 pairs as big figures
    chart    a native, editable chart (bar / column / line / pie)
    table    rows of the same kind of thing (deals, a comparison, a timetable)
    section  a divider slide
    quote    one sentence that carries the slide, with who said it
    big      one number or statement, very large, with a line under it
    contact  a photo, the lines to reach someone, a QR code (boxes to fill when not given)
    canvas   free: text, shapes and pictures placed in percent of the slide

Text is sized to what a slide has to say, a card is as tall as its words, and points that
are all rows of one shape become a table. Text that could not be read on its background is
put right and said (slide_look.readable). Every run of text carries an East Asian font, so
no viewer falls back to empty boxes. No network: pictures are files the caller gives.
"""
from __future__ import annotations

import math
import re
import threading
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from app.tools import slide_look
from app.tools.slide_look import Look

W, H = Inches(13.333), Inches(7.5)
# How many points one slide of each layout holds. A longer list continues on
# 「（續）」 slides: 12 bullets used to become 8 and 6 cards 4, with nothing said.
PER_SLIDE = {"bullets": 8, "cards": 4, "stats": 4}
# A chart keeps every category and series up to these bounds; past them what was
# left out is reported, never dropped silently (it used to cut at 12 x 4).
MAX_CHART_CATEGORIES = 40
MAX_CHART_SERIES = 8
LAYOUTS = ("bullets", "cards", "stats", "chart", "section", "table", "quote", "big", "contact", "canvas",
           "steps", "compare", "picture")
# Layouts that SHOW something (a chart, figures, a table, a process, a comparison). Owner,
# 2026-11-15, on a 22-slide deck of nothing but points: 「人是看圖片比較多的…都是文字大家都會想睡覺」.
VISUAL_LAYOUTS = frozenset({"chart", "stats", "table", "steps", "compare"})
UNSOURCED = "＊數字為示意，請換成實際資料"
MAX_CANVAS_ELEMENTS = 40
_CHART_TYPES = {"bar": XL_CHART_TYPE.BAR_CLUSTERED, "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
                "line": XL_CHART_TYPE.LINE_MARKERS, "pie": XL_CHART_TYPE.PIE}
_ALIGN = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}
_SHAPES = {"rect": MSO_SHAPE.RECTANGLE, "ellipse": MSO_SHAPE.OVAL, "triangle": MSO_SHAPE.ISOSCELES_TRIANGLE,
           "line": MSO_SHAPE.RECTANGLE, "ring": MSO_SHAPE.DONUT, "pill": MSO_SHAPE.ROUNDED_RECTANGLE,
           "diamond": MSO_SHAPE.DIAMOND}

# The look of the deck being built. One deck is built at a time (_BUILDING).
_L: Look = slide_look.parse(None, "")
_BUILDING = threading.Lock()


def _c(color) -> RGBColor:
    return RGBColor(*[int(max(0, min(255, v))) for v in color])


# ── text helpers ─────────────────────────────────────────────────────────────

_NO_BOLD_CUT = frozenset({"PMingLiU", "MingLiU", "DFKai-SB", "標楷體", "新細明體"})


def _font(run, size, color=None, bold=False, face: str = ""):
    f = run.font
    f.size = Pt(size)
    f.bold = bold
    f.color.rgb = _c(color if color is not None else _L.text)
    face = face or _L.body_font
    if bold and face in _NO_BOLD_CUT:
        f.bold = False
    elif bold and face.endswith(" Light"):
        face = face[:-6]
    f.name = face
    rpr = run._r.get_or_add_rPr()
    for tag in ("a:ea", "a:cs"):
        el = rpr.find(qn(tag))
        if el is None:
            el = etree.SubElement(rpr, qn(tag))
        el.set("typeface", face)


def _text(slide, x, y, w, h, text, size, color=None, bold=False, align=PP_ALIGN.LEFT,
          anchor=MSO_ANCHOR.TOP, face: str = ""):
    box = slide.shapes.add_textbox(x, y, w, h)
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(0.05)
    lines = str(text).split("\n")
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        run = p.add_run()
        run.text = line
        _font(run, size, color, bold, face)
    return box


_TITLE_ONLY = 5      # a real title placeholder: outline view, accessibility, search


def _new_slide(prs):
    return prs.slides.add_slide(prs.slide_layouts[_TITLE_ONLY])


def _title(slide, x, y, w, h, text, size, color, anchor=MSO_ANCHOR.TOP, align=PP_ALIGN.LEFT):
    """Style the slide's own title placeholder instead of drawing a text box."""
    t = slide.shapes.title
    t.left, t.top, t.width, t.height = x, y, w, h
    tf = t.text_frame
    tf.clear()
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    p = tf.paragraphs[0]
    p.alignment = align
    run = p.add_run()
    run.text = str(text)
    _font(run, size, color, _L.title_bold, _L.title_font)
    # The placeholder exists from the moment the slide does, so everything drawn since
    # (a band behind the title, the page's decorations) lies OVER it: a title on a band
    # was hidden by its own band. Brought to the front.
    tree = t._element.getparent()
    tree.remove(t._element)
    tree.append(t._element)
    return t


def _see_through(shape, opacity: float) -> None:
    """The shape's fill at `opacity` percent."""
    if opacity >= 99.5:
        return
    try:
        solid = shape._element.spPr.find(qn("a:solidFill"))
        colour = solid[0] if solid is not None and len(solid) else None
        if colour is not None:
            etree.SubElement(colour, qn("a:alpha")).set("val", str(int(max(0.0, opacity) * 1000)))
    except Exception:  # noqa: BLE001 - an opaque shape is still the shape
        pass


def _rect(slide, x, y, w, h, fill, shape=MSO_SHAPE.RECTANGLE, line=None, opacity: float = 100.0):
    s = slide.shapes.add_shape(shape, int(x), int(y), max(1, int(w)), max(1, int(h)))
    if fill is None:
        s.fill.background()
    else:
        s.fill.solid()
        s.fill.fore_color.rgb = _c(fill)
        _see_through(s, opacity)
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = _c(line)
        s.line.width = Pt(1.5)
    s.shadow.inherit = False
    return s


def _box(slide, x, y, w, h, fill, line=None):
    """A card in the deck's own shape language (how round its corners are)."""
    if _L.corner > 0.01:
        s = _rect(slide, x, y, w, h, fill, MSO_SHAPE.ROUNDED_RECTANGLE, line)
        try:
            s.adjustments[0] = _L.corner
        except Exception:  # noqa: BLE001
            pass
        return s
    return _rect(slide, x, y, w, h, fill, MSO_SHAPE.RECTANGLE, line)


def _background(slide, color, to=None, angle: float = 90.0):
    fill = slide.background.fill
    if to is not None:
        try:
            fill.gradient()
            fill.gradient_angle = float(angle)
            stops = fill.gradient_stops
            stops[0].color.rgb = _c(color)
            stops[len(stops) - 1].color.rgb = _c(to)
            return
        except Exception:  # noqa: BLE001 - a plain colour instead
            pass
    fill.solid()
    fill.fore_color.rgb = _c(color)


def _decorate(slide, where: str) -> None:
    """The deck's decorations for this kind of slide (cover / content / section)."""
    for d in _L.decorations:
        if d["on"] not in ("all", where):
            continue
        y, opacity = d["y"], d["opacity"]
        if where == "content" and not d["rotate"]:
            if d["h"] < 2.5 and d["w"] > 25 and 5 < y < 18 and _L.page != "side":
                # A line drawn through the title's own height read as the title struck
                # out (the owner's third deck, 2026-11-15): it goes under the title.
                y = 19.5
            elif opacity > 30 and d["w"] * d["h"] > 400 and d["x"] < 80 and d["x"] + d["w"] > 20 \
                    and y < 80 and y + d["h"] > 25:
                opacity = 12              # a heavy shape under the words: made faint
        s = _rect(slide, W * d["x"] / 100, H * y / 100, W * d["w"] / 100, H * d["h"] / 100,
                  d["color"], _SHAPES[d["shape"]], opacity=opacity)
        if d["shape"] == "pill":
            try:
                s.adjustments[0] = 0.5
            except Exception:  # noqa: BLE001
                pass
        if d["rotate"]:
            s.rotation = d["rotate"]


def _picture_fill(slide, path: str, x, y, w, h):
    """A picture that FILLS the box: cropped at its edges, never stretched."""
    pic = slide.shapes.add_picture(str(path), int(x), int(y))
    iw, ih = pic.image.size
    box, img = w / h, iw / max(1, ih)
    if img > box:
        cut = (1 - box / img) / 2
        pic.crop_left = pic.crop_right = cut
    else:
        cut = (1 - img / box) / 2
        pic.crop_top = pic.crop_bottom = cut
    pic.left, pic.top, pic.width, pic.height = int(x), int(y), int(w), int(h)
    return pic


def _backdrop(slide, path: str, veil: float = 60.0, tint=(0, 0, 0)):
    """The picture over the whole slide with a veil over it, so words can be read on it."""
    pic = _picture_fill(slide, path, 0, 0, W, H)
    _rect(slide, 0, 0, W, H, tint, opacity=veil)
    return pic


def _picture(slide, path: str, x, y, w, h):
    """A picture fitted inside the box (never stretched)."""
    pic = slide.shapes.add_picture(str(path), int(x), int(y))
    ratio = min(w / pic.width, h / pic.height)
    pic.width, pic.height = int(pic.width * ratio), int(pic.height * ratio)
    pic.left, pic.top = int(x + (w - pic.width) / 2), int(y + (h - pic.height) / 2)
    return pic


# ── motion ───────────────────────────────────────────────────────────────────

_P = "http://schemas.openxmlformats.org/presentationml/2006/main"


def _fade_transition(slide):
    sld = slide._element
    trans = etree.SubElement(sld, f"{{{_P}}}transition", spd="med")
    etree.SubElement(trans, f"{{{_P}}}fade")
    # transition must come right after clrMapOvr, before timing
    clr = sld.find(f"{{{_P}}}clrMapOvr")
    if clr is not None:
        clr.addnext(trans)


def _appear_in_turn(slide, shapes, step_ms=350):
    """Content fades in one piece after another when the slide starts."""
    if not shapes:
        return
    ids = iter(range(1, 10_000))
    P = f"{{{_P}}}"

    def ctn(parent, **attrs):
        return etree.SubElement(parent, P + "cTn", id=str(next(ids)), **attrs)

    timing = etree.SubElement(slide._element, P + "timing")
    root = ctn(etree.SubElement(etree.SubElement(timing, P + "tnLst"), P + "par"),
               dur="indefinite", restart="never", nodeType="tmRoot")
    seq = etree.SubElement(etree.SubElement(root, P + "childTnLst"), P + "seq",
                           concurrent="1", nextAc="seek")
    main = ctn(seq, dur="indefinite", nodeType="mainSeq")
    outer = ctn(etree.SubElement(etree.SubElement(main, P + "childTnLst"), P + "par"), fill="hold")
    conds = etree.SubElement(outer, P + "stCondLst")
    etree.SubElement(conds, P + "cond", delay="indefinite")
    begin = etree.SubElement(conds, P + "cond", evt="onBegin", delay="0")
    etree.SubElement(begin, P + "tn", val="2")
    group = ctn(etree.SubElement(etree.SubElement(outer, P + "childTnLst"), P + "par"), fill="hold")
    etree.SubElement(etree.SubElement(group, P + "stCondLst"), P + "cond", delay="0")
    kids = etree.SubElement(group, P + "childTnLst")
    for i, shape in enumerate(shapes):
        effect = ctn(etree.SubElement(kids, P + "par"), presetID="10", presetClass="entr",
                     presetSubtype="0", fill="hold",
                     nodeType="afterEffect" if i == 0 else "withEffect")
        etree.SubElement(etree.SubElement(effect, P + "stCondLst"), P + "cond",
                         delay=str(i * step_ms))
        body = etree.SubElement(effect, P + "childTnLst")
        show = etree.SubElement(body, P + "set")
        bhvr = etree.SubElement(show, P + "cBhvr")
        inner = ctn(bhvr, dur="1", fill="hold")
        etree.SubElement(etree.SubElement(inner, P + "stCondLst"), P + "cond", delay="0")
        etree.SubElement(etree.SubElement(bhvr, P + "tgtEl"), P + "spTgt", spid=str(shape.shape_id))
        names = etree.SubElement(bhvr, P + "attrNameLst")
        etree.SubElement(names, P + "attrName").text = "style.visibility"
        etree.SubElement(etree.SubElement(show, P + "to"), P + "strVal", val="visible")
        fade = etree.SubElement(body, P + "animEffect", transition="in", filter="fade")
        fb = etree.SubElement(fade, P + "cBhvr")
        ctn(fb, dur="500")
        etree.SubElement(etree.SubElement(fb, P + "tgtEl"), P + "spTgt", spid=str(shape.shape_id))
    bld = etree.SubElement(timing, P + "bldLst")
    for shape in shapes:
        etree.SubElement(bld, P + "bldP", spid=str(shape.shape_id), grpId="0")


# ── slides ───────────────────────────────────────────────────────────────────

def _units(text: str) -> int:
    """Width of a line in half-characters (a Chinese character is two)."""
    return sum(2 if ord(ch) > 0x2E7F else 1 for ch in str(text))


class _Area:
    """Where this slide's content goes. The page's architecture (title along the top, in
    a side panel, on a sheet of paper…) decides it; every builder draws inside it."""
    x, y, w, h = Inches(0.75), Inches(1.75), Inches(11.8), Inches(5.0)

    @property
    def narrow(self) -> bool:
        return self.w < Inches(9.6)

    def plain(self) -> None:
        self.x, self.y, self.w, self.h = Inches(0.75), Inches(1.75), Inches(11.8), Inches(5.0)


_A = _Area()
_DECK = {"title": "", "total": 0}


def _logo(slide, x, y, w, h):
    """The brand's logo inside the box, when the deck has one."""
    if _L.logo and _readable_image(_L.logo):
        try:
            return _picture(slide, _L.logo, x, y, w, h)
        except Exception:  # noqa: BLE001 - a picture PowerPoint cannot take: no logo
            return None
    return None


def _light(color) -> bool:
    return slide_look.luminance(color) > 0.6


def _panel() -> tuple:
    """The colour of a cover's / chapter page's block, what is written on it, and its
    accent. On a dark deck the cover colour IS the page colour, so the block takes the
    deck's own colour instead - a block nobody can see is not a composition."""
    block = _L.cover_bg if slide_look.contrast(_L.cover_bg, _L.bg) >= 1.25 else _L.primary
    ink = slide_look.readable(_L.cover_text if block == _L.cover_bg else _L.on_primary, block)
    accent = _L.cover_accent if slide_look.contrast(_L.cover_accent, block) >= 1.6 else ink
    return block, ink, accent


def _cover_size(title, big: bool = False) -> int:
    u = _units(title)
    if big:
        return 60 if u <= 16 else 52 if u <= 24 else 44 if u <= 36 else 36
    return 46 if u <= 24 else 40 if u <= 40 else 32


def _on_picture() -> tuple:
    """Title and accent colours for words standing on a veiled picture."""
    accent = _L.cover_accent if slide_look.contrast(_L.cover_accent, (40, 40, 40)) >= 3.0 else _L.accent
    return (255, 255, 255), slide_look.readable(accent, (40, 40, 40), 3.0)


def _cover_full(s, title, subtitle):
    size = _cover_size(title)
    picture = _L.cover_image if _readable_image(_L.cover_image) else ""
    align = _L.cover_align
    left, width = Inches(1.0), Inches(11.3)
    top = Inches(2.35)
    parts = []
    if picture:
        # The picture IS the cover: over the whole page, the words on a veil over it.
        _background(s, (20, 20, 20))
        _backdrop(s, picture)
        ink, accent = _on_picture()
        t = _title(s, left, top, width, Inches(1.9), title, size, ink, MSO_ANCHOR.MIDDLE, _ALIGN[align])
        w = Inches(1.6)
        x = left if align == "left" else left + width - w if align == "right" else left + int((width - w) / 2)
        parts = [t, _rect(s, x, top + Inches(1.95), w, Inches(0.08), accent)]
        if subtitle:
            parts.append(_text(s, left, top + Inches(2.15), width, Inches(1.0), subtitle, 18, (235, 235, 235),
                               align=_ALIGN[align]))
        return parts
    _background(s, _L.cover_bg, _L.cover_to, _L.cover_angle)
    _decorate(s, "cover")
    if _L.logo and _light(_L.cover_bg):
        mark = _logo(s, left, Inches(0.8), Inches(5.0), Inches(1.0))
        if mark is not None and align == "left":
            mark.left = left
    t = _title(s, left, top, width, Inches(1.9), title, size, _L.cover_text, MSO_ANCHOR.MIDDLE, _ALIGN[align])
    parts.insert(0, t)
    if _L.title_mark == "bar" and align == "left":
        _rect(s, left - Inches(0.3), top + Inches(0.2), Inches(0.1), Inches(1.5), _L.cover_accent)
    elif _L.title_mark in ("underline", "band"):
        w = Inches(1.6)
        x = left if align == "left" else left + width - w if align == "right" else left + int((width - w) / 2)
        _rect(s, x, top + Inches(1.95), w, Inches(0.07), _L.cover_accent)
    elif _L.title_mark == "dot":
        x = left if align == "left" else left + width - Inches(0.22) if align == "right" else left + int(width / 2)
        _rect(s, x, top - Inches(0.25), Inches(0.22), Inches(0.22), _L.cover_accent, MSO_SHAPE.OVAL)
    if subtitle:
        parts.append(_text(s, left, top + Inches(2.15), width, Inches(1.0), subtitle, 18,
                           slide_look.readable(_L.cover_accent, _L.cover_bg, 3.0), align=_ALIGN[align]))
    return parts


def _cover_split(s, title, subtitle):
    """A block of the deck's colour beside the page that carries the words."""
    size = _cover_size(title)
    block, _ink, _accent = _panel()
    _background(s, _L.bg)
    pw = Inches(4.5)
    right = _L.cover_align == "right"
    px = W - pw if right else 0
    pictured = _readable_image(_L.cover_image)
    if pictured:
        pw = Inches(5.6)                    # a picture wants more of the page than a block of colour
        px = W - pw if right else 0
        _picture_fill(s, _L.cover_image, px, 0, pw, H)
    else:
        _rect(s, px, 0, pw, H, block)
    _rect(s, px - Inches(0.12) if right else pw, 0, Inches(0.12), H,
          _L.primary if pictured else slide_look.mix(block, (0, 0, 0), 0.25))
    if not pictured:
        _decorate(s, "cover")
    left, width = (Inches(0.9) if right else pw + Inches(0.8)), W - pw - Inches(1.7)
    if _light(_L.bg):
        mark = _logo(s, left, Inches(0.75), Inches(5.6), Inches(1.15))
        if mark is not None:
            mark.left = left                       # flush with the title, not centred in its box
    t = _title(s, left, Inches(2.45), width, Inches(2.1), title, size, _L.on(_L.bg, _L.text, 3.0),
               MSO_ANCHOR.MIDDLE, PP_ALIGN.LEFT)
    parts = [t, _rect(s, left + Inches(0.05), Inches(4.7), Inches(1.5), Inches(0.09),
                      _L.primary if slide_look.contrast(_L.primary, _L.bg) >= 1.5 else _L.accent)]
    if subtitle:
        parts.append(_text(s, left, Inches(4.95), width, Inches(1.2), subtitle, 18,
                           slide_look.readable(_L.muted, _L.bg, 4.5)))
    return parts


def _cover_poster(s, title, subtitle):
    """Type as the picture: the title very large at the foot of the page, a small line
    above it, a bar along the bottom edge."""
    pictured = _readable_image(_L.cover_image)
    ink, accent, soft = _L.cover_text, _L.cover_accent, slide_look.readable(_L.cover_accent, _L.cover_bg, 3.0)
    if pictured:
        _background(s, (20, 20, 20))
        _backdrop(s, _L.cover_image, 52.0)
        ink, accent = _on_picture()
        soft = (235, 235, 235)
    else:
        _background(s, _L.cover_bg, _L.cover_to, _L.cover_angle)
        _decorate(s, "cover")
    parts = []
    _rect(s, Inches(0.95), Inches(0.9), Inches(1.1), Inches(0.14), accent)
    if _L.logo and _light(_L.cover_bg) and not pictured:
        mark = _logo(s, Inches(8.3), Inches(0.7), Inches(4.2), Inches(0.9))
        if mark is not None:
            mark.left = int(W - Inches(0.9) - mark.width)
    if subtitle:
        parts.append(_text(s, Inches(0.9), Inches(1.2), Inches(9.0), Inches(1.0), subtitle, 20, soft))
    t = _title(s, Inches(0.9), Inches(2.5), Inches(11.5), Inches(3.9), title, _cover_size(title, big=True), ink,
               MSO_ANCHOR.BOTTOM, PP_ALIGN.LEFT)
    _rect(s, 0, H - Inches(0.38), W, Inches(0.38), accent)
    return [t] + parts


def _cover_frame(s, title, subtitle):
    """A thin frame and everything on its centre line: quiet, formal."""
    pictured = _readable_image(_L.cover_image)
    ink, accent = _L.cover_text, _L.cover_accent
    soft = slide_look.readable(slide_look.mix(_L.cover_text, _L.cover_bg, 0.25), _L.cover_bg, 3.0)
    if pictured:
        _background(s, (20, 20, 20))
        _backdrop(s, _L.cover_image, 55.0)
        ink, accent = _on_picture()
        soft = (235, 235, 235)
    else:
        _background(s, _L.cover_bg, _L.cover_to, _L.cover_angle)
        _decorate(s, "cover")
    edge = _rect(s, Inches(0.45), Inches(0.45), W - Inches(0.9), H - Inches(0.9), None, line=accent)
    edge.line.width = Pt(1.25)
    if _L.logo and _light(_L.cover_bg) and not pictured:
        _logo(s, int(W / 2 - Inches(2.2)), Inches(1.0), Inches(4.4), Inches(0.95))
    t = _title(s, Inches(1.6), Inches(2.35), W - Inches(3.2), Inches(1.9), title, _cover_size(title), ink,
               MSO_ANCHOR.MIDDLE, PP_ALIGN.CENTER)
    parts = [t, _rect(s, int(W / 2 - Inches(0.6)), Inches(4.4), Inches(1.2), Inches(0.05), accent)]
    if subtitle:
        parts.append(_text(s, Inches(1.6), Inches(4.65), W - Inches(3.2), Inches(1.0), subtitle, 18, soft,
                           align=PP_ALIGN.CENTER))
    return parts


def _cover_band(s, title, subtitle):
    """The page's own colour, and one band of the deck's colour across it for the title."""
    block, ink, accent = _panel()
    by, bh = Inches(2.3), Inches(2.6)
    if _readable_image(_L.cover_image):
        # The picture over the page, the band of the deck's colour across it.
        _background(s, _L.bg)
        _picture_fill(s, _L.cover_image, 0, 0, W, H)
        by, bh = Inches(4.2), Inches(2.3)
        _rect(s, 0, by, W, H - by, block, opacity=92)
        _rect(s, 0, by, Inches(0.35), H - by, accent)
        t = _title(s, Inches(1.0), by + Inches(0.2), Inches(11.3), Inches(1.4), title, _cover_size(title), ink,
                   MSO_ANCHOR.MIDDLE, _ALIGN[_L.cover_align])
        parts = [t]
        if subtitle:
            parts.append(_text(s, Inches(1.0), by + Inches(1.6), Inches(11.3), Inches(0.9), subtitle, 18,
                               slide_look.readable(slide_look.mix(ink, block, 0.2), block, 3.0),
                               align=_ALIGN[_L.cover_align]))
        return parts
    _background(s, _L.bg, _L.bg_to, _L.bg_angle)
    _decorate(s, "cover")
    _rect(s, 0, by, W, bh, block)
    _rect(s, 0, by, Inches(0.35), bh, accent)
    if _light(_L.bg):
        mark = _logo(s, Inches(1.0), Inches(0.75), Inches(5.0), Inches(1.05))
        if mark is not None:
            mark.left = Inches(1.0)
    t = _title(s, Inches(1.0), by + Inches(0.3), Inches(11.3), bh - Inches(0.6), title, _cover_size(title), ink,
               MSO_ANCHOR.MIDDLE, _ALIGN[_L.cover_align])
    parts = [t]
    if subtitle:
        parts.append(_text(s, Inches(1.0), by + bh + Inches(0.3), Inches(11.3), Inches(1.0), subtitle, 18,
                           slide_look.readable(_L.muted, _L.bg, 4.5), align=_ALIGN[_L.cover_align]))
    return parts


_COVERS = {"full": _cover_full, "split": _cover_split, "poster": _cover_poster, "frame": _cover_frame,
           "band": _cover_band}


def _title_slide(prs, title, subtitle):
    s = _new_slide(prs)
    parts = _COVERS.get(_L.cover_layout, _cover_full)(s, title, subtitle)
    if _L.motion:
        _fade_transition(s)
        _appear_in_turn(s, parts)


def _page_number(s, number, x, y, w, color, align=PP_ALIGN.RIGHT):
    kind = _L.page_number
    if kind == "none":
        return
    label = f"{number:02d} / {_DECK['total']:02d}" if kind == "fraction" and _DECK["total"] else str(number)
    if kind == "pill":
        pw = Inches(0.56)
        px = x + w - pw if align == PP_ALIGN.RIGHT else x
        pill = _rect(s, px, y + Inches(0.03), pw, Inches(0.32), _L.accent, MSO_SHAPE.ROUNDED_RECTANGLE)
        try:
            pill.adjustments[0] = 0.5
        except Exception:  # noqa: BLE001
            pass
        _text(s, px, y, pw, Inches(0.38), label, 11, slide_look.readable((255, 255, 255), _L.accent, 3.0), True,
              PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE)
        return
    _text(s, x, y, w, Inches(0.4), label, 11, color, align=align)


def _frame_side(s, title, number):
    """The title in a panel down one side; the content has the rest of the page."""
    a = _A
    pw = int(W * _L.panel_width / 100.0)
    right = _L.panel_side == "right"
    px = W - pw if right else 0
    _background(s, _L.bg, _L.bg_to, _L.bg_angle)
    panel = _L.primary
    ink = slide_look.readable(_L.on_primary, panel)
    _rect(s, px, 0, pw, H, panel)
    _decorate(s, "content")
    _rect(s, px + Inches(0.55), Inches(0.95), Inches(0.7), Inches(0.09),
          _L.accent if slide_look.contrast(_L.accent, panel) >= 1.6 else ink)
    u = _units(title)
    size = 20
    for size in (32, 28, 26, 24, 22, 20):
        per = max(4, int((pw - Inches(1.1)) / Inches(1) * 72 / size * 2))
        rows = math.ceil(u / per)
        if rows == 1 or (rows <= 4 and u - (rows - 1) * per >= max(4, per // 3)):
            break
    _title(s, px + Inches(0.5), Inches(1.25), pw - Inches(0.9), Inches(4.4), title, size, ink, MSO_ANCHOR.TOP,
           PP_ALIGN.LEFT)
    _page_number(s, number, px + Inches(0.5), H - Inches(0.85), pw - Inches(1.0), slide_look.mix(ink, panel, 0.3),
                 PP_ALIGN.LEFT)
    top = Inches(0.8)
    free_x = Inches(0.6) if right else pw + Inches(0.6)
    free_w = W - pw - Inches(1.2)
    if _L.logo and _light(_L.bg):
        mark = _logo(s, free_x + free_w - Inches(2.1), Inches(0.35), Inches(2.1), Inches(0.46))
        if mark is not None:
            mark.left = int(free_x + free_w - mark.width)
            top = Inches(1.1)
    a.x, a.y, a.w, a.h = free_x, top, free_w, H - top - Inches(0.75)
    return s


def _frame(prs, title, number):
    """A content slide's own furniture, in the deck's architecture; sets the content area."""
    s = _new_slide(prs)
    a = _A
    page = _L.page
    if page == "side":
        return _frame_side(s, title, number)
    align = _ALIGN[_L.title_align]
    color = _L.title_color
    left = right = Inches(0.75)
    top, bottom = Inches(0.45), Inches(0.75)
    mark = _L.title_mark
    band_from = band_to = 0
    if page == "paper":
        # A sheet of paper lying on an outer colour: the words are on the sheet.
        _background(s, _L.outer)
        sheet = _rect(s, Inches(0.35), Inches(0.3), W - Inches(0.7), H - Inches(0.6), _L.bg,
                      MSO_SHAPE.ROUNDED_RECTANGLE if _L.corner > 0.01 else MSO_SHAPE.RECTANGLE)
        if _L.corner > 0.01:
            try:
                sheet.adjustments[0] = min(0.09, _L.corner * 0.3)
            except Exception:  # noqa: BLE001
                pass
        left = right = Inches(1.0)
        top, bottom = Inches(0.62), Inches(0.95)
        mark = "underline" if mark == "band" else mark
    elif page == "rail":
        # A rail of the deck's colour down the left edge, carrying the deck's name.
        _background(s, _L.bg, _L.bg_to, _L.bg_angle)
        rw = Inches(0.62)
        dark = slide_look.is_dark(_L.bg)
        strip = slide_look.mix(_L.bg, _L.primary, 0.2) if dark else _L.primary
        on_strip = slide_look.readable(_L.primary if dark else _L.on_primary, strip)
        at_right = _L.panel_side == "right"
        rx = W - rw if at_right else 0
        _rect(s, rx, 0, rw, H, strip)
        _rect(s, rx - Inches(0.03) if at_right else rw, 0, Inches(0.03), H,
              _L.primary if dark else slide_look.mix(strip, (0, 0, 0), 0.2))
        name = _text(s, int(rx + rw / 2 - Inches(2.6)), int(H / 2 - Inches(0.2)), Inches(5.2), Inches(0.4),
                     str(_DECK["title"])[:36], 10.5, on_strip, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
        name.rotation = 90 if at_right else 270
        if _L.page_number != "none":
            _text(s, rx, H - Inches(0.75), rw, Inches(0.4), str(number), 12, on_strip, True, PP_ALIGN.CENTER)
        if at_right:
            right, band_to = Inches(1.2), rw
        else:
            left, band_from = Inches(1.2), rw
    elif page == "frame":
        _background(s, _L.bg, _L.bg_to, _L.bg_angle)
        edge = _rect(s, Inches(0.28), Inches(0.28), W - Inches(0.56), H - Inches(0.56), None,
                     line=slide_look.readable(_L.accent, _L.bg, 1.6))
        edge.line.width = Pt(1)
        left = right = Inches(1.0)
        top, bottom = Inches(0.62), Inches(0.95)
        mark = "underline" if mark == "band" else mark
    else:
        _background(s, _L.bg, _L.bg_to, _L.bg_angle)
    _decorate(s, "content")
    x, w = left - Inches(0.05), W - left - right + Inches(0.1)
    if mark == "band":
        _rect(s, band_from, 0, W - band_from - band_to, top + Inches(0.97), _L.primary)
        color = _L.on_primary
    elif mark == "bar" and _L.title_align == "left":
        _rect(s, x, top + Inches(0.07), Inches(0.09), Inches(0.72), _L.accent)
        x, w = x + Inches(0.25), w - Inches(0.25)
    elif mark == "dot" and _L.title_align == "left":
        _rect(s, x + Inches(0.02), top + Inches(0.33), Inches(0.2), Inches(0.2), _L.accent, MSO_SHAPE.OVAL)
        x, w = x + Inches(0.35), w - Inches(0.35)
    if _L.logo and mark != "band" and _light(_L.bg):
        corner = _logo(s, W - right - Inches(2.3), top + Inches(0.05), Inches(2.3), Inches(0.5))   # the brand
        if corner is not None:
            corner.left = int(W - right - corner.width)
            w = min(w, W - right - Inches(2.6) - x)
    _title(s, x, top, w, Inches(0.9), title, _L.title_size, color, MSO_ANCHOR.MIDDLE, align)
    if mark == "underline":
        line_w = Inches(1.5)
        _rect(s, left - Inches(0.03) if _L.title_align == "left" else int((W - line_w) / 2), top + Inches(0.91),
              line_w, Inches(0.06), _L.accent)
    a.x, a.y = left, top + Inches(1.3)
    a.w, a.h = W - left - right, H - a.y - bottom
    foot = H - bottom + Inches(0.2)
    if _L.footer == "line":
        a.h -= Inches(0.12)
        foot = H - bottom + Inches(0.12)
        _rect(s, left, foot, a.w, Inches(0.015), slide_look.mix(_L.bg, _L.text, 0.22))
        _text(s, left - Inches(0.05), foot + Inches(0.04), Inches(7.0), Inches(0.36), str(_DECK["title"])[:40], 10,
              _L.muted)
        foot += Inches(0.04)
    if page != "rail":
        _page_number(s, number, W - right - Inches(1.5), foot, Inches(1.5), _L.muted)
    return s


_LABEL_RE = re.compile(r"^\s*([^:：]{1,14})[:：]\s*(\S.*)$")


def _labelled(slide, x, y, w, h, point, size, anchor=MSO_ANCHOR.MIDDLE):
    """A point as text; 「label：rest」 gets its label in bold so the eye finds it."""
    m = _LABEL_RE.match(str(point))
    box = _text(slide, x, y, w, h, "" if m else point, size, _L.text, anchor=anchor)
    if m:
        p = box.text_frame.paragraphs[0]
        p.runs[0].text = m.group(1) + "　"
        _font(p.runs[0], size, _L.title_color, True)
        rest = p.add_run()
        rest.text = m.group(2)
        _font(rest, size, _L.text)
    return box


def _marker(slide, i: int, x, y, step, size):
    """The mark in front of a point, in the deck's own way."""
    kind = _L.bullet
    mid = y + int(step / 2)
    if kind == "dot":
        d = Inches(0.16)
        _rect(slide, x, mid - int(d / 2), d, d, _L.accent, MSO_SHAPE.OVAL)
    elif kind == "square":
        d = Inches(0.15)
        _rect(slide, x, mid - int(d / 2), d, d, _L.accent)
    elif kind == "dash":
        _rect(slide, x, mid - Inches(0.02), Inches(0.24), Inches(0.05), _L.accent)
    elif kind in ("number", "check"):
        _text(slide, x - Inches(0.12), y, Inches(0.55), step, f"{i + 1:02d}" if kind == "number" else "✓",
              max(12, size - 6), slide_look.readable(_L.accent, _L.bg, 3.0), True, PP_ALIGN.LEFT, MSO_ANCHOR.MIDDLE)


def _bullets(prs, spec, number):
    s = _frame(prs, spec.get("title", ""), number)
    a = _A
    image = spec.get("image") if _readable_image(str(spec.get("image") or "")) else None
    width = int(a.w * 0.58) if image else a.w - Inches(0.2)
    parts = []
    # build() already split a longer list across continuation slides.
    points = [str(p) for p in (spec.get("bullets") or []) if str(p).strip()][:PER_SLIDE["bullets"]]
    n = max(1, len(points))
    pairs = [_LABEL_RE.match(p) for p in points]
    # 「label：text」 on most points: the labels stand in a column of their own and the
    # texts line up beside it. Run together on one line, every wrapped text came back
    # under its label and the page read as a ragged block (owner's deck, 2026-11-15).
    column = sum(1 for m in pairs if m) * 2 >= n and n >= 2
    # The text is sized to what there is to say: three points at 18 pt left two thirds
    # of the slide empty and could not be read from the back of a room (owner,
    # 2026-11-10: 「做的ppt是否專業美觀?」). Fewer points are larger and spread out;
    # a point too long for one line at that size goes down a size.
    size = 28 if n <= 3 else 24 if n <= 5 else 20 if n <= 6 else 18
    if a.narrow:
        size = min(size, 24)
    indent = a.x + (Inches(0.4) if _L.bullet != "none" else 0)
    text_w = a.x + width - indent

    def label_width(sz):
        longest = max((_units(m.group(1)) for m in pairs if m), default=0)
        return int(min(Inches(min(3.6, longest * sz / 144.0 + 0.45)), text_w * 0.42))

    def room_for(sz):
        w = text_w - (label_width(sz) if column else 0)
        return max(6, int(w / Inches(1) * 72 / sz * 2) - 4)

    texts = [(m.group(2) if (m and column) else p) for m, p in zip(pairs, points)]
    step = min(Inches(1.25), int(a.h / n))
    while size > 16 and any(_units(x) > room_for(size) * (2 if step >= Inches(0.9) else 1) for x in texts):
        size -= 2
    y = a.y + max(0, int((a.h - step * n) * 0.35))
    lab_w = label_width(size) if column else 0
    for i, (m, point) in enumerate(zip(pairs, points)):
        _marker(s, i, a.x + Inches(0.03), y, step, size)
        if column and m:
            parts.append(_text(s, indent, y, lab_w, step, m.group(1), size, _L.title_color, True,
                               anchor=MSO_ANCHOR.MIDDLE))
            parts.append(_text(s, indent + lab_w, y, text_w - lab_w, step, m.group(2), size,
                               _L.text, anchor=MSO_ANCHOR.MIDDLE))
        else:
            parts.append(_labelled(s, indent + lab_w, y, text_w - lab_w, step, point, size))
        y += step
    if image:
        parts.append(_picture_fill(s, str(image), a.x + int(a.w * 0.61), a.y, int(a.w * 0.39), a.h))
    return s, parts


def _readable_image(path: str) -> bool:
    """Only a real picture the file tools may read (never a protected path)."""
    try:
        from app.agent import safety

        p = Path(path)
        return (bool(str(path).strip()) and p.is_file()
                and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".bmp"}
                and not safety.is_read_blocked(str(p)))
    except Exception:  # noqa: BLE001
        return False


def _card(slide, x, y, w, h):
    """A card and the colour text on it takes."""
    if _L.card_style == "outline":
        return _box(slide, x, y, w, h, None, line=_L.primary), _L.bg
    fill = _L.surface if _L.card_style == "fill" else slide_look.mix(_L.bg, _L.accent, 0.10)
    return _box(slide, x, y, w, h, fill), fill


def _highlight(spec, n: int) -> int:
    """Which card is the one to remember (spec `highlight`, counted from 1); -1 for none."""
    try:
        k = int(spec.get("highlight")) - 1
    except (TypeError, ValueError):
        return -1
    return k if 0 <= k < n else -1


def _one_card(s, x, y, w, h, i, m, point, wordy, body_size, lit):
    """One card in the deck's own way: filled, outlined, soft, or open (no box at all -
    a hairline, a large numeral, the words). The one to remember is filled with the
    deck's colour whatever the others are."""
    parts = []
    pad = Inches(0.32)
    open_ = _L.card_style == "open" and not lit
    if lit:
        under = _L.primary
        parts.append(_box(s, x, y, w, h, under))
    elif open_:
        under = _L.bg
        pad = Inches(0.04)
        parts.append(_rect(s, x, y, w, Inches(0.03), slide_look.mix(_L.bg, _L.text, 0.35)))
    else:
        card, under = _card(s, x, y, w, h)
        parts.append(card)
    ink = slide_look.readable(_L.on_primary, under) if lit else _L.on(under)
    soft = slide_look.readable(slide_look.mix(ink, under, 0.35), under, 3.0)
    strong = ink if lit else slide_look.readable(_L.title_color, under, 3.0)
    numeral = ink if lit else slide_look.readable(_L.accent, under, 3.0)
    rule = _L.accent if slide_look.contrast(_L.accent, under) >= 1.6 else ink
    tw = w - pad * 2
    if open_:
        yy = y + Inches(0.15)
        parts.append(_text(s, x + pad, yy, tw, Inches(0.7), f"{i + 1:02d}", 30, numeral, True,
                           anchor=MSO_ANCHOR.MIDDLE, face=_L.title_font))
        yy += Inches(0.78)
        if wordy:
            if m:
                parts.append(_text(s, x + pad, yy, tw, Inches(0.7), m.group(1), 20, strong, True,
                                   anchor=MSO_ANCHOR.MIDDLE, face=_L.title_font))
                yy += Inches(0.75)
            parts.append(_text(s, x + pad, yy, tw, max(Inches(0.5), y + h - yy), m.group(2) if m else point,
                               body_size, ink))
        elif m:
            parts.append(_text(s, x + pad, yy, tw, Inches(0.5), m.group(1), 16, soft, anchor=MSO_ANCHOR.MIDDLE))
            parts.append(_text(s, x + pad, yy + Inches(0.55), tw, max(Inches(0.6), y + h - yy - Inches(0.55)),
                               m.group(2), 26, strong, True))
        else:
            parts.append(_text(s, x + pad, yy, tw, max(Inches(0.6), y + h - yy), point, 22, ink))
        return parts
    if wordy:
        parts.append(_rect(s, x + pad, y + Inches(0.32), Inches(0.5), Inches(0.07), rule))
        parts.append(_text(s, x + pad, y + Inches(0.45), tw, Inches(0.75), m.group(1) if m else f"{i + 1:02d}", 20,
                           strong, True, anchor=MSO_ANCHOR.MIDDLE, face=_L.title_font))
        parts.append(_text(s, x + pad, y + Inches(1.25), tw, h - Inches(1.45), m.group(2) if m else point,
                           body_size, ink))
        return parts
    if _L.card_style != "soft" and _L.corner < 0.15 and not lit:
        # (On a very round card the straight bar sticks out past the corner.)
        parts.append(_rect(s, x, y + Inches(0.35), Inches(0.09), Inches(0.5), _L.accent))
    if m:
        parts.append(_text(s, x + pad, y + Inches(0.3), tw, Inches(0.6), m.group(1), 16, soft,
                           anchor=MSO_ANCHOR.MIDDLE))
        parts.append(_text(s, x + pad, y + Inches(0.95), tw, h - Inches(1.2), m.group(2), 26, strong, True))
    else:
        parts.append(_text(s, x + pad, y + Inches(0.3), tw, Inches(0.6), f"{i + 1:02d}", 16, numeral, True,
                           anchor=MSO_ANCHOR.MIDDLE))
        parts.append(_text(s, x + pad, y + Inches(0.95), tw, h - Inches(1.2), point, 22, ink))
    return parts


def _card_rows(s, pairs, points, hi):
    """Cards as rows across the page: a numeral, the heading, then what there is to say
    beside it. Where the page is narrow, or the deck runs its cards this way."""
    a = _A
    n = len(points)
    gap = Inches(0.2)
    size = 20 if n <= 3 else 18
    if a.narrow and n >= 4:
        size = 16
    labelled = any(pairs)
    head_w = int(min(Inches(3.0), a.w * 0.26)) if labelled else 0
    bx = a.x + Inches(1.15) + head_w + (Inches(0.15) if head_w else 0)
    bw = a.x + a.w - bx - Inches(0.3)
    per_line = max(8, int(bw / Inches(1) * 72 / size * 2) - 2)
    lines = max((math.ceil(_units(m.group(2) if m else p) / per_line) for m, p in zip(pairs, points)), default=1)
    rh = min(int((a.h - gap * (n - 1)) / n), max(Inches(1.0), Inches(0.55) + Inches(0.34) * lines))
    top = a.y + int((a.h - (rh * n + gap * (n - 1))) * 0.4)
    parts = []
    for i, (m, point) in enumerate(zip(pairs, points)):
        y = top + i * (rh + gap)
        lit = i == hi
        if lit:
            under = _L.primary
            parts.append(_box(s, a.x, y, a.w, rh, under))
        elif _L.card_style == "open":
            under = _L.bg
            parts.append(_rect(s, a.x, y, a.w, Inches(0.03), slide_look.mix(_L.bg, _L.text, 0.35)))
        else:
            card, under = _card(s, a.x, y, a.w, rh)
            parts.append(card)
        ink = slide_look.readable(_L.on_primary, under) if lit else _L.on(under)
        strong = ink if lit else slide_look.readable(_L.title_color, under, 3.0)
        parts.append(_text(s, a.x + Inches(0.25), y, Inches(0.85), rh, f"{i + 1:02d}", 26,
                           ink if lit else slide_look.readable(_L.accent, under, 3.0), True,
                           anchor=MSO_ANCHOR.MIDDLE, face=_L.title_font))
        if m and head_w:
            parts.append(_text(s, a.x + Inches(1.15), y, head_w, rh, m.group(1), 20, strong, True,
                               anchor=MSO_ANCHOR.MIDDLE, face=_L.title_font))
        parts.append(_text(s, bx, y, bw, rh, m.group(2) if m else point, size, ink, anchor=MSO_ANCHOR.MIDDLE))
    return parts


def _cards(prs, spec, number):
    s = _frame(prs, spec.get("title", ""), number)
    a = _A
    points = [str(p) for p in (spec.get("bullets") or []) if str(p).strip()][:PER_SLIDE["cards"]]
    if not points:
        return s, []                    # nothing to put on cards: the title alone, never an empty card
    n = len(points)
    pairs = [_LABEL_RE.match(p) for p in points]
    hi = _highlight(spec, n)
    # 「label：value」 with a SHORT value (a figure, a few words) shows the value large under
    # a small label. With a sentence after the label it is the other way round - the label
    # is the card's heading and the sentence is read under it at reading size: a card of
    # 26 pt bold sentences under a 16 pt grey heading had its emphasis upside down
    # (owner's deck, 2026-11-15: 「太醜了也不專業」).
    wordy = any(m and _units(m.group(2)) > 16 for m in pairs) or any(not m and _units(p) > 16 for m, p in zip(pairs, points))
    if wordy and (_L.card_flow == "rows" or (a.narrow and n >= 3)):
        return s, _card_rows(s, pairs, points, hi)
    cols = 2 if (n == 4 and (a.narrow or _L.card_flow == "grid")) else n
    tiers = math.ceil(n / cols)
    gap = Inches(0.3)
    cw = int((a.w - gap * (cols - 1)) / cols)
    longest = max((_units(m.group(2) if m else p) for m, p in zip(pairs, points)), default=0)
    extra = Inches(0.25) if _L.card_style == "open" else 0
    room = int((a.h - gap * (tiers - 1)) / tiers)
    # The largest type the card has room for: four cards of 16 pt sentences filled a
    # third of the page and left the rest empty (live deck, 2026-11-15).
    body_size, lines = 16, 1
    for body_size in ((24, 22, 20, 18, 16) if wordy else (16,)):
        per_line = max(8, int((cw - Inches(0.64)) / Inches(1) * 72 / (body_size if wordy else 26) * 2) - 2)
        lines = max(1, math.ceil(longest / per_line))
        if not wordy or Inches(1.55) + int(Inches(1) * lines * body_size * 1.3 / 72) + extra <= room * 0.92:
            break
    want = ((Inches(1.55) + int(Inches(1) * lines * body_size * 1.3 / 72) if wordy
             else Inches(2.2) + Inches(0.5) * lines) + extra)
    # A card has most of the room it was given: three cards in the top third of a page
    # with the rest left white read as a page nobody finished (live deck, 2026-11-15).
    ch = min(room, max(want, int(room * (0.7 if tiers == 1 else 0.9)) if wordy else int(room * 0.5)))
    top = a.y + int((a.h - (ch * tiers + gap * (tiers - 1))) * 0.4)
    parts = []
    for i, (m, point) in enumerate(zip(pairs, points)):
        parts += _one_card(s, a.x + (i % cols) * (cw + gap), top + (i // cols) * (ch + gap), cw, ch, i, m, point,
                           wordy, body_size, i == hi)
    return s, parts


# Rows of the same kind of thing (deals, a comparison, a timetable) are a table.
MAX_TABLE_ROWS = 8
MAX_TABLE_COLUMNS = 7
_CELL_SPLIT_RE = re.compile(r"\s*[｜|]\s*")


def _table_of(spec: dict) -> dict:
    """{columns, rows} from the spec's own table, or from points that are all rows of
    the same shape (「8月 9樓：總價 899 萬｜單價 39.7 萬/坪」 x 4); {} when it is neither."""
    table = spec.get("table")
    if isinstance(table, dict) and table.get("rows"):
        rows = [[str(c) for c in row] for row in table.get("rows") if isinstance(row, (list, tuple)) and row]
        columns = [str(c) for c in (table.get("columns") or [])]
        if rows:
            width = min(MAX_TABLE_COLUMNS, max(len(columns), max(len(r) for r in rows)))
            return {"columns": (columns + [""] * width)[:width] if columns else [],
                    "rows": [(r + [""] * width)[:width] for r in rows]}
    points = [str(p) for p in (spec.get("bullets") or []) if str(p).strip()]
    if len(points) < 3:
        return {}
    rows = []
    for p in points:
        m = _LABEL_RE.match(p)
        cells = ([m.group(1)] + _CELL_SPLIT_RE.split(m.group(2))) if m else _CELL_SPLIT_RE.split(p)
        rows.append([c.strip() for c in cells])
    width = len(rows[0])
    if 3 <= width <= MAX_TABLE_COLUMNS and all(len(r) == width and all(r) for r in rows):
        return {"columns": [], "rows": rows}
    return {}


def _table(prs, spec, number):
    s = _frame(prs, spec.get("title", ""), number)
    a = _A
    data = _table_of(spec)
    rows = data.get("rows") or []
    if not rows:
        return s, []
    columns = data.get("columns") or []
    lines = ([columns] if columns else []) + rows
    ncols = len(rows[0])
    size = 20 if len(lines) <= 6 and ncols <= 5 else 18 if len(lines) <= 7 else 15
    if a.narrow:
        size = max(13, size - 3)
    row_h = min(Inches(0.85), int(a.h / len(lines)))
    total_w = a.w
    frame = s.shapes.add_table(len(lines), ncols, a.x, a.y, total_w, row_h * len(lines))
    table = frame.table
    table.first_row = bool(columns)
    table.horz_banding = False
    weights = [max(6, min(40, max(_units(line[c]) for line in lines))) for c in range(ncols)]
    for c in range(ncols):
        table.columns[c].width = int(total_w * weights[c] / sum(weights))
    for r, line in enumerate(lines):
        table.rows[r].height = row_h
        head = bool(columns) and r == 0
        under = _L.primary if head else (_L.surface if (r - bool(columns)) % 2 == 0 else _L.bg)
        for c, value in enumerate(line):
            cell = table.cell(r, c)
            cell.fill.solid()
            cell.fill.fore_color.rgb = _c(under)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = cell.margin_right = Inches(0.14)
            p = cell.text_frame.paragraphs[0]
            run = p.add_run()
            run.text = value
            ink = _L.on_primary if head else (slide_look.readable(_L.title_color, under, 3.0) if c == 0
                                              else _L.on(under))
            _font(run, size, ink, head or c == 0)
    return s, [frame]


_STAT_RE = re.compile(r"^\s*(.+?)\s*[:：]\s*(.+)$")


# A figure and what is said about it: 「-25%（多數都會區成交量明顯下滑）」 is 「-25%」, large,
# and a line of explanation - not thirteen characters squeezed into the big type.
_FIGURE_RE = re.compile(
    r"^\s*(?:約|近|超過|逾|達|僅)?\s*([+\-−＋]?\d[\d,\.]*\s*(?:%|％|萬|億|兆|天|筆|倍|元|坪|人|戶|年|個月|成|件|間|家|名|分鐘|公里)?"
    r"(?:\s*[~～\-–至到]\s*[+\-−]?\d[\d,\.]*\s*(?:%|％|萬|億|兆|天|筆|倍|元|坪|人|戶|年|個月|成|件|間|家|名)?)?)"
    r"\s*[（(，,：:、 ]*(.*?)[）)]?\s*$")
_PERCENT_RE = re.compile(r"^[+＋]?(\d{1,3}(?:\.\d+)?)\s*[%％]$")


def _stats(prs, spec, number):
    s = _frame(prs, spec.get("title", ""), number)
    a = _A
    pairs = []
    for p in [x for x in (spec.get("bullets") or []) if str(x).strip()][:PER_SLIDE["stats"]]:
        m = _STAT_RE.match(str(p))
        pairs.append((m.group(1), m.group(2)) if m else (str(p), ""))
    if not pairs:
        return s, []
    n = len(pairs)
    hi = _highlight(spec, n)
    cols = 2 if (n == 4 and a.narrow) else n
    tiers = math.ceil(n / cols)
    gap = Inches(0.35)
    cw = int((a.w - gap * (cols - 1)) / cols)
    ch = min(Inches(4.0), int((a.h - gap * (tiers - 1)) / tiers))
    k = ch / Inches(4.0)
    top = a.y + int((a.h - (ch * tiers + gap * (tiers - 1))) * 0.4)
    style = _L.card_style
    parts = []
    for i, (label, value) in enumerate(pairs):
        x, y = a.x + (i % cols) * (cw + gap), top + (i // cols) * (ch + gap)
        lit = i == hi
        boxed = True
        if style == "open" and not lit:
            # No boxes at all: the figures stand on the page, a hairline between them.
            under, boxed = _L.bg, False
            if i % cols:
                parts.append(_rect(s, x - int(gap / 2), y + int(ch * 0.12), Inches(0.02), int(ch * 0.7),
                                   slide_look.mix(_L.bg, _L.text, 0.3)))
        elif style in ("outline", "open") and not lit:
            under = _L.bg
            parts.append(_box(s, x, y, cw, ch, None, line=_L.primary))
        else:
            # Filled; the one to remember takes the accent, or the deck's colour where
            # the others are not filled.
            under = _L.primary
            if lit and style not in ("outline", "open") and slide_look.contrast(_L.accent, _L.primary) >= 1.5:
                under = _L.accent
            parts.append(_box(s, x, y, cw, ch, under))
        figure, note = value or label, ""
        found = _FIGURE_RE.match(figure)
        if found and found.group(2).strip() and _units(figure) > 10:
            figure, note = found.group(1).strip(), found.group(2).strip()
        figure = re.sub(r"^[-－﹣]\s*(?=\d)", "\u2212", figure)     # 「-25%」 broke after its hyphen
        u = _units(figure)
        size = 48 if u <= 8 else 40 if u <= 12 else 32 if u <= 18 else 24
        if not boxed and u <= 8:
            size = 60
        size = max(22, int(size * min(1.0, max(0.72, k), cw / Inches(2.6))))
        # Never wider than its column: 「−25%」 at 57 pt broke before its percent sign.
        size = max(20, min(size, int((cw - Inches(0.5)) / Inches(1) * 72 / (max(1, u) * 0.7))))
        on_card = slide_look.readable(_L.on_primary if under != _L.bg else _L.text, under)
        if under == _L.bg:
            big_ink = slide_look.readable(_L.primary if not boxed else _L.title_color, under, 3.0)
        else:
            big_ink = slide_look.readable(_L.accent, under, 3.0) if slide_look.contrast(_L.accent, under) >= 3.0 else on_card
        parts.append(_text(s, x + Inches(0.2), y + int(Inches(0.3) * k), cw - Inches(0.4), int(Inches(1.5) * k), figure,
                           size, big_ink, True, PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE, _L.title_font))
        percent = _PERCENT_RE.match(figure.replace(" ", ""))
        yy = y + int(Inches(1.85) * k)
        if percent and float(percent.group(1)) <= 100:
            # A share is shown as a share: a bar filled that far.
            track_w = cw - Inches(0.8)
            parts.append(_rect(s, x + Inches(0.4), yy, track_w, Inches(0.14), slide_look.mix(under, on_card, 0.25)))
            parts.append(_rect(s, x + Inches(0.4), yy, max(1, int(track_w * float(percent.group(1)) / 100.0)),
                               Inches(0.14), big_ink if not boxed else on_card))
            yy += Inches(0.3)
        parts.append(_text(s, x + Inches(0.2), yy, cw - Inches(0.4), Inches(0.6), label if value else "", 18,
                           on_card, True, PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE))
        if note:
            parts.append(_text(s, x + Inches(0.25), yy + Inches(0.6), cw - Inches(0.5),
                               max(Inches(0.4), y + ch - yy - Inches(0.7)), note, 14,
                               slide_look.mix(on_card, under, 0.2), False, PP_ALIGN.CENTER))
    return s, parts


def _chart(prs, spec, number):
    s = _frame(prs, spec.get("title", ""), number)
    chart = spec.get("chart") or {}
    categories = [str(c) for c in (chart.get("categories") or [])][:MAX_CHART_CATEGORIES]
    series = [x for x in (chart.get("series") or []) if isinstance(x, dict)][:MAX_CHART_SERIES]
    if not categories or not series:
        return s, []            # no usable data: a titled slide, never an invented chart
    data = CategoryChartData()
    data.categories = categories
    for item in series:
        values = []
        for v in (item.get("values") or [])[:len(categories)]:
            try:
                values.append(float(v))
            except (TypeError, ValueError):
                values.append(None)
        values += [None] * (len(categories) - len(values))
        data.add_series(str(item.get("name") or ""), values)
    kind = _CHART_TYPES.get(str(chart.get("type") or "column").lower(), XL_CHART_TYPE.COLUMN_CLUSTERED)
    a = _A
    frame = s.shapes.add_chart(kind, a.x, a.y - Inches(0.05), a.w,
                               a.h + (0 if str(spec.get("source") or "").strip() else Inches(0.15)), data)
    ch = frame.chart
    ch.font.size = Pt(14)
    ch.font.name = _L.body_font
    ch.font.color.rgb = _c(_L.text)
    ch.has_legend = len(series) > 1 or kind == XL_CHART_TYPE.PIE
    if ch.has_legend:
        ch.legend.position = XL_LEGEND_POSITION.BOTTOM
        ch.legend.include_in_layout = False
    palette = [slide_look.readable(c, _L.bg, 1.6) for c in _L.palette] or [_L.primary]
    n = len(palette)
    if kind != XL_CHART_TYPE.PIE:
        for i, plot_series in enumerate(ch.plots[0].series):
            fmt = plot_series.format
            if kind == XL_CHART_TYPE.LINE_MARKERS:
                fmt.line.color.rgb = _c(palette[i % n])
                fmt.line.width = Pt(3)
            else:
                fmt.fill.solid()
                fmt.fill.fore_color.rgb = _c(palette[i % n])
    else:
        for i, point in enumerate(ch.plots[0].series[0].points):
            point.format.fill.solid()
            point.format.fill.fore_color.rgb = _c(palette[i % n])
    ch.plots[0].has_data_labels = True
    if kind == XL_CHART_TYPE.PIE:
        try:
            labels = ch.plots[0].data_labels
            labels.show_category_name, labels.show_percentage, labels.show_value = True, True, False
            labels.number_format, labels.number_format_is_linked = "0%", False
            labels.position = XL_LABEL_POSITION.OUTSIDE_END
            labels.font.size = Pt(14)
            labels.font.color.rgb = _c(_L.text)
            ch.has_legend = False
        except Exception:  # noqa: BLE001 - the plain labels stay
            pass
    return s, [frame]


_SECTIONS = [0]                      # how many section pages this deck has had (their big number)


def _section_number(s, title, lead):
    """A strip of the deck's colour, the chapter's number very large, its title beside it."""
    block, _ink, _accent = _panel()
    _background(s, _L.bg)
    _rect(s, 0, 0, Inches(0.45), H, block)
    _decorate(s, "section")
    strong = _L.primary if slide_look.contrast(_L.primary, _L.bg) >= 2.0 else _L.title_color
    num = _text(s, Inches(1.1), Inches(2.1), Inches(3.4), Inches(2.8), f"{_SECTIONS[0]:02d}", 120, strong, True,
                PP_ALIGN.LEFT, MSO_ANCHOR.MIDDLE, _L.title_font)
    t = _title(s, Inches(4.6), Inches(2.55), Inches(8.0), Inches(1.6), title, 34, _L.on(_L.bg, _L.text, 3.0),
               MSO_ANCHOR.MIDDLE, PP_ALIGN.LEFT)
    parts = [num, t, _rect(s, Inches(4.65), Inches(4.25), Inches(1.4), Inches(0.08), strong)]
    if lead:
        parts.append(_text(s, Inches(4.6), Inches(4.5), Inches(8.0), Inches(0.9), lead, 18,
                           slide_look.readable(_L.muted, _L.bg, 4.5)))
    return parts


def _section_watermark(s, title, lead):
    """The page left almost empty: the chapter's number huge and faint behind, the title
    low on the left."""
    _background(s, _L.bg, _L.bg_to, _L.bg_angle)
    _decorate(s, "section")
    faint = slide_look.mix(_L.bg, _L.primary if slide_look.contrast(_L.primary, _L.bg) >= 1.5 else _L.text, 0.13)
    _text(s, Inches(5.6), Inches(0.2), Inches(7.4), Inches(7.0), f"{_SECTIONS[0]:02d}", 330, faint, True,
          PP_ALIGN.RIGHT, MSO_ANCHOR.MIDDLE, _L.title_font)
    rule = _rect(s, Inches(0.95), Inches(4.0), Inches(1.2), Inches(0.09),
                 slide_look.readable(_L.accent, _L.bg, 1.6))
    t = _title(s, Inches(0.9), Inches(4.2), Inches(9.0), Inches(1.3), title, 38, _L.title_color,
               MSO_ANCHOR.MIDDLE, PP_ALIGN.LEFT)
    parts = [t, rule]
    if lead:
        parts.append(_text(s, Inches(0.9), Inches(5.55), Inches(9.0), Inches(0.9), lead, 18,
                           slide_look.readable(_L.muted, _L.bg, 4.5)))
    return parts


def _section_full(s, title, lead):
    _background(s, _L.cover_bg, _L.cover_to, _L.cover_angle)
    _decorate(s, "section")
    align = _ALIGN[_L.cover_align]
    if _L.title_mark in ("bar", "dot") and _L.cover_align == "left":
        _rect(s, Inches(0.8), Inches(3.1), Inches(0.12), Inches(1.3), _L.cover_accent)
    t = _title(s, Inches(1.15), Inches(2.9), Inches(11.0), Inches(1.7), title, 34, _L.cover_text,
               MSO_ANCHOR.MIDDLE, align)
    parts = [t]
    if lead:
        parts.append(_text(s, Inches(1.15), Inches(4.6), Inches(11.0), Inches(0.9), lead, 18,
                           slide_look.readable(_L.cover_accent, _L.cover_bg, 3.0), align=align))
    return parts


_SECTION_PAGES = {"number": _section_number, "watermark": _section_watermark, "full": _section_full}


def _section_pictured(s, title, lead, picture):
    """A chapter page with its picture: the picture over the page, the chapter's number
    and title on a veil over it."""
    _background(s, (20, 20, 20))
    _backdrop(s, picture, 50.0)
    ink, accent = _on_picture()
    num = _text(s, Inches(0.9), Inches(1.6), Inches(4.0), Inches(2.2), f"{_SECTIONS[0]:02d}", 110, accent, True,
                PP_ALIGN.LEFT, MSO_ANCHOR.MIDDLE, _L.title_font)
    t = _title(s, Inches(0.95), Inches(3.9), Inches(11.0), Inches(1.4), title, 38, ink, MSO_ANCHOR.MIDDLE,
               PP_ALIGN.LEFT)
    parts = [num, t, _rect(s, Inches(1.0), Inches(5.35), Inches(1.4), Inches(0.08), accent)]
    if lead:
        parts.append(_text(s, Inches(0.95), Inches(5.55), Inches(11.0), Inches(0.9), lead, 18, (235, 235, 235)))
    return parts


def _section(prs, spec, number):
    s = _new_slide(prs)
    _SECTIONS[0] += 1
    points = [str(p) for p in (spec.get("bullets") or []) if str(p).strip()]
    lead = points[0] if points else ""
    if _readable_image(str(spec.get("image") or "")):
        return s, _section_pictured(s, spec.get("title", ""), lead, str(spec["image"]))
    draw = _SECTION_PAGES.get(_L.section_layout, _section_full)
    return s, draw(s, spec.get("title", ""), lead)


def _pictured(prs, spec, number):
    """A picture and what it is about, side by side: the picture has half the page, the
    words - one statement, or up to four points - have the other half."""
    s = _frame(prs, spec.get("title", ""), number)
    a = _A
    right = str(spec.get("picture_side") or "").lower() != "left" and (_SECTIONS[0] + number) % 2 == 0 \
        or str(spec.get("picture_side") or "").lower() == "right"
    pw = int(a.w * 0.5)
    px = a.x + a.w - pw if right else a.x
    tx = a.x if right else a.x + pw + Inches(0.4)
    tw = a.w - pw - Inches(0.4)
    parts = [_picture_fill(s, str(spec["image"]), px, a.y, pw, a.h)]
    words = str(spec.get("text") or "").strip()
    points = [str(p) for p in (spec.get("bullets") or []) if str(p).strip()][:4]
    if words and not points:
        size = 32 if _units(words) <= 36 else 28 if _units(words) <= 70 else 24 if _units(words) <= 110 else 20
        per_line = max(6, int(tw / Inches(1) * 72 / size * 2) - 2)
        tall = int(Inches(1) * math.ceil(_units(words) / per_line) * size * 1.35 / 72) + Inches(0.3)
        top = a.y + max(Inches(0.3), int((a.h - tall) / 2))
        parts.append(_rect(s, tx, top - Inches(0.25), Inches(0.9), Inches(0.08), _L.accent))
        parts.append(_text(s, tx, top, tw, min(tall, a.y + a.h - top), words, size, _L.text, False,
                           PP_ALIGN.LEFT, MSO_ANCHOR.TOP, _L.title_font))
    else:
        n = max(1, len(points))
        size = 24 if n <= 3 else 20
        per_line = max(6, int((tw - Inches(0.5)) / Inches(1) * 72 / size * 2) - 2)
        while size > 16 and any(_units(p) > per_line * 3 for p in points):
            size -= 2
            per_line = max(6, int((tw - Inches(0.5)) / Inches(1) * 72 / size * 2) - 2)
        step = min(Inches(1.5), int(a.h / n))
        y = a.y + max(0, int((a.h - step * n) * 0.35))
        for i, point in enumerate(points):
            _marker(s, i, tx + Inches(0.03), y, step, size)
            parts.append(_labelled(s, tx + (Inches(0.4) if _L.bullet != "none" else 0), y,
                                   tw - (Inches(0.4) if _L.bullet != "none" else 0), step, point, size))
            y += step
    caption = str(spec.get("caption") or "").strip()
    if caption:
        parts.append(_text(s, px, a.y + a.h + Inches(0.03), pw, Inches(0.36), caption, 11, _L.muted))
    return s, parts


def _steps_down(s, points):
    """The steps one under another, a line running down through their numbers: where the
    page is narrow and tall, four steps side by side were four columns of 14 pt text over
    half a page of nothing (live deck, 2026-11-15)."""
    a = _A
    n = len(points)
    step = min(Inches(1.5), int(a.h / n))
    d = min(Inches(0.8), int(step * 0.62))
    top = a.y + max(0, int((a.h - step * n) / 2))
    head_size, body_size = (22, 17) if n <= 4 else (20, 15)
    x = a.x + Inches(0.1)
    parts = [_rect(s, x + int(d / 2) - Inches(0.03), top + int(step / 2), Inches(0.06), step * (n - 1),
                   slide_look.mix(_L.bg, _L.primary, 0.35))]
    for i, point in enumerate(points):
        y = top + i * step
        m = _LABEL_RE.match(point)
        cy = y + int((step - d) / 2)
        parts.append(_rect(s, x, cy, d, d, _L.primary, MSO_SHAPE.OVAL))
        parts.append(_text(s, x, cy, d, d, str(i + 1), 24 if n <= 4 else 20, _L.on_primary, True,
                           PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE, _L.title_font))
        tx = x + d + Inches(0.35)
        tw = a.x + a.w - tx
        if m:
            head_w = int(min(tw * 0.34, Inches(2.6)))
            parts.append(_text(s, tx, y, head_w, step, m.group(1), head_size, _L.title_color, True,
                               anchor=MSO_ANCHOR.MIDDLE))
            parts.append(_text(s, tx + head_w + Inches(0.1), y, tw - head_w - Inches(0.1), step, m.group(2),
                               body_size, _L.text, anchor=MSO_ANCHOR.MIDDLE))
        else:
            parts.append(_text(s, tx, y, tw, step, point, head_size, _L.text, anchor=MSO_ANCHOR.MIDDLE))
    return parts


def _steps(prs, spec, number):
    """A process: numbered circles on a line, each with what happens there. A list of
    steps read as a list; drawn along a line it is seen at a glance."""
    s = _frame(prs, spec.get("title", ""), number)
    a = _A
    points = [str(p) for p in (spec.get("bullets") or []) if str(p).strip()][:6]
    if not points:
        return s, []
    n = len(points)
    if a.narrow and n >= 3:
        return s, _steps_down(s, points)
    cw = int(a.w / n)
    small = n > 4 or a.narrow
    large = n <= 3 and not a.narrow
    d = Inches(0.8) if small else Inches(1.3) if large else Inches(1.0)
    y = a.y + (Inches(0.35) if large else Inches(0.5)) + max(0, int((a.h - Inches(5.0)) * 0.35))
    first, last = a.x + int(cw / 2), a.x + cw * (n - 1) + int(cw / 2)
    parts = [_rect(s, first, y + int(d / 2) - Inches(0.03), max(1, last - first), Inches(0.06),
                   slide_look.mix(_L.bg, _L.primary, 0.35))]
    for i, point in enumerate(points):
        cx = a.x + cw * i + int(cw / 2)
        m = _LABEL_RE.match(point)
        parts.append(_rect(s, cx - int(d / 2), y, d, d, _L.primary, MSO_SHAPE.OVAL))
        parts.append(_text(s, cx - int(d / 2), y, d, d, str(i + 1), 22 if small else 36 if large else 28,
                           _L.on_primary, True, PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE, _L.title_font))
        head = m.group(1) if m else point
        body = m.group(2) if m else ""
        parts.append(_text(s, cx - int(cw / 2) + Inches(0.1), y + d + Inches(0.25), cw - Inches(0.2), Inches(0.85),
                           head, 18 if small else 26 if large else 22, _L.title_color, True, PP_ALIGN.CENTER,
                           MSO_ANCHOR.MIDDLE))
        if body:
            parts.append(_text(s, cx - int(cw / 2) + Inches(0.25), y + d + Inches(1.15), cw - Inches(0.5),
                               max(Inches(1.0), a.y + a.h - (y + d + Inches(1.15))), body,
                               14 if small else 20 if large else 17, _L.text, False, PP_ALIGN.CENTER))
    return s, parts


def _side(value) -> tuple:
    if isinstance(value, dict):
        return (str(value.get("title") or value.get("label") or "").strip(),
                [p for p in (_point(x) for x in (value.get("bullets") or value.get("points") or [])) if p])
    return "", []


def _compare(prs, spec, number):
    """Two things side by side (before / after, A or B, buyer / seller): each in its own
    panel under its own heading, so the eye goes across."""
    s = _frame(prs, spec.get("title", ""), number)
    a = _A
    sides = [_side(spec.get("left")), _side(spec.get("right"))]
    parts = []
    gap = Inches(0.3)
    w, top, height = int((a.w - gap) / 2), a.y + Inches(0.05), a.h - Inches(0.1)
    heads = (_L.primary, _L.text if slide_look.contrast(_L.accent, _L.primary) < 1.6 else _L.accent)
    for i, (title, points) in enumerate(sides):
        x = a.x + i * (w + gap)
        if _L.card_style == "open":
            under = _L.bg
            parts.append(_rect(s, x, top + Inches(0.85), w, Inches(0.04), heads[i]))
            parts.append(_text(s, x, top, w, Inches(0.85), title, 24, slide_look.readable(heads[i], under, 3.0), True,
                               anchor=MSO_ANCHOR.MIDDLE, face=_L.title_font))
        else:
            if _L.card_style == "outline":
                panel, under = _rect(s, x, top, w, height, None, line=_L.primary), _L.bg
            else:
                under = _L.surface if _L.card_style == "fill" else slide_look.mix(_L.bg, _L.accent, 0.10)
                panel = _rect(s, x, top, w, height, under)
            head = _rect(s, x, top, w, Inches(0.85), heads[i])
            parts += [panel, head, _text(s, x + Inches(0.3), top, w - Inches(0.6), Inches(0.85), title, 22,
                                         slide_look.readable((255, 255, 255), heads[i]), True,
                                         anchor=MSO_ANCHOR.MIDDLE, face=_L.title_font)]
        points = points[:6]
        k = max(1, len(points))
        size = 20 if k <= 3 else 18 if k <= 4 else 16
        if a.narrow:
            size = min(size, 16)
        step = min(Inches(1.0), int((height - Inches(1.2)) / k))
        y = top + Inches(1.05)
        for point in points:
            parts.append(_rect(s, x + Inches(0.32), y + int(step / 2) - Inches(0.06), Inches(0.12), Inches(0.12),
                               heads[i], MSO_SHAPE.OVAL))
            parts.append(_text(s, x + Inches(0.6), y, w - Inches(0.9), step, point, size, _L.on(under),
                               anchor=MSO_ANCHOR.MIDDLE))
            y += step
    return s, parts


def _words(spec) -> str:
    return str(spec.get("text") or next((p for p in (spec.get("bullets") or []) if str(p).strip()), "")).strip()


def _quote(prs, spec, number):
    s = _frame(prs, spec.get("title", ""), number)
    a = _A
    words = _words(spec)
    size = 34 if _units(words) <= 44 else 28 if _units(words) <= 80 else 22
    if a.narrow:
        size -= 4
    mark = _text(s, a.x + Inches(0.15), a.y - Inches(0.25), Inches(1.6), Inches(1.6), "「", 80,
                 slide_look.readable(_L.accent, _L.bg, 2.0), True, face=_L.title_font)
    bh = min(Inches(3.4), a.h - Inches(1.6))
    by_ = a.y + Inches(0.55) + max(0, int((a.h - Inches(5.0)) * 0.3))
    body = _text(s, a.x + Inches(1.15), by_, a.w - Inches(2.2), bh, words, size, _L.text, False,
                 PP_ALIGN.LEFT, MSO_ANCHOR.MIDDLE, _L.title_font)
    parts = [mark, body]
    by = str(spec.get("by") or "").strip()
    if by:
        parts.append(_text(s, a.x + Inches(1.15), by_ + bh + Inches(0.2), a.w - Inches(2.2), Inches(0.6), "—— " + by,
                           18, _L.muted, align=PP_ALIGN.RIGHT))
    return s, parts


def _big(prs, spec, number):
    s = _frame(prs, spec.get("title", ""), number)
    a = _A
    words = _words(spec)
    caption = str(spec.get("caption") or "").strip()
    if not words:                       # only a caption was written: it is the statement
        words, caption = caption, ""
    size = (96 if _units(words) <= 10 else 72 if _units(words) <= 18 else 54 if _units(words) <= 30
            else 40 if _units(words) <= 56 else 30)
    if a.narrow:
        size = int(size * 0.75)
    bh = int(a.h * 0.64)
    big = _text(s, a.x, a.y + Inches(0.15), a.w, bh, words, size,
                slide_look.readable(_L.primary if not slide_look.is_dark(_L.bg) else _L.accent, _L.bg, 3.0), True,
                PP_ALIGN.CENTER, MSO_ANCHOR.MIDDLE, _L.title_font)
    parts = [big]
    if caption:
        parts.append(_text(s, a.x + Inches(0.5), a.y + Inches(0.25) + bh, a.w - Inches(1.0), Inches(1.0), caption, 22,
                           _L.muted, align=PP_ALIGN.CENTER))
    return s, parts


def _slot(slide, path, label, x, y, w, h):
    """The picture, or a box that says what belongs there (to be dropped in by hand)."""
    if _readable_image(str(path or "")):
        return [_picture(slide, str(path), x, y, w, h)]
    box = _box(slide, x, y, w, h, None, line=_L.muted)
    return [box, _text(slide, x, y, w, h, label, 16, _L.muted, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)]


def _contact(prs, spec, number):
    """Who to reach: a photo, the lines (name, phone, LINE, address…), a QR code. What is
    not given is a labelled box, so the owner can put their own in."""
    s = _frame(prs, spec.get("title", ""), number)
    a = _A
    photo_w, qr_w = int(a.w * 0.25), int(a.w * 0.22)
    area = min(Inches(4.4), a.h - Inches(0.3))
    top = a.y + Inches(0.15) + max(0, int((a.h - Inches(0.3) - area) * 0.35))
    parts = _slot(s, spec.get("photo") or spec.get("image"), "放照片", a.x + Inches(0.05), top, photo_w, area)
    lines = [str(p) for p in (spec.get("bullets") or []) if str(p).strip()][:6]
    lx = a.x + photo_w + Inches(0.35)
    width = a.w - photo_w - qr_w - Inches(0.9)
    # Sized so every line fits: three long lines at 30 pt ran into each other (owner's
    # deck, 2026-11-15). Each line gets the height its own wrapped text needs.
    size, rows = 16, [1] * len(lines)
    for whole in (True, False):
        fits = False
        for size in (28, 24, 20, 18, 16, 14):
            per_line = max(6, int(width / Inches(1) * 72 / size * 2) - 4)
            rows = [max(1, math.ceil((_units(line) + 2) / per_line)) for line in lines]
            fits = ((sum(rows) * size * 1.35 + len(lines) * size * 0.5) <= area / Inches(1) * 72
                    and (not whole or max(rows, default=1) == 1))
            if fits:
                break
        if fits:
            break
    y = top
    spare = area - int(Inches(1) * (sum(rows) * size * 1.35 + len(lines) * size * 0.5) / 72)
    y += max(0, int(spare / 2))
    for line, r in zip(lines, rows):
        h = int(Inches(1) * (r * size * 1.35 + size * 0.5) / 72)
        parts.append(_labelled(s, lx, y, width, h, line, size))
        y += h
    side = min(qr_w, Inches(2.7))
    qx = a.x + a.w - side - Inches(0.1)
    parts += _slot(s, spec.get("qr"), "放 QR Code", qx, top + Inches(0.4), side, side)
    note = str(spec.get("caption") or "").strip()
    if note:
        parts.append(_text(s, qx - Inches(0.3), top + Inches(0.5) + side, side + Inches(0.6), Inches(0.9), note, 14,
                           _L.muted, align=PP_ALIGN.CENTER))
    return s, parts


def _canvas(prs, spec, number):
    """A slide the model lays out itself: text, shapes and pictures in percent of the
    slide. Text is made readable on what it stands on and shrunk until it fits its box."""
    s = _new_slide(prs)
    back = slide_look.rgb(spec.get("background"))
    _background(s, back or _L.bg, None if back else _L.bg_to, _L.bg_angle)
    if spec.get("decorations") is not False:
        _decorate(s, "content")
    title = str(spec.get("title") or "").strip()
    shown = spec.get("show_title") is not False and title
    if shown:
        _title(s, Inches(0.7), Inches(0.45), Inches(11.9), Inches(0.9), title, _L.title_size,
               slide_look.readable(_L.title_color, back or _L.bg, 3.0), MSO_ANCHOR.MIDDLE, _ALIGN[_L.title_align])
    else:
        hidden = s.shapes.title                    # kept for the outline view, off the page
        hidden.text_frame.text = title
        hidden.left, hidden.top, hidden.width, hidden.height = 0, -Inches(1.2), Inches(4), Inches(0.6)
    parts = []
    under = back or _L.bg
    for el in [e for e in (spec.get("elements") or []) if isinstance(e, dict)][:MAX_CANVAS_ELEMENTS]:
        try:
            x, y = W * float(el.get("x", 0)) / 100, H * float(el.get("y", 0)) / 100
            w, h = W * float(el.get("w", 20)) / 100, H * float(el.get("h", 10)) / 100
        except (TypeError, ValueError):
            continue
        if w <= 0 or h <= 0:
            continue
        kind = str(el.get("type") or ("image" if el.get("image") else "text" if el.get("text") else "shape")).lower()
        fill = _L.colour(el.get("fill")) if el.get("fill") else None
        if kind == "image":
            parts += _slot(s, el.get("image"), str(el.get("label") or "放圖片"), x, y, w, h)
            continue
        if kind == "shape" or fill is not None:
            shape = str(el.get("shape") or "rect").lower()
            box = _rect(s, x, y, w, h, fill if fill is not None else _L.accent,
                        _SHAPES.get(shape, MSO_SHAPE.RECTANGLE),
                        line=_L.colour(el.get("line")) if el.get("line") else None,
                        opacity=float(el.get("opacity") or 100))
            corner = el.get("corner")
            if shape == "pill" or corner:
                try:
                    if shape != "pill":
                        box = _swap_round(s, box, x, y, w, h, fill if fill is not None else _L.accent, el)
                    box.adjustments[0] = 0.5 if shape == "pill" else max(0.0, min(0.5, float(corner)))
                except Exception:  # noqa: BLE001
                    pass
            parts.append(box)
            if kind == "shape":
                continue
        words = str(el.get("text") or "")
        if not words.strip():
            continue
        on = fill if fill is not None and float(el.get("opacity") or 100) > 55 else under
        size = int(max(10, min(120, float(el.get("size") or 20))))
        # Shrunk until it fits: how many half-characters the box holds at this size.
        longest = max(_units(line) for line in words.split("\n"))
        rows = len(words.split("\n"))
        while size > 12:
            per_line = max(4, int(w / Inches(1) * 72 / size * 2) - 2)
            need = sum(max(1, math.ceil(_units(line) / per_line)) for line in words.split("\n"))
            if need * size * 1.25 <= h / Inches(1) * 72 + 2 or (rows == 1 and longest <= per_line):
                break
            size -= 2
        want = _L.colour(el.get("color")) if el.get("color") else None
        ink = slide_look.readable(want if want is not None else _L.text, on, 3.0 if size >= 24 else 4.5)
        face = slide_look._font(el.get("font"), ("", False))[0] or (_L.title_font if el.get("role") == "title" else "")
        parts.append(_text(s, x, y, w, h, words, size, ink, bool(el.get("bold")),
                           _ALIGN.get(str(el.get("align") or "left").lower(), PP_ALIGN.LEFT),
                           {"top": MSO_ANCHOR.TOP, "bottom": MSO_ANCHOR.BOTTOM}.get(
                               str(el.get("valign") or "middle").lower(), MSO_ANCHOR.MIDDLE), face))
    _text(s, Inches(12.2), Inches(6.95), Inches(0.9), Inches(0.4), str(number), 11,
          slide_look.readable(_L.muted, under, 3.0), align=PP_ALIGN.RIGHT)
    return s, parts


def _swap_round(slide, box, x, y, w, h, fill, el):
    """A rectangle asked for with a corner: drawn again as a rounded one."""
    box._element.getparent().remove(box._element)
    return _rect(slide, x, y, w, h, fill, MSO_SHAPE.ROUNDED_RECTANGLE,
                 line=_L.colour(el.get("line")) if el.get("line") else None, opacity=float(el.get("opacity") or 100))


_BUILDERS = {"bullets": _bullets, "cards": _cards, "stats": _stats, "chart": _chart,
             "section": _section, "table": _table, "quote": _quote, "big": _big,
             "contact": _contact, "canvas": _canvas, "steps": _steps, "compare": _compare,
             "picture": _pictured}


def _pick_layout(spec) -> str:
    layout = str(spec.get("layout") or "").lower()
    if spec.get("elements") and layout in ("", "canvas"):
        return "canvas"
    if layout == "canvas" and not spec.get("elements"):
        layout = ""
    if layout == "compare" and not (_side(spec.get("left"))[1] and _side(spec.get("right"))[1]):
        layout = ""                       # nothing on one side: the points decide
    if layout == "picture" and not _readable_image(str(spec.get("image") or "")):
        layout = ""                       # no picture to show: the points decide
    if layout == "table" and not _table_of(spec):
        layout = ""                       # no rows to draw: the points decide
    # Points that are rows of one shape are a table whatever was asked for: four deals
    # as four long bullets is a list nobody can compare.
    if layout in ("", "bullets") and not spec.get("image") and _table_of(spec):
        return "table"
    if layout in _BUILDERS:
        return layout
    if spec.get("chart"):
        return "chart"
    points = [str(p) for p in (spec.get("bullets") or [])]
    if 2 <= len(points) <= 4 and all(_STAT_RE.match(p) and len(p) <= 24
                                     and re.search(r"\d", _STAT_RE.match(p).group(2)) for p in points):
        return "stats"
    if 2 <= len(points) <= 4 and all(len(p) <= 40 for p in points) and not spec.get("image"):
        return "cards"
    return "bullets"


def _paginate(spec: dict, layout: str) -> list[dict]:
    """One spec, or the same spec continued over as many slides as its points need."""
    if layout == "table":
        data = _table_of(spec)
        rows = data.get("rows") or []
        if len(rows) <= MAX_TABLE_ROWS:
            return [spec]
        out = []
        for k in range(0, len(rows), MAX_TABLE_ROWS):
            part = dict(spec, layout="table",
                        table={"columns": data.get("columns") or [], "rows": rows[k:k + MAX_TABLE_ROWS]})
            if k:
                part["title"] = f"{spec.get('title', '')}（續）"
                part.pop("notes", None)
            out.append(part)
        return out
    per = PER_SLIDE.get(layout)
    points = [p for p in (spec.get("bullets") or []) if str(p).strip()]
    if not per or len(points) <= per:
        return [spec]
    out = []
    for k in range(0, len(points), per):
        part = dict(spec, bullets=points[k:k + per], layout=layout)
        if k:
            part["title"] = f"{spec.get('title', '')}（續）"
            part.pop("image", None)
            part.pop("notes", None)
        out.append(part)
    return out


def _chart_omissions(spec: dict) -> list[str]:
    """What of a chart's data will NOT be shown, in words."""
    chart = spec.get("chart") or {}
    name = spec.get("title") or "圖表"
    cats = list(chart.get("categories") or [])
    series = [x for x in (chart.get("series") or []) if isinstance(x, dict)]
    out = []
    if len(cats) > MAX_CHART_CATEGORIES:
        out.append(f"「{name}」圖表只放得下前 {MAX_CHART_CATEGORIES} 個類別（共 {len(cats)} 個）")
    if len(series) > MAX_CHART_SERIES:
        out.append(f"「{name}」圖表只放得下前 {MAX_CHART_SERIES} 組數據（共 {len(series)} 組）")
    shown = min(len(cats), MAX_CHART_CATEGORIES)
    extra = [str(x.get("name") or "") for x in series[:MAX_CHART_SERIES]
             if len(x.get("values") or []) > shown]
    if cats and extra:
        out.append(f"「{name}」圖表的數據比類別多，多出來的數值沒有畫出來（{'、'.join(extra)}）")
    if str(chart.get("type") or "").lower() == "pie" and len(series) > 1:
        out.append(f"「{name}」是圓餅圖，只能顯示第一組數據，其餘 {len(series) - 1} 組沒有畫出來")
    return out


def _point(item) -> str:
    """One point as text, whatever shape it was written in: 「label：text」 for an object
    with a heading and a body."""
    if isinstance(item, dict):
        head = str(item.get("title") or item.get("label") or item.get("name") or item.get("heading") or "").strip()
        body = str(item.get("text") or item.get("value") or item.get("content") or item.get("description")
                   or item.get("desc") or item.get("body") or "").strip()
        return f"{head}：{body}" if head and body else head or body
    return str(item or "").strip()


def _as_written(spec: dict) -> dict:
    """The slide with its points under `bullets`. A model wrote a cards slide's content
    as `cards` / `items` / `points` and the slide came out as one empty card (live,
    2026-11-15); a list under any of those names is what the slide says."""
    points = spec.get("bullets")
    if not points:
        for key in ("points", "items", "cards", "stats", "content", "lines"):
            if isinstance(spec.get(key), (list, tuple)) and spec.get(key):
                points = spec[key]
                break
    if isinstance(points, str):
        points = [p for p in re.split(r"[\n；;]+", points) if p.strip()]
    if not points:
        return spec
    return dict(spec, bullets=[p for p in (_point(x) for x in points) if p])


def build(title: str, subtitle: str, slides: list[dict], path: Path, design=None, figures_backed=None) -> dict:
    """Draw the deck. `design` is the look the model made for it (slide_look); without
    one a look is made for this deck from its own title."""
    global _L
    with _BUILDING:
        _L = slide_look.parse(design, title or "簡報")
        look = _L
        _A.plain()
        _SECTIONS[0] = 0
        shown = 0                          # content slides that show something
        content = 0
        prs = Presentation()
        prs.slide_width, prs.slide_height = W, H
        used = []
        continued: list[str] = []
        omitted: list[str] = []
        plan = []                          # every page, laid out, before any is drawn
        unsourced: list[str] = []          # slides whose figures name no source
        for spec in slides:
            spec = _as_written(spec if isinstance(spec, dict) else {"title": str(spec)})
            layout = _pick_layout(spec)
            pages = _paginate(spec, layout)
            if len(pages) > 1:
                continued.append(f"「{spec.get('title', '')}」內容較多，接續成 {len(pages)} 張")
            if layout == "chart":
                omitted += _chart_omissions(spec)
            plan += [(layout, page) for page in pages]
        _DECK["title"], _DECK["total"] = str(title or "簡報"), len(plan) + 1
        _title_slide(prs, title or "簡報", subtitle)
        number = 1
        for layout, page in plan:
            number += 1
            _A.plain()
            slide, parts = _BUILDERS[layout](prs, page, number)
            source = str(page.get("source") or "").strip()
            if source and layout in ("stats", "chart") and figures_backed is not None and not figures_backed(page):
                source = ""               # a source that was written down, with nothing looked up
            if source and layout not in ("section", "canvas"):
                # Where a figure comes from is said on the slide that shows it.
                parts.append(_text(slide, _A.x - Inches(0.05), _A.y + _A.h + Inches(0.03), _A.w, Inches(0.36),
                                   "資料來源：" + source[:90], 11, _L.muted))
            elif layout in ("stats", "chart") and parts:
                # Figures nobody can trace are not passed off as findings: 78 % / 8.5 % /
                # 48 天 stood on a slide with nothing behind them (live deck, 2026-11-15).
                parts.append(_text(slide, _A.x - Inches(0.05), _A.y + _A.h + Inches(0.03), _A.w, Inches(0.36),
                                   UNSOURCED, 11, _L.muted))
                unsourced.append(str(page.get("title") or f"第 {number} 張"))
            if look.motion:
                _fade_transition(slide)
                _appear_in_turn(slide, parts)
            used.append(layout)
            if layout != "section":
                content += 1
                pictured = any(getattr(sh, "shape_type", None) == 13 for sh in slide.shapes
                               if not (look.logo and sh.height < Inches(0.7)))
                shown += 1 if (layout in VISUAL_LAYOUTS or pictured) else 0
            notes = str(page.get("notes") or "").strip()
            if notes:
                slide.notes_slide.notes_text_frame.text = notes
        prs.save(str(path))
        return {"slide_count": len(prs.slides), "layouts": used, "continued": continued,
                "omitted": omitted, "content_slides": content, "slides_that_show": shown,
                "unsourced": unsourced,
                "sections": _SECTIONS[0],
                "design": {"given": look.given, "summary": slide_look.describe(look),
                           "from_logo": look.from_logo, "primary": slide_look.hex_of(look.primary),
                           "font": look.title_font,
                           "page": look.page, "cover": look.cover_layout, "section": look.section_layout,
                           "concept": look.concept, "notes": list(look.notes), "motion": look.motion}}
