"""Edit video on this computer the way an editor would.

Cut, join, reframe, speed, transitions (dissolve, slide, wipe, zoom, iris, page turn,
dip to black), looks, text, stickers, logo, music, subtitles from speech, the best
moments of long footage, and cuts on the beat of the music. Everything runs locally
on PyAV, which carries its own FFmpeg (libx264 + aac here); no file leaves the machine.

Speed comes from keeping pictures inside FFmpeg. Each clip is fitted to the output
shape and given its look by an FFmpeg filter graph (scale, crop, blur, colour) and
goes to the encoder as it comes out. A frame is turned into an array only when
something Python draws is on it at that moment - a transition, a title, a caption, a
sticker, a logo, a fade - and only for those frames. (Doing every frame through
Pillow cost ~80 ms a frame at 1080x1920; the encoder itself needs ~6.)

Sound is assembled on disk (a memory-mapped file), clip by clip, so an hour of film
does not need an hour of audio in memory: each clip's sound at its speed, faded where
clips overlap, music under it. Subtitles from speech are heard from that assembled
sound, so their times are the finished film's. The result is reopened and measured
before it is reported.
"""

from __future__ import annotations

import math
import re
import tempfile
from collections import deque
from dataclasses import dataclass, field
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterator, Optional

from app.media import text_draw as _td  # emoji drawn in the emoji font
from app.media import text_fx

from app.media import video_effects as fx

SAMPLE_RATE = 48_000
MAX_OUTPUT_SECONDS = 3600
IMAGE_SECONDS = 3.0
_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
from app.media import aspects as _aspects

_ASPECTS = _aspects.NAMED      # the named shapes; any W:H is read by aspects.ratio
_FONT_CANDIDATES = (r"C:\Windows\Fonts\msjhbd.ttc", r"C:\Windows\Fonts\msjh.ttc",
                    r"C:\Windows\Fonts\mingliu.ttc",
                    "/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/STHeiti Medium.ttc")
TRANSITIONS = fx.TRANSITIONS
LOOKS = ("none", "bw", "vintage", "warm", "cool", "vivid")
PHOTO_MOTIONS = ("in", "out", "left", "right", "none")
_COLORS = {"white": (255, 255, 255), "白": (255, 255, 255), "yellow": (255, 221, 51),
           "黃": (255, 221, 51), "black": (20, 20, 20), "黑": (20, 20, 20),
           "red": (235, 64, 52), "紅": (235, 64, 52), "pink": (255, 128, 171), "粉紅": (255, 128, 171),
           "blue": (66, 165, 245), "藍": (66, 165, 245), "green": (102, 214, 112), "綠": (102, 214, 112),
           "orange": (255, 160, 60), "橘": (255, 160, 60)}
_SIZES = {"small": 0.042, "medium": 0.055, "large": 0.075, "huge": 0.1, "hook": 0.15, "giant": 0.28}


class VideoEditError(Exception):
    """A request this editor cannot honour, said in words a person can act on."""


@dataclass
class Clip:
    path: Path
    start: float = 0.0
    end: Optional[float] = None
    seconds: float = IMAGE_SECONDS          # how long a still image is shown
    speed: Optional[float] = None           # this clip only; else the plan's speed
    reverse: bool = False                   # played backwards (sound too)
    freeze: float = 0.0                     # seconds its last frame is held after it
    motion: str = ""                        # a photo: in / out / left / right ("" = the plan's)

    @property
    def is_image(self) -> bool:
        return self.path.suffix.lower() in _IMAGE_SUFFIXES


@dataclass
class Caption:
    text: str
    start: float = 0.0
    end: Optional[float] = None
    position: str = "bottom"                # bottom / top / center
    size: str = "medium"                    # small / medium / large / huge
    color: str = "white"
    box: bool = False                       # a dark band behind the text
    fade: bool = False                      # appear and leave softly
    mark: Optional[tuple] = None            # (a, b) or ((a, b), (c, d)): characters lit up
    anim: str = ""                          # pop / slam / typewriter / "" (appear as is)
    mark_box: bool = False                  # the lit characters sit on a block of the accent colour
    mark_look: str = ""                     # with mark_box: box / color / underline / card
    font: str = ""                          # typeface role (app/media/design.py); "" = the default
    style: str = ""                         # box / outline / shadow / accent / underline / plain
    accent: str = ""                        # colour of an accent block or underline
    align: str = "center"                   # left / center / right
    shine: bool = False                     # a gleam sweeps across the letters once
    kept: bool = False                      # shown as given (a translated line): no beats or dressing


@dataclass
class Plan:
    clips: list[Clip]
    aspect: str = "original"
    fit: str = "crop"                       # crop fills; pad keeps all; blur fills with a blurred copy
    speed: float = 1.0
    captions: list[Caption] = field(default_factory=list)
    stickers: list = field(default_factory=list)   # video_effects.Sticker
    title: str = ""
    title_seconds: float = 3.0
    music: Optional[Path] = None
    music_volume: float = 0.6
    music_start: float = 0.0
    original_volume: float = 1.0
    max_seconds: Optional[float] = None
    fps: Optional[int] = None
    transition: str = "none"
    transition_seconds: float = 0.6
    fade_in: float = 0.0
    fade_out: float = 0.0
    look: str = "none"
    brightness: float = 1.0
    contrast: float = 1.0
    saturation: float = 1.0
    photo_motion: bool = True               # a slow zoom on still photos
    watermark: Optional[Path] = None
    watermark_position: str = "top-right"
    watermark_opacity: float = 0.85
    auto_captions: bool = False             # subtitles from what is said in the video
    caption_style: str = "plain"            # plain lines, or karaoke (a few words, the spoken one lit)
    caption_size: str = "medium"            # how auto captions look
    caption_color: str = "white"
    caption_position: str = "bottom"
    title_style: str = "fade"               # fade / slide_up / zoom / typewriter
    title_position: str = "top"             # top / center / bottom
    title_color: str = "white"
    font: str = ""                          # the film's typeface (titles, captions) unless one says otherwise
    text_style: str = ""                    # how the title and auto captions stand off the picture
    accent: str = ""                        # the film's accent colour
    caption_align: str = "center"
    caption_text_style: str = ""            # subtitles' own style ("" = the film's text_style)
    caption_font: str = ""                  # subtitles' own typeface ("" = the film's font)
    lower_thirds: list = field(default_factory=list)   # motion_graphics.LowerThird
    highlight_seconds: Optional[float] = None   # keep only the best moments, this long
    beat_sync: bool = False                 # cut on the beat of the music
    effects: list = field(default_factory=list)    # video_effects.Effect, on the film's clock
    overlays: list = field(default_factory=list)   # video_effects.Overlay: inset / split / green screen
    blur_faces: bool = False                # a mosaic over every face found
    progress_bar: str = ""                  # a colour: a bar along the bottom filling with time
    voiceover: Optional[Path] = None        # narration already on the film's clock
    voiceover_volume: float = 1.0
    long_side: Optional[int] = None         # the film's long side in pixels (else from the footage)
    storyboard: list = field(default_factory=list)     # prepared beats (app/media/storyboard.py)
    viral: bool = False                     # high-view dressing: zoom cuts each sentence, emoji
    sound_effects: bool = False             # whoosh / pop / impact / tick tied to what moves
    # The whole mix set to the loudness the platforms play at (app/media/loudness.py); None
    # leaves it as mixed.
    loudness_lufs: Optional[float] = -14.0
    # The script the speaker read from (pasted text, or a .txt / .md / .docx path): heard
    # subtitles take its words, timed to the voice (app/media/script_align.py).
    script: str = ""
    sfx: list = field(default_factory=list)            # extra (seconds, kind) sound events
    beat_pulse: bool = False                # the picture leans in on the music's beats
    # Never a jolt: no reframing cuts, punch-ins, pulses, shakes or flung transitions
    # (fx.JOLTING_MOVES / JOLTING_TRANSITIONS) - films made from still pictures.
    steady: bool = False
    # A photo given N seconds is on screen N seconds: an overlapping transition borrows
    # its frames from the photos either side, not from the film's length (video_edit;
    # a production lays out its own clock and leaves this off).
    photos_hold_their_seconds: bool = False
    hook_text: str = ""                     # the line the cold open shows (the cover's words)
    subtitle_fixes: list = field(default_factory=list)   # [{"from", "to"}]: words the owner corrected
    auto_emoji: bool = True                 # the editor's own accent on named things (a punch, not an emoji)
    # Owner, 2026-10-09: no emoji on screen (「emoji 影片顯示不出來」) - titles and lines
    # are drawn without them, and an emoji beat becomes a zoom punch with its sound.
    emoji: bool = False
    # The film's mood (the music asked for: cheerful / energetic / warm / calm …) - the
    # dressing picks its moves from it; two films never take the same sequence.
    mood: str = ""
    # What the footage was SEEN to hold (app/media/footage_watch.py): strong moments
    # {path, t, kind, energy} that the effects land on, and lines written from the
    # pictures {path, t, text} used when the model wrote none.
    moments: list = field(default_factory=list)
    no_text: bool = False                   # no words on the film at all (the owner said so)
    no_seen_lines: bool = False             # subtitles were turned off: no lines from the pictures either
    seen_lines: list = field(default_factory=list)
    ending_line: str = ""                   # the closing line the footage was seen to want
    title_break: int = 0                    # where a two-line hook title breaks (0: decided here)
    music_made: dict = field(default_factory=dict)   # {"mood", "bpm"}: our own track, remade
                                                      # with its high point on the film's peak
    follow_action: bool = False             # screen recordings: zoom where things change
    auto_emoji_skip: list = field(default_factory=list)  # moments whose automatic emoji the owner removed
    caption_look: str = ""                  # viral subtitles: box / color / underline / card
    colour_marks: bool = False              # words change colour as said (only when asked for)
    glyph_title: str = ""                   # text_fx look chosen for the title from the footage
    glyph_lines: str = ""                   # ... and for the subtitles ("" = none chosen)
    first_transition: str = ""              # the cut out of a cold open (the hook)
    last_transition: str = ""               # the cut into the closing loop frame
    skip_until: float = 0.0                 # storyboard quotes are looked for after this (past a cold open)
    focus: Optional[tuple] = None           # (x, y) of the speaker's face, for zooms and placing pictures
    face_boxes: list = field(default_factory=list)     # faces (x, y, w, h) in the source picture
    subjects: list = field(default_factory=list)       # (box, start, end): what the picture is about
    subject_boxes: list = field(default_factory=list)  # subjects in the source picture (whole film)
    title_size: str = "large"               # the opening title (a hook is "hook": one line, as big as fits)
    title_avoid_faces: bool = False         # put the title in the band with no face (set for hooks)
    auto_effects: list = field(default_factory=list)   # placed where the footage calls for them:
    #                                         zoom_punch on stressed words, flash on loud peaks
    # Only when asked for: hand-held footage steadied (app/media/stabilize.py), and the
    # steady noise under the footage's own sound turned down (app/media/denoise.py).
    stabilize: bool = False
    denoise: str = ""                       # "" / "normal" / "strong"
    steadied: dict = field(default_factory=dict)       # path -> stabilize.FileSteady (filled by edit())


# ── probing ─────────────────────────────────────────────────────────────────

def _turn(rotation) -> int:
    """Degrees clockwise the picture must be turned to stand upright (0/90/180/270)."""
    try:
        theta = (-float(rotation or 0)) % 360
    except (TypeError, ValueError):
        return 0
    for whole in (90, 180, 270):
        if abs(theta - whole) < 1:
            return whole
    return 0


def probe(path: Path) -> dict:
    """Duration, upright size, frame rate, rotation and whether there is sound."""
    import av

    if Path(path).suffix.lower() in _IMAGE_SUFFIXES:
        from PIL import Image, ImageOps

        with Image.open(path) as img:
            upright = ImageOps.exif_transpose(img)
            return {"kind": "image", "width": upright.width, "height": upright.height,
                    "duration": None, "fps": None, "has_audio": False, "turn": 0}
    try:
        with av.open(str(path)) as box:
            video = next((s for s in box.streams if s.type == "video"), None)
            audio = next((s for s in box.streams if s.type == "audio"), None)
            if video is None:
                raise VideoEditError(f"「{Path(path).name}」裡沒有畫面。")
            duration = (float(box.duration) / 1_000_000) if box.duration else (
                float(video.duration * video.time_base) if video.duration else None)
            rate = video.average_rate or video.guessed_rate
            turn = 0
            for frame in box.decode(video):
                turn = _turn(getattr(frame, "rotation", 0))
                break
            w, h = video.codec_context.width, video.codec_context.height
            if turn in (90, 270):
                w, h = h, w
            return {"kind": "video", "width": w, "height": h,
                    "duration": round(duration, 2) if duration else None,
                    "fps": round(float(rate), 2) if rate else None,
                    "has_audio": audio is not None, "turn": turn}
    except VideoEditError:
        raise
    except Exception as exc:  # noqa: BLE001 - an unreadable file is the person's to fix
        raise VideoEditError(f"「{Path(path).name}」讀不出來，可能不是影片或檔案壞了"
                             f"（{type(exc).__name__}）。") from exc


def target_size(aspect: str, source: tuple[int, int]) -> tuple[int, int]:
    """Output width and height: even numbers, long side at most 1920."""
    sw, sh = source
    long_side = min(1920, max(sw, sh))
    shape = _aspects.ratio(aspect)
    if shape is not None:
        aw, ah = shape
        if aw >= ah:
            w, h = long_side, long_side * ah / aw
        else:
            w, h = long_side * aw / ah, long_side
    else:
        scale = min(1.0, 1920 / max(sw, sh))
        w, h = sw * scale, sh * scale
    # Multiples of 4: a yuv420p frame as one array then has whole rows of chroma.
    return int(w) // 4 * 4, int(h) // 4 * 4


# ── FFmpeg pictures ─────────────────────────────────────────────────────────

def _look_filters(plan: Plan) -> list[tuple[str, str]]:
    look = plan.look if plan.look in LOOKS else "none"
    out: list[tuple[str, str]] = []
    # Looks are moves of the colour planes in yuv, where the picture already is:
    # colorbalance / colorchannelmixer convert every frame to RGB and back and took a
    # vertical cut from 4.4x to 1.1x real time.
    if look == "bw":
        out.append(("hue", "s=0"))
    elif look == "vintage":
        out += [("hue", "s=0.55"),
                ("lutyuv", "y='clip((val-128)*0.9+136,minval,maxval)'"
                           ":u='clip(val-10,minval,maxval)':v='clip(val+9,minval,maxval)'"),
                ("vignette", "PI/5")]
    elif look == "warm":
        out.append(("lutyuv", "u='clip(val-7,minval,maxval)':v='clip(val+9,minval,maxval)'"))
    elif look == "cool":
        out.append(("lutyuv", "u='clip(val+9,minval,maxval)':v='clip(val-6,minval,maxval)'"))
    elif look == "vivid":
        out += [("hue", "s=1.35"), ("lutyuv", "y='clip((val-128)*1.08+128,minval,maxval)'")]
    b = max(0.3, min(2.0, float(plan.brightness or 1.0)))
    c = max(0.3, min(2.0, float(plan.contrast or 1.0)))
    if abs(b - 1) > 1e-3 or abs(c - 1) > 1e-3:
        out.append(("lutyuv", f"y='clip(((val*{b:.3f})-128)*{c:.3f}+128,minval,maxval)'"))
    s = plan.saturation if plan.saturation is not None else 1.0
    if abs(float(s) - 1) > 1e-3:
        out.append(("hue", f"s={max(0.0, min(2.5, float(s))):.3f}"))
    return out


class _Graph:
    """One FFmpeg filter graph: frames in, fitted and coloured frames out."""

    def __init__(self, src_kwargs: dict, size: tuple[int, int], fit: str, turn: int,
                 looks: list[tuple[str, str]], out_format: str, crop_at: Optional[tuple] = None):
        import av

        W, H = size
        g = av.filter.Graph()
        node = g.add_buffer(**src_kwargs)
        self._src = node

        def chain(start, steps):
            cur = start
            for name, arg in steps:
                nxt = g.add(name, arg) if arg is not None else g.add(name)
                cur.link_to(nxt)
                cur = nxt
            return cur

        upright = {90: [("transpose", "clock")], 270: [("transpose", "cclock")],
                   180: [("hflip", None), ("vflip", None)]}.get(turn, [])
        node = chain(node, upright)
        cover = [("scale", f"{W}:{H}:force_original_aspect_ratio=increase:flags=bilinear"),
                 ("crop", f"{W}:{H}" + (f":{crop_at[0]}:{crop_at[1]}" if crop_at else ""))]
        contain = [("scale", f"{W}:{H}:force_original_aspect_ratio=decrease:flags=bilinear")]
        if fit == "blur":
            split = g.add("split")
            node.link_to(split)
            back = chain_from(g, split, 0, [
                ("scale", f"{max(2, W // 8)}:{max(2, H // 8)}:force_original_aspect_ratio=increase"),
                ("crop", f"{max(2, W // 8)}:{max(2, H // 8)}"), ("gblur", "sigma=4"),
                ("scale", f"{W}:{H}"), ("lutyuv", "y='val*0.6'")])
            front = chain_from(g, split, 1, contain)
            over = g.add("overlay", "(W-w)/2:(H-h)/2")
            back.link_to(over, 0, 0)
            front.link_to(over, 0, 1)
            node = over
        elif fit == "pad":
            node = chain(node, contain + [("pad", f"{W}:{H}:(ow-iw)/2:(oh-ih)/2:black")])
        elif fit == "none":
            pass
        else:
            node = chain(node, cover)
        node = chain(node, [("setsar", "1")] + looks + [("format", out_format)])
        sink = g.add("buffersink")
        node.link_to(sink)
        g.configure()
        # The graph owns the filter contexts: without this reference it was collected
        # and the next push into its source crashed (access violation).
        self._graph = g
        self._sink = sink

    def run(self, frame):
        import av

        self._src.push(frame)
        out = []
        while True:
            try:
                out.append(self._sink.pull())
            except (av.BlockingIOError, av.EOFError):
                return out
            except Exception:  # noqa: BLE001 - EAGAIN spelled differently on some builds
                return out


def chain_from(g, start, out_pad: int, steps):
    cur = None
    for i, (name, arg) in enumerate(steps):
        nxt = g.add(name, arg) if arg is not None else g.add(name)
        if i == 0:
            start.link_to(nxt, out_pad, 0)
        else:
            cur.link_to(nxt)
        cur = nxt
    return cur


# ── Pillow pictures (text, photos) ──────────────────────────────────────────

@lru_cache(maxsize=16)
def _font(size: int):
    from PIL import ImageFont

    for candidate in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def crop_window(info: dict, size: tuple[int, int], focus: Optional[tuple]) -> tuple[int, int, float, float]:
    """(x, y, scaled width, scaled height) of a cover-crop that keeps `focus` (the
    face, as fractions of the source picture) in the middle of the frame where the
    picture allows - a landscape talk cut to 9:16 keeps the speaker, not the middle."""
    W, H = size
    sw0, sh0 = max(1, int(info.get("width") or W)), max(1, int(info.get("height") or H))
    scale = max(W / sw0, H / sh0)
    sw, sh = sw0 * scale, sh0 * scale
    fx_, fy_ = focus if focus else (0.5, 0.5)
    x = int(min(max(fx_ * sw - W / 2, 0), sw - W)) // 2 * 2
    y = int(min(max(fy_ * sh - H / 2, 0), sh - H)) // 2 * 2
    return max(0, x), max(0, y), sw, sh


def to_film(box_or_point, info: dict, size: tuple[int, int], focus: Optional[tuple]):
    """A point (x, y) or box (x, y, w, h) in source fractions, as the cropped film shows it."""
    x0, y0, sw, sh = crop_window(info, size, focus)
    W, H = size
    if len(box_or_point) == 2:
        x, y = box_or_point
        return ((x * sw - x0) / W, (y * sh - y0) / H)
    x, y, w, h = box_or_point
    return ((x * sw - x0) / W, (y * sh - y0) / H, w * sw / W, h * sh / H)


def _cover_box(src_w: int, src_h: int, size: tuple[int, int], zoom: float = 1.0,
               pan: float = 0.0) -> tuple[float, float, float, float]:
    """(left, top, width, height) of the part of a src_w x src_h picture that fills
    `size`, zoomed about the centre; `pan` (-1..1) slides the view across whatever the
    picture has to spare sideways (or up and down)."""
    w, h = size
    scale = max(w / src_w, h / src_h) * zoom
    cw, ch = w / scale, h / scale
    left, top = (src_w - cw) / 2, (src_h - ch) / 2
    if pan:
        if src_w - cw >= src_h - ch:
            left += pan * (src_w - cw) / 2
        else:
            top += pan * (src_h - ch) / 2
    return left, top, cw, ch


def _cover(img, size: tuple[int, int], zoom: float = 1.0, pan: float = 0.0):
    """Fill `size` from the picture's centre, zoomed and panned (see _cover_box)."""
    from PIL import Image

    left, top, cw, ch = _cover_box(img.width, img.height, size, zoom, pan)
    return img.resize(size, Image.BILINEAR, box=(left, top, left + cw, top + ch))


def _contain(img, size: tuple[int, int], blur: bool):
    from PIL import Image, ImageFilter

    w, h = size
    scale = min(w / img.width, h / img.height)
    inner = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))),
                       Image.BILINEAR)
    if blur:
        small = _cover(img, (max(2, w // 8), max(2, h // 8)))
        canvas = small.filter(ImageFilter.GaussianBlur(3)).resize((w, h), Image.BILINEAR)
        canvas = Image.eval(canvas, lambda v: int(v * 0.6))
    else:
        canvas = Image.new("RGB", (w, h), (0, 0, 0))
    canvas.paste(inner, ((w - inner.width) // 2, (h - inner.height) // 2))
    return canvas


_NO_LINE_START = set("，。！？、；：」』）,.!?;:)")


_BREAK_AFTER_MARK = "：:，,、；;—！!？?"


# A word of a language written with spaces (English, Korean, Vietnamese…): never cut.
# 「They said they'd bu｜y a house together.」 came out of the character-by-character
# breaker that suits Chinese (translated subtitles, 2026-10-20).
_SPACED_WORD = re.compile(r"[^\s　-ヿ㐀-鿿豈-﫿＀-￯]+\s*|\s+|.", re.S)


def _wrap(draw, text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in str(text).split("\n"):
        spaced = " " in paragraph.strip() and bool(re.search(r"[A-Za-z가-힯]", paragraph))
        units = _SPACED_WORD.findall(paragraph) if spaced else list(paragraph)
        greedy, line = [], ""
        for unit in units:
            # Punctuation never starts a line: 「…第二站是虱目魚粥」 left 「。」 alone below.
            if (_td.length(draw, (line + unit).rstrip(), font) > width and line.strip()
                    and unit[0] not in _NO_LINE_START):
                greedy.append(line.rstrip())
                line = unit.lstrip()
            else:
                line += unit
            while spaced and _td.length(draw, line.rstrip(), font) > width and len(line.strip()) > 1:
                # One word wider than the line (a long Thai or German word): cut it.
                cut = len(line)
                while cut > 1 and _td.length(draw, line[:cut], font) > width:
                    cut -= 1
                greedy.append(line[:cut])
                line = line[cut:]
        greedy.append(line.rstrip())
        lines += (_rebalance_words(draw, paragraph, greedy, font, width) if spaced
                  else _rebalance(draw, paragraph, greedy, font, width))
    return [ln for ln in lines if ln.strip()]


def _rebalance_words(draw, text: str, greedy: list[str], font, width: int) -> list[str]:
    """Two lines of a spaced language break at the space nearest the middle, so a
    last line of one word does not hang below a full one."""
    if len(greedy) != 2:
        return greedy
    text = text.strip()
    spaces = [i for i, ch in enumerate(text) if ch == " "]
    for i in sorted(spaces, key=lambda i: abs(i - len(text) / 2)):
        head, tail = text[:i].rstrip(), text[i + 1:].lstrip()
        if head and tail and _td.length(draw, head, font) <= width and _td.length(draw, tail, font) <= width:
            return [head, tail]
    return greedy


def _rebalance(draw, text: str, greedy: list[str], font, width: int) -> list[str]:
    """Greedy filling left one or two characters alone on the last line (「方法一：番茄
    工作／法」). Break where the text pauses (after 「：」 or a comma) when the halves fit,
    else share the characters evenly between the same number of lines."""
    if len(greedy) == 2:
        # Two lines break where the sentence pauses, the pause nearest the middle:
        # 「大獎連環抽，精彩尖叫不／間斷」 cut a word that 「大獎連環抽，／精彩尖叫不間斷」 keeps.
        pauses = [i for i, ch in enumerate(text[:-1]) if ch in _BREAK_AFTER_MARK]
        for i in sorted(pauses, key=lambda i: abs((i + 1) - len(text) / 2)):
            head, tail = text[:i + 1], text[i + 1:].lstrip()
            if tail and _td.length(draw, head, font) <= width and _td.length(draw, tail, font) <= width:
                return [head, tail]
    if len(greedy) < 2 or len(greedy[-1]) > max(2, len(greedy[-2]) // 3):
        return greedy
    n = len(greedy)
    per = -(-len(text) // n)
    even = [text[k:k + per] for k in range(0, len(text), per)]
    if all(_td.length(draw, ln, font) <= width for ln in even) and not any(
            ln[0] in _NO_LINE_START for ln in even[1:] if ln):
        return even
    return greedy


def _rgb(color: str) -> tuple[int, int, int]:
    text = str(color or "white").strip().lower()
    if text in _COLORS:
        return _COLORS[text]
    if text.startswith("#") and len(text) == 7:
        try:
            return tuple(int(text[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]
        except ValueError:
            pass
    return _COLORS["white"]


@lru_cache(maxsize=32)
def _text_layer(text: str, width: int, height: int, position: str, size: str,
                color: str, box: bool, mark: Optional[tuple] = None, reveal: Optional[int] = None,
                scale: float = 1.0, mark_color: str = "yellow", font_name: str = "", style: str = "",
                accent: str = "", align: str = "center", mark_box: bool = False, mark_look: str = "",
                lift: tuple = (), shine: int = -1):
    """(RGBA array, ink box, yuv layer): the text drawn once; every frame it covers reuses it.

    `mark` = (a, b) colours characters a..b (the word being said, karaoke style);
    `reveal` draws only the first n characters on the full text's layout, so a
    typewriter title does not slide sideways as it grows; `scale` sizes the text
    for a zoom-in title. `font_name` is a typeface role (app/media/design.py),
    `style` how the words stand off the picture (box / outline / shadow / accent /
    underline / plain), `accent` the colour of an accent block or underline, `align`
    left / center / right. Drawn in time order, so a small cache is enough."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter

    from app.media import design

    # One span (karaoke: the word being said) or several (keywords picked out).
    spans = () if not mark else ((mark,) if isinstance(mark[0], int) else tuple(mark))
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    full = max(18, int(min(width, height) * _SIZES.get(size, _SIZES["medium"])))
    if size == "hook":
        # A hook is one line: as big as it can be while it still fits across (a title
        # wrapped to 「…秘／訣」 left one character alone on the second line).
        measure = design.font(font_name, full) if font_name else _font(full)
        probe = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
        if "\n" in text:
            # Lines given (the writer of the title marked where it breaks): as big as
            # the longer one allows.
            widest = max(_td.length(probe, ln, measure) for ln in text.split("\n"))
            full = min(int(full * 1.25), max(18, int(full * width * 0.84 / max(1.0, widest))))
        else:
            wide = _td.length(probe, text, measure)
            if wide > width * 0.84:
                one_line = max(18, int(full * width * 0.84 / wide))
                # Eight characters or more squeezed onto one line come out small; on two
                # lines they can be ~1.6x the size (81 of 100 high-view Shorts put BIG
                # words up in the first three seconds).
                cut = _title_break(text) if len(text) >= 8 else 0
                if cut:
                    lines2 = (text[:cut], text[cut:])
                    widest = max(_td.length(probe, ln, measure) for ln in lines2)
                    two_lines = int(full * width * 0.84 / max(1.0, widest))
                    if two_lines > one_line * 1.3:
                        text = "\n".join(lines2)
                        full = min(int(full * 1.25), two_lines)
                    else:
                        full = one_line
                else:
                    full = one_line
    elif "\n" not in text and len(text) <= 18 and position in ("lower", "bottom", "upper", "center", "chest"):
        # A short subtitle reads best on one line: a little smaller beats a break inside
        # a word (「木頭人娃娃笑／得像個小孩子」), down to three quarters of the size.
        measure = design.font(font_name, full) if font_name else _font(full)
        probe = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
        wide = _td.length(probe, text, measure)
        if width * 0.86 < wide <= width * 0.86 / 0.74:
            full = max(18, int(full * width * 0.86 / wide))
    px = max(10, int(full * max(0.2, scale)))
    font = design.font(font_name, px) if font_name else _font(px)
    side = int(width * 0.07)
    lines = _wrap(draw, text, font, int(width * 0.86))
    gap = int(px * 0.25)
    block = len(lines) * px + max(0, len(lines) - 1) * gap
    margin = int(height * 0.08)
    full_block = len(lines) * full + max(0, len(lines) - 1) * int(full * 0.25)
    # A scaled title keeps its centre where the full-size one sits. 「lower」 is where
    # short-video subtitles sit: above the bottom ~15% the platform's own buttons cover.
    y = {"top": margin + (full_block - block) // 2, "center": (height - block) // 2,
         "upper": int(height * 0.28) - block // 2, "lower": int(height * 0.70) - block // 2,
         "chest": int(height * 0.55) - block // 2}.get(
        position, height - margin - (full_block + block) // 2)
    look = style if style in design.TEXT_STYLES else ("box" if box else "outline")
    tone = _rgb(accent) if accent else _rgb("yellow")
    fill = _rgb(color) + (255,)
    if look == "accent" and str(color or "white").lower() in ("", "white", "auto", "白"):
        fill = design.contrast_on(tone) + (255,)
    card = bool(mark_box and spans and mark_look == "card")
    if card:
        # Over a busy picture the words sit on a light card: dark words, the one being
        # said in the accent colour (darkened when the colour is too light to read).
        look, fill = "card", (28, 28, 30, 255)
        if sum(tone) / 3 > 150:
            tone = tuple(int(c * 0.55) for c in tone)
    hot = _rgb(mark_color) + (255,)
    dark_words = sum(fill[:3]) / 3 < 110
    stroke = max(2, px // 12) if look == "outline" else 0
    stroke_fill = (255, 255, 255, 255) if dark_words else (0, 0, 0, 255)
    widths = [_td.length(draw, ln, font) for ln in lines]

    def x_of(w: float) -> float:
        if align == "left":
            return side
        if align == "right":
            return width - side - w
        return (width - w) / 2

    if lines and look in ("box", "accent", "card"):
        widest = max(widths)
        pad = int(px * 0.45)
        x0 = x_of(widest)
        bg = {"box": (0, 0, 0, 150), "card": (250, 250, 246, 238)}.get(look, tone + (235,))
        draw.rounded_rectangle((x0 - pad, y - pad * 0.7, x0 + widest + pad, y + block + pad * 0.9),
                               radius=pad if look == "box" else max(4, pad // 3), fill=bg)
    if lines and look in ("shadow", "underline"):
        ghost = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        gd = ImageDraw.Draw(ghost)
        off = max(2, px // 18)
        yy = y
        for ln, w in zip(lines, widths):
            _td.draw_text(gd, (x_of(w) + off, yy + off), ln, font,
                          fill=(255, 255, 255, 170) if dark_words else (0, 0, 0, 190), skip_emoji=True)
            yy += px + gap
        ghost = ghost.filter(ImageFilter.GaussianBlur(max(2, px // 10)))
        img.alpha_composite(ghost)
        draw = ImageDraw.Draw(img)
    if lines and look == "underline":
        yy = y
        bar = max(3, px // 9)
        for w in widths:
            x0 = x_of(w)
            draw.rectangle((x0, yy + px + bar // 2, x0 + w, yy + px + bar // 2 + bar), fill=tone + (255,))
            yy += px + gap
    if mark_box and spans:
        # The word being said sits on a block of the accent colour (and turns dark or
        # light to read on it) - the active-word box of high-view short videos.
        index = 0
        yy = y
        pad = max(3, px // 7)
        for line, w in zip(lines, widths):
            x0 = x_of(w)
            run_at = None
            for i, ch in enumerate(list(line) + [None]):
                lit = ch is not None and any(a <= index + i < b for a, b in spans)
                if lit and run_at is None:
                    run_at = i
                elif not lit and run_at is not None:
                    # One block per run of lit characters, on the glyphs' real ink.
                    xs = x0 + _td.length(draw, line[:run_at], font)
                    l, t, r, b = _td.bbox(draw, (xs, yy), line[run_at:i], font)
                    if mark_look == "underline":
                        bar = max(4, px // 8)
                        draw.rounded_rectangle((l, b + pad + 2, r, b + pad + 2 + bar), radius=bar // 2,
                                               fill=tone + (255,))
                    elif mark_look not in ("color", "card"):
                        draw.rounded_rectangle((l - pad, t - pad, r + pad, b + pad), radius=pad,
                                               fill=tone + (255,))
                    run_at = None
            index += len(line)
            yy += px + gap
        hot = {"box": None, "": None, "underline": fill}.get(mark_look, tone + (255,)) or \
            design.contrast_on(tone) + (255,)
    if lines and look in text_fx.LOOKS:
        # The look is on the letters (outline, depth, glow, gradient), drawn on the
        # text's own band.
        top = max(0, int(y - px * 0.9))
        bottom = min(height, int(y + block + px * 1.4))
        if look in ("variety", "sticker", "extrude") and mark_look in ("", "color", "box"):
            hot = text_fx.pop_colour(tone) + (255,)
        fill = text_fx.body_fill(look, fill, tone)

        # `lift` raises single characters (in hundredths of the type size) while they
        # drop or wave in; the band leaves room above for them.
        if lift:
            top = max(0, top - int(px * max(0, -min(lift)) / 100))

        def paint(d, colour, stroke_w, stroke_c, dx=0, dy=0):
            yy, index = y - top + dy, 0
            for line, w in zip(lines, widths):
                x = x_of(w) + dx
                if not lift and (colour is not None or (not spans and reveal is None)):
                    shown = line if reveal is None else line[:max(0, reveal - index)]
                    _td.draw_text(d, (x, yy), shown, font, fill=colour or fill, stroke_width=stroke_w,
                                  stroke_fill=stroke_c, skip_emoji=colour is not None)
                else:
                    for i, ch in enumerate(line):
                        if reveal is not None and index + i >= reveal:
                            break
                        lit = any(a <= index + i < b for a, b in spans)
                        up = int(px * lift[index + i] / 100) if index + i < len(lift) else 0
                        _td.draw_text(d, (x, yy + up), ch, font, fill=colour or (hot if lit else fill),
                                      stroke_width=stroke_w if colour is not None else 0,
                                      stroke_fill=stroke_c, skip_emoji=colour is not None)
                        x += _td.length(d, ch, font)
                index += len(line)
                yy += px + gap

        img.alpha_composite(text_fx.compose(paint, (width, bottom - top), look, fill, hot, tone, px, shine),
                            (0, top))
        lines = []
    index = 0
    for line, w in zip(lines, widths):
        x = x_of(w)
        if mark is None and reveal is None:
            _td.draw_text(draw, (x, y), line, font, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill)
            index += len(line)
        else:
            # The skipped spaces between wrapped lines are not in `lines`; a short
            # caption rarely wraps, and a mark that drifts by one is still readable.
            for ch in line:
                if reveal is not None and index >= reveal:
                    break
                lit = any(a <= index < b for a, b in spans)
                _td.draw_text(draw, (x, y), ch, font, fill=hot if lit else fill,
                              stroke_width=stroke, stroke_fill=stroke_fill)
                x += _td.length(draw, ch, font)
                index += 1
        y += px + gap
    arr = np.asarray(img)
    ink = fx._ink_box(arr)
    return arr, ink, fx.yuv_layer(arr, ink)


@lru_cache(maxsize=4)
def _logo_layer(path: str, width: int, height: int, position: str, opacity: float):
    import numpy as np
    from PIL import Image

    logo = Image.open(path).convert("RGBA")
    target_w = max(24, int(width * 0.16))
    logo = logo.resize((target_w, max(1, int(logo.height * target_w / logo.width))), Image.LANCZOS)
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    m = int(min(width, height) * 0.04)
    x = m if "left" in position else width - logo.width - m
    y = m if "top" in position else height - logo.height - m
    layer.paste(logo, (x, y), logo)
    arr = np.asarray(layer).copy()
    arr[..., 3] = (arr[..., 3] * max(0.1, min(1.0, opacity))).astype("uint8")
    box = fx._ink_box(arr)
    return arr, box, fx.yuv_layer(arr, box)


def subtitle_lines(segments, max_chars: int = 16) -> list[tuple[float, float, str]]:
    """Speech segments as subtitles: short lines, no closing full stop.

    A recogniser hands back whole sentences (「第一站是牛肉湯，第二站是虱目魚粥。」);
    on screen that is two lines of small text for several seconds. Split at the
    pauses a sentence already marks, keep each piece to a line, and share the
    segment's time out by length.
    """
    import re

    out: list[tuple[float, float, str]] = []
    for start, end, text in segments or []:
        text = str(text or "").strip().replace(",", "，")
        if not text:
            continue
        pieces = [p for p in re.split(r"(?<=[，。！？；、!?;])", text) if p.strip()]
        lines, line = [], ""
        for piece in pieces:
            if line and len(line) + len(piece) > max_chars:
                lines.append(line)
                line = piece
            else:
                line += piece
        if line:
            lines.append(line)
        total = sum(len(ln) for ln in lines) or 1
        t = float(start)
        for ln in lines:
            span = (float(end) - float(start)) * len(ln) / total
            shown = ln.strip().rstrip("。.，,、；;")
            if shown:
                out.append((round(t, 2), round(t + span, 2), shown))
            t += span
    return out


# ── sound ───────────────────────────────────────────────────────────────────

def _drain(sink) -> list:
    import av

    got = []
    while True:
        try:
            frame = sink.pull()
            pcm = frame.to_ndarray()
            # The sink hands back PACKED stereo (one row, L R L R ...); every caller takes
            # planar (2, n). Read as one channel, a sped-up voice ran twice as long an
            # octave down (dubbing, sped clips, fitted narration; found 2026-10-27).
            if not frame.format.is_planar and len(frame.layout.channels) > 1:
                pcm = pcm.reshape(-1, len(frame.layout.channels)).T
            got.append(pcm)
        except (av.BlockingIOError, av.EOFError):
            return got
        except Exception:  # noqa: BLE001 - PyAV raises its own EAGAIN on some builds
            return got


class _Tempo:
    """Streaming speed change without the chipmunk voice (atempo chain)."""

    def __init__(self, speed: float, rate: int = SAMPLE_RATE):
        import av

        self.speed = speed
        self.rate = rate
        self.pos = 0
        self._graph = None
        if abs(speed - 1.0) < 1e-3:
            return
        g = av.filter.Graph()
        src = g.add_abuffer(format="fltp", sample_rate=rate, layout="stereo",
                            time_base=Fraction(1, rate))
        chain, rest = [], speed
        while rest > 2.0:
            chain.append(2.0)
            rest /= 2.0
        while rest < 0.5:
            chain.append(0.5)
            rest /= 0.5
        chain.append(rest)
        node = src
        for factor in chain:
            nxt = g.add("atempo", f"{factor:.6f}")
            node.link_to(nxt)
            node = nxt
        sink = g.add("abuffersink")
        node.link_to(sink)
        g.configure()
        self._graph, self._src, self._sink = g, src, sink

    def feed(self, pcm) -> list:
        import av
        import numpy as np

        if self._graph is None:
            return [pcm]
        frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(pcm), format="fltp", layout="stereo")
        frame.sample_rate = self.rate
        frame.pts = self.pos
        frame.time_base = Fraction(1, self.rate)
        self.pos += pcm.shape[1]
        self._src.push(frame)
        return _drain(self._sink)

    def close(self) -> list:
        if self._graph is None:
            return []
        self._src.push(None)
        return _drain(self._sink)


def _audio_chunks(path: Path, start: float = 0.0, end: Optional[float] = None,
                  speed: float = 1.0) -> Iterator:
    """The file's sound from start to end, stereo 48 kHz float32 chunks, at `speed`."""
    import av
    import numpy as np

    with av.open(str(path)) as box:
        stream = next((s for s in box.streams if s.type == "audio"), None)
        if stream is None:
            return
        if start > 1.0:
            try:
                # With a stream named, the offset is in THAT stream's time base, not
                # microseconds: a clip from 6 s sought to ~2 minutes and came out silent.
                box.seek(int((start - 0.5) / stream.time_base), stream=stream)
            except Exception:  # noqa: BLE001
                pass
        resampler = av.AudioResampler(format="fltp", layout="stereo", rate=SAMPLE_RATE)
        tempo = _Tempo(speed)
        a = int(max(0.0, start) * SAMPLE_RATE)
        b = int(end * SAMPLE_RATE) if end is not None else None
        pos = None

        def clipped(pcm, at):
            lo = max(a, at)
            hi = at + pcm.shape[1] if b is None else min(b, at + pcm.shape[1])
            return pcm[:, lo - at:hi - at] if hi > lo else None

        for frame in box.decode(stream):
            if pos is None:
                pos = int(round(float(frame.pts * stream.time_base) * SAMPLE_RATE)) if frame.pts else 0
            for out in resampler.resample(frame):
                pcm = out.to_ndarray().astype(np.float32)
                piece = clipped(pcm, pos)
                pos += pcm.shape[1]
                if piece is not None and piece.shape[1]:
                    yield from tempo.feed(piece)
            if b is not None and pos >= b:
                break
        yield from tempo.close()


def _ramp(n: int, up: bool):
    import numpy as np

    r = np.linspace(0.0, 1.0, max(1, n), dtype="float32")
    return r if up else r[::-1]


# ── planning: highlights and the beat ───────────────────────────────────────

def _expand_highlights(plan: Plan, infos: list[dict]) -> tuple[list[Clip], list[dict]]:
    """Replace each video by its best moments, sharing the asked length by duration.

    Picks stay inside each clip's own part of its file (they were taken from the whole
    file and shifted by the clip's start, landing outside it), and the moments the
    vision model saw (`plan.moments`) count. A cold-open hook (`plan.skip_until`) is
    kept as it is and its seconds come off the asked length."""
    from app.media import video_analysis

    target = float(plan.highlight_seconds or 0)
    lengths = [(c.end or i.get("duration") or 0) - c.start if not c.is_image else 0
               for c, i in zip(plan.clips, infos)]
    if plan.skip_until and plan.clips and not plan.clips[0].is_image:
        target = max(4.0, target - lengths[0] / float(plan.clips[0].speed or plan.speed or 1.0))
        lengths[0] = 0.0
    total = sum(lengths) or 1.0
    clips, out_infos = [], []
    for k, (clip, info, length) in enumerate(zip(plan.clips, infos, lengths)):
        if clip.is_image or length <= 0:
            clips.append(clip)
            out_infos.append(info)
            continue
        key = str(Path(str(clip.path)).resolve())
        seen = [(float(m["t"]), float(m.get("energy", 0))) for m in plan.moments or []
                if str(Path(str(m.get("path", ""))).resolve()) == key]
        share = max(2.0, target * length / total)
        for s, e, _score in video_analysis.highlights(clip.path, share, within=(clip.start, clip.end),
                                                      seen=tuple(seen)):
            clips.append(Clip(clip.path, start=s, end=e, speed=clip.speed))
            out_infos.append(info)
    return clips, out_infos


def pick_highlights(plan: Plan) -> int:
    """The highlights chosen BEFORE the rest of the dressing (the hook, the pace, the
    slow peak work on the chosen pieces, not on a 10-minute take that is cut later).
    Returns how many pieces were kept; the plan then carries no highlight length."""
    if not plan.highlight_seconds:
        return 0
    infos = [probe(c.path) for c in plan.clips]
    plan.clips, _infos = _expand_highlights(plan, infos)
    plan.highlight_seconds = None
    return len(plan.clips)


def _cut_on_beats(plan: Plan, clips: list[Clip], infos: list[dict]) -> tuple[list[Clip], list[dict], float]:
    """Pieces of the footage, each a whole number of beats long, starting on a beat."""
    from app.media import video_analysis

    found = video_analysis.beats(plan.music)
    period = float(found.get("period") or 0)
    if period <= 0 or not found["beats"]:
        raise VideoEditError("這首配樂抓不到清楚的節拍，沒辦法照拍子剪。可以換一首節奏明顯的。")
    per_cut = max(1, round(1.6 / period))
    cut = per_cut * period
    music_left = float(found["duration"]) - float(found["beats"][0])
    budget = min(music_left, float(plan.max_seconds or MAX_OUTPUT_SECONDS))
    pieces, piece_infos, used = [], [], 0.0
    for clip, info in zip(clips, infos):
        if used + cut > budget + 1e-6:
            break
        if clip.is_image:
            pieces.append(Clip(clip.path, seconds=cut))
            piece_infos.append(info)
            used += cut
            continue
        speed = float(clip.speed or plan.speed or 1.0)
        end = clip.end if clip.end is not None else (info.get("duration") or 0)
        t = clip.start
        while t + cut * speed <= end + 1e-6 and used + cut <= budget + 1e-6:
            pieces.append(Clip(clip.path, start=t, end=t + cut * speed, speed=clip.speed))
            piece_infos.append(info)
            t += cut * speed
            used += cut
    if not pieces:
        raise VideoEditError("影片太短，湊不滿一拍以上，沒辦法照拍子剪。")
    return pieces, piece_infos, float(found["beats"][0])


# ── the edit ────────────────────────────────────────────────────────────────

def _clip_speed(clip: Clip, plan: Plan) -> float:
    speed = float(clip.speed or plan.speed or 1.0)
    if not 0.25 <= speed <= 4.0:
        raise VideoEditError("速度只能在 0.25 到 4 倍之間。")
    return speed


def _clip_seconds(clip: Clip, info: dict) -> float:
    """Seconds of SOURCE the clip uses (before speed)."""
    if clip.is_image:
        return max(0.5, float(clip.seconds or IMAGE_SECONDS))
    duration = info.get("duration") or 0.0
    end = min(clip.end, duration) if clip.end is not None and duration else (clip.end or duration)
    length = (end or 0.0) - max(0.0, clip.start)
    if length <= 0:
        raise VideoEditError(f"「{clip.path.name}」從 {clip.start:g} 秒到 {end or 0:g} 秒之間沒有畫面"
                             f"（影片長 {duration:g} 秒）。")
    return length


def _video_frames(clip: Clip, info: dict, count: int, speed: float, fps: int,
                  size: tuple[int, int], plan: Plan) -> Iterator:
    """Exactly `count` frames for a video clip, fitted and coloured inside FFmpeg."""
    import av

    if count <= 0:
        return
    made = 0
    last = None
    looks = _look_filters(plan)
    steady = plan.steadied.get(str(clip.path)) if plan.steadied else None
    if steady is not None and not steady.active:
        steady = None                             # measured steady already: left exactly as it is
    with av.open(str(clip.path)) as box:
        video = next(s for s in box.streams if s.type == "video")
        video.thread_type = "AUTO"
        if clip.start > 1.0:
            try:
                box.seek(int((clip.start - 0.5) * 1_000_000))
            except Exception:  # noqa: BLE001 - decode from the start instead
                pass
        graph = None
        for frame in box.decode(video):
            if frame.pts is None:
                continue
            src_t = float(frame.pts * video.time_base)
            if src_t < clip.start - 0.5 / fps:
                continue
            wanted = 0
            while made + wanted < count and clip.start + (made + wanted) / fps * speed <= src_t + 0.5 / fps:
                wanted += 1
            if not wanted:
                continue
            if steady is not None:
                # Moved back onto the smooth path BEFORE it is fitted: in the source's own
                # pixels, where the shake was measured.
                frame = _steadied_frame(frame, steady.matrix(src_t))
            if graph is None:
                source = ({"template": video} if steady is None else
                          {"width": frame.width, "height": frame.height, "format": "yuv420p",
                           "time_base": video.time_base})
                graph = _Graph(source, size, plan.fit, info.get("turn", 0), looks, "yuv420p",
                               crop_window(info, size, plan.focus)[:2] if plan.fit == "crop" and plan.focus
                               else None)
            outs = graph.run(frame)
            if not outs:
                continue
            picture = outs[-1]
            last = picture
            for _ in range(wanted):
                yield picture
                made += 1
            if made >= count:
                return
    while last is not None and made < count:     # a short tail: hold the last frame
        yield last
        made += 1


def _steadied_frame(frame, matrix):
    """The decoded frame as yuv420p with the steadying move applied (stabilize.warp_yuv)."""
    import av

    from app.media import stabilize

    arr = frame.to_ndarray(format="yuv420p")
    stabilize.warp_yuv(arr, frame.height, matrix)
    out = av.VideoFrame.from_ndarray(arr, format="yuv420p")
    out.pts, out.time_base = frame.pts, frame.time_base
    return out


def _steady_plan(plan: "Plan", clips, infos, starts, n_frames: int) -> Optional[dict]:
    """Measure how each file a film uses shakes and keep the corrections on the plan.
    Returns what was measured (for the reply), or None when nothing could be read."""
    from app.agent import progress_bus
    from app.media import stabilize

    spans: dict = {}
    for k, (c, i) in enumerate(zip(clips, infos)):
        if c.is_image or starts[k] >= n_frames or (i.get("width") or 0) % 2 or (i.get("height") or 0) % 2:
            continue
        a = float(c.start or 0.0)
        spans.setdefault(str(c.path), []).append((a, a + _clip_seconds(c, i)))
    plan.steadied = {}
    files = []
    for n, (name, ranges) in enumerate(spans.items(), start=1):
        progress_bus.report(f"防手震：正在量第 {n}/{len(spans)} 支影片晃得多厲害")
        found = stabilize.for_file(Path(name), ranges)
        if found is None:
            continue
        plan.steadied[name] = found
        files.append(dict(found.report(), file=Path(name).name))
    if not files:
        return {"ok": False, "files": []}
    out = {"ok": True, "files": files, "zoom": max(f["zoom"] for f in files)}
    moved = [f for f in files if f["steadied"] and f["before"] and f["after"] is not None]
    frames = sum(f["frames"] for f in moved)
    if frames:
        # Read on the trial of each file (stabilize.for_file), weighted by how much of it is used.
        out["before"] = round(sum(f["before"] * f["frames"] for f in moved) / frames, 5)
        out["after"] = round(sum(f["after"] * f["frames"] for f in moved) / frames, 5)
    return out


def _quieten_noise(plan: "Plan", sound, clips, infos, speeds, starts, counts, fps: int, n_samples: int) -> dict:
    """Turn the steady noise down under each file's own sound, already on the film's
    clock in `sound`. One noise profile per source file (learnt from the whole
    recording: its pauses are where the room is heard alone, and a tightened cut has
    thrown most of them away); neighbouring pieces of one file are done as one run."""
    from app.agent import progress_bus
    from app.media import denoise

    runs: list = []                               # [path, first sample, one past the last]
    for k, (clip, info) in enumerate(zip(clips, infos)):
        at = int(round(starts[k] / fps * SAMPLE_RATE))
        end = min(n_samples, at + int(round(counts[k] / fps * SAMPLE_RATE)))
        if clip.is_image or not info.get("has_audio") or at >= n_samples:
            continue
        if runs and runs[-1][0] == str(clip.path) and at - runs[-1][2] <= SAMPLE_RATE // 4:
            runs[-1][2] = max(runs[-1][2], end)
        else:
            runs.append([str(clip.path), at, end])
    profiles: dict = {}
    done, skipped, weight = [], {}, 0
    for name, at, end in runs:
        if name not in profiles:
            progress_bus.report("降噪：正在聽這段錄音的底噪")
            profiles[name] = denoise.profile_from(_audio_chunks(Path(name)), SAMPLE_RATE)
        prof = profiles[name]
        if prof is None or not prof.usable:
            skipped[Path(name).name] = prof.reason if prof is not None else "too_short"
            continue
        got = denoise.apply(sound, at, end, prof, SAMPLE_RATE, strong=plan.denoise == "strong",
                            level=float(plan.original_volume or 1.0))
        if got:
            done.append((got, end - at))
            weight += end - at
    out = {"ok": bool(done), "skipped": skipped, "strong": plan.denoise == "strong"}
    if done:
        for key in ("floor_before_db", "floor_after_db", "reduced_db", "voice_change_db"):
            out[key] = round(sum(g[key] * n for g, n in done) / weight, 1)
    return out


def _graded_still(picture, looks: list[tuple[str, str]], fps: int):
    """The picture with the colour look applied once, or None to grade frame by frame."""
    try:
        import av
        import numpy as np
        from PIL import Image

        w, h = picture.size
        graph = _Graph({"width": w, "height": h, "format": "rgb24",
                        "time_base": Fraction(1, fps)}, (w, h), "none", 0, looks, "rgb24")
        frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(np.asarray(picture)), format="rgb24")
        frame.pts = 0
        outs = graph.run(frame)
        if not outs:
            return None
        return Image.fromarray(outs[-1].to_ndarray(format="rgb24"))
    except Exception:  # noqa: BLE001 - the per-frame grade still works
        return None


def _photo_frames(clip: Clip, count: int, fps: int, size: tuple[int, int], plan: Plan) -> Iterator:
    import av
    import numpy as np
    from PIL import Image, ImageOps

    with Image.open(clip.path) as still:
        try:
            still = ImageOps.exif_transpose(still)
        except Exception:  # noqa: BLE001
            pass
        picture = still.convert("RGB")
    looks = _look_filters(plan)
    # Never work on more pixels than are seen: a 12-megapixel phone photo is shrunk once
    # to the frame plus the camera move's margin (graded, warped and covered from there).
    need = max(size[0] / max(1, picture.width), size[1] / max(1, picture.height)) * 1.12 * 1.05
    if need < 1.0:
        picture = picture.resize((max(2, round(picture.width * need)), max(2, round(picture.height * need))),
                                 Image.LANCZOS, reducing_gap=2.0)
    if looks and not any(name == "vignette" for name, _arg in looks):
        # A colour look does not depend on where a pixel sits, so a still is graded once
        # instead of every frame: the light grade every film gets sent all 3,600 frames
        # of a 40-photo film through a filter graph (RGB in, yuv out) - a third of its
        # render, measured 2026-11-02 after another computer took 8 minutes for one.
        graded = _graded_still(picture, looks, fps)
        if graded is not None:
            picture, looks = graded, []
    graph = None
    if looks:
        graph = _Graph({"width": size[0], "height": size[1], "format": "rgb24",
                        "time_base": Fraction(1, fps)}, size, "none", 0, looks, "yuv420p")

    cv2 = fx._cv2()

    def finish(img):
        arr = np.ascontiguousarray(np.asarray(img))
        if graph is None and cv2 is not None:
            # Straight to the encoder's own form: swscale from RGB took ~10 ms a frame
            # at 1080x1920, this ~1 ms (same BT.601 numbers; measured equal on Y).
            return av.VideoFrame.from_ndarray(cv2.cvtColor(arr, cv2.COLOR_RGB2YUV_I420), format="yuv420p")
        frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
        if graph is not None:
            frame.pts = 0
            outs = graph.run(frame)
            if outs:
                return outs[-1]
        return frame.reformat(format="yuv420p")

    motion = clip.motion if clip.motion in PHOTO_MOTIONS else ("in" if plan.photo_motion else "")
    moving = bool(motion) and motion != "none" and plan.fit == "crop"
    steady = None if moving else finish(_contain(picture, size, plan.fit == "blur")
                                        if plan.fit in ("pad", "blur") else _cover(picture, size))

    # No faster than the eye follows calmly: 12% in or a full pan over 4 s or more, a
    # shorter shot moves less (a 2.5 s shot pushed 12% in read as a lurch).
    reach = min(1.0, count / max(1, fps) / 4.0)
    amount = 0.12 * reach

    def pose(i: int) -> tuple[float, float]:
        f = i / max(1, count - 1)
        f = f * f * (3 - 2 * f) if motion in ("left", "right") else f
        if motion == "out":
            return 1.0 + amount - amount * f, 0.0
        if motion in ("left", "right"):
            return 1.1, (0.7 - 1.4 * f) * reach * (1 if motion == "right" else -1)
        return 1.0 + amount * f, 0.0

    src = None
    if moving and cv2 is not None:
        # The camera move is one affine warp per frame from a picture shrunk ONCE to
        # about the size it is seen at (a 4000-pixel photo warped straight down
        # shimmers); Pillow resized the full picture every frame (~18 ms of ~45).
        src = np.asarray(picture)
        fit = max(size[0] / src.shape[1], size[1] / src.shape[0]) * 1.12 * 1.05
        if fit < 1.0:
            src = cv2.resize(src, (max(2, round(src.shape[1] * fit)), max(2, round(src.shape[0] * fit))),
                             interpolation=cv2.INTER_AREA)
    planes = None
    if src is not None and graph is None and size[0] % 2 == 0 and size[1] % 2 == 0:
        # The encoder's own planes made ONCE, each warped per frame (luma, then the
        # half-size chroma): no colour conversion per frame, and half the pixels moved.
        # Measured 8.5 -> 5.2 ms a frame at 1920x1440.
        eh, ew = src.shape[0] // 2 * 2, src.shape[1] // 2 * 2
        if eh >= 2 and ew >= 2:
            # Sliced by element, not by row: with a height of 4n+2 a chroma plane starts
            # in the middle of a row of OpenCV's I420 buffer (a 282-row picture failed
            # to reshape, and the whole film with it).
            flat = cv2.cvtColor(np.ascontiguousarray(src[:eh, :ew]), cv2.COLOR_RGB2YUV_I420).reshape(-1)
            luma, chroma = eh * ew, (eh // 2) * (ew // 2)
            planes = (flat[:luma].reshape(eh, ew),
                      np.ascontiguousarray(flat[luma:luma + chroma]).reshape(eh // 2, ew // 2),
                      np.ascontiguousarray(flat[luma + chroma:luma + 2 * chroma]).reshape(eh // 2, ew // 2))
            src = src[:eh, :ew]
    W, H = size
    flags = cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP if cv2 is not None else 0
    for i in range(count):
        if not moving:
            yield steady
            continue
        zoom, pan = pose(i)
        if src is None:
            yield finish(_cover(picture, size, zoom, pan))
            continue
        left, top, cw, ch = _cover_box(src.shape[1], src.shape[0], size, zoom, pan)
        sx, sy = cw / size[0], ch / size[1]
        # Pixel centres map like Pillow's box resize: x_src = left + (x + 0.5) * sx - 0.5.
        bx, by = left + 0.5 * sx - 0.5, top + 0.5 * sy - 0.5
        m = np.float32([[sx, 0, bx], [0, sy, by]])
        if planes is not None:
            # A chroma sample sits at the middle of its 2x2 luma block (x = 2j + 0.5).
            mc = np.float32([[sx, 0, (0.5 * sx + bx - 0.5) / 2], [0, sy, (0.5 * sy + by - 0.5) / 2]])
            out = np.empty((H * 3 // 2, W), np.uint8)
            cv2.warpAffine(planes[0], m, size, dst=out[:H], flags=flags, borderMode=cv2.BORDER_REPLICATE)
            u = cv2.warpAffine(planes[1], mc, (W // 2, H // 2), flags=flags, borderMode=cv2.BORDER_REPLICATE)
            v = cv2.warpAffine(planes[2], mc, (W // 2, H // 2), flags=flags, borderMode=cv2.BORDER_REPLICATE)
            # (By element, as above: a film 4n+2 rows high has its chroma off the rows.)
            flat_out = out.reshape(-1)
            flat_out[W * H:W * H + u.size] = u.reshape(-1)
            flat_out[W * H + u.size:W * H + 2 * u.size] = v.reshape(-1)
            yield av.VideoFrame.from_ndarray(out, format="yuv420p")
            continue
        view = cv2.warpAffine(src, m, size, flags=flags, borderMode=cv2.BORDER_REPLICATE)
        yield finish(view)


def _clip_frames(clip: Clip, info: dict, count: int, speed: float, fps: int,
                 size: tuple[int, int], plan: Plan) -> Iterator:
    """The clip's frames: played, backwards, and its last frame held for `freeze`."""
    if clip.is_image:
        yield from _photo_frames(clip, count, fps, size, plan)
        return
    held = min(count - 1, int(round(max(0.0, clip.freeze) * fps)))
    body = count - max(0, held)
    last = None
    source = (_reversed_frames(clip, info, body, speed, fps, size, plan) if clip.reverse
              else _video_frames(clip, info, body, speed, fps, size, plan))
    for frame in source:
        last = frame
        yield frame
    for _ in range(max(0, held)):
        if last is None:
            return
        yield last


def _reversed_frames(clip: Clip, info: dict, count: int, speed: float, fps: int,
                     size: tuple[int, int], plan: Plan) -> Iterator:
    """The clip backwards, a second at a time from its end: one second of pictures in
    memory, never the whole clip."""
    step = max(1, fps)
    for a in range((max(0, count - 1) // step) * step, -1, -step):
        b = min(count, a + step)
        piece = Clip(clip.path, start=clip.start + a / fps * speed, end=None, speed=clip.speed)
        frames = list(_video_frames(piece, info, b - a, speed, fps, size, plan))
        while frames and len(frames) < b - a:
            frames.append(frames[-1])
        yield from reversed(frames)


def photo_lengths_with_laps(clips, lengths: list[float], transition,
                            transition_seconds: float) -> list[float]:
    """Each photo grows by half of every overlapping transition it shares, so the film
    runs the seconds the photos were given. Ten photos of 3 s joined by crossfades came out
    24.6 s instead of 30, and captions written on the 30 s clock slid onto the wrong rooms
    (0.1.81, stability check)."""
    out = list(lengths)
    for k in range(len(clips) - 1):
        if fx.transition_for(transition, k) not in fx.OVERLAP_TRANSITIONS:
            continue
        for j in (k, k + 1):
            if clips[j].is_image:
                out[j] += transition_seconds / 2
    return out


def layout(lengths: list[float], transition, transition_seconds: float,
           fps: int) -> tuple[list[int], list[tuple[str, int]], list[int], int]:
    """Where pieces of these film lengths (seconds) fall: frame counts, the transition
    and its overlap at each cut, each piece's first frame, and the film's frame count.
    Cumulative rounding: cuts land on the frame nearest their real time (beats stay on
    beat). Shared with whoever lays sound on the same clock (a narration track)."""
    bounds, t = [0], 0.0
    for length in lengths:
        t += length
        bounds.append(int(round(t * fps)))
    counts = [b - a for a, b in zip(bounds, bounds[1:])]
    overlaps = []
    for k in range(len(counts) - 1):
        kind = fx.transition_for(transition, k)
        lap = 0
        if kind in fx.OVERLAP_TRANSITIONS:
            lap = min(int(round(transition_seconds * fps)), counts[k] // 2, counts[k + 1] // 2)
        overlaps.append((kind, max(0, lap)))
    starts, cursor = [], 0
    for k, count in enumerate(counts):
        starts.append(cursor)
        cursor += count - (overlaps[k][1] if k < len(overlaps) else 0)
    return counts, overlaps, starts, cursor


_CELEBRATION = set("🎉🎊🍻🎁🥳🧧🏆🎂🥂")


# What can land on a moment, by the film's energy. Each is (main, companion or "").
_ACCENTS = {
    "lively": (("zoom_punch", ""), ("zoom_slow", ""), ("zoom_punch", "")),
    "calm": (("zoom_slow", ""),),
}
_CALM_MOODS = ("calm", "warm", "emotional", "lofi", "tender", "relaxing", "romantic")


def _film_seed(plan: "Plan", out_path) -> int:
    from app.media import design

    return design.seed(Path(str(out_path)).name, plan.title, plan.look, plan.mood,
                       *[Path(str(c.path)).name for c in plan.clips])


def _accent_moments(found: list, focus, seed: int = 0, mood: str = "") -> list:
    """Effects for the moments an emoji would have marked: a celebration gets a
    confetti burst (twice at most); the others take turns through a pool in this film's
    own order, never the same move twice running - one fixed pair on every moment of
    every film is what made two films look the same."""
    pool = list(_ACCENTS["calm" if mood in _CALM_MOODS else "lively"])
    start = seed % len(pool)
    pool = pool[start:] + pool[:start]
    out, confetti, last = [], 0, ""
    sparkle_at = (float(focus[0]), max(0.12, float(focus[1]) - 0.18)) if focus else (0.5, 0.3)
    n = 0
    for b in found:
        t = float(b["start"])
        if any(ch in _CELEBRATION for ch in str(b.get("emoji") or "")) and confetti < 0:
            out.append(fx.Effect("confetti", t))
            confetti += 1
            last = "confetti"
            continue
        main, extra = pool[n % len(pool)]
        if main == last:
            n += 1
            main, extra = pool[n % len(pool)]
        n += 1
        for kind in (main, extra):
            if not kind:
                continue
            if kind == "sparkle":
                out.append(fx.Effect("sparkle", t, focus=sparkle_at))
            elif kind in ("zoom_punch", "zoom_slow"):
                out.append(fx.Effect(kind, t, t + (1.0 if kind == "zoom_punch" else 2.0),
                                     strength=0.8, focus=focus))
            elif kind == "rgb_split":
                out.append(fx.Effect("rgb_split", t, t + 0.3))
            elif kind == "shake":
                out.append(fx.Effect("shake", t, t + 0.45, strength=0.6))
            else:
                out.append(fx.Effect(kind, t))
        last = main
    return out


# Caption entrances, by energy; each line takes the next in this film's own order.
_CAPTION_MOVES = {
    "lively": ("stagger", "pop", "wave", "", "stagger", "pop"),
    "calm": ("wave", "fade", "", "wave"),
}


def _dress_lines(captions: list, seed: int, mood: str, accent: str, look: str, glyph: str = "",
                 key_glyph: str = "") -> None:
    """The lines the model wrote: each comes in its own way (not one pop for all),
    its key words and numbers are picked out in the accent colour, and with a `glyph`
    look chosen for the film the letters carry it instead of a box behind them."""
    from app.media import footage_read

    moves = list(_CAPTION_MOVES["calm" if mood in _CALM_MOODS else "lively"])
    start = seed % len(moves)
    moves = moves[start:] + moves[:start]
    looks = ("color", "underline")
    for i, c in enumerate(captions):
        if glyph and c.style in ("", "box", "accent", "outline", "plain"):
            c.style, c.box = glyph, False
        if len(c.text) <= 6 and c.size in ("medium", "large"):
            c.size = "huge"                          # a short beat reads big
        if not c.anim or c.anim == "pop":
            c.anim = moves[i % len(moves)]
            if c.anim == "fade":
                c.anim, c.fade = "", True
            if footage_read.key_spans(c.text) and mood not in _CALM_MOODS:
                # The line with a number or a stress word: one size up, the heavier look,
                # dropping in letter by letter and gleaming once it lands.
                c.anim, c.shine = "stagger", True
                c.size = {"small": "medium", "medium": "large", "large": "huge"}.get(c.size, c.size)
                if key_glyph and key_glyph != glyph:
                    c.style = key_glyph
        if c.mark is None:
            spans = footage_read.key_spans(c.text)
            if spans:
                c.mark = spans if len(spans) > 1 else spans[0]
                c.mark_box = True
                c.mark_look = ("color" if glyph and look in ("", "box", "card") else look) or \
                    looks[(seed // 7 + i) % len(looks)]
                c.accent = c.accent or accent


def _title_break(text: str) -> int:
    """Where a two-line title breaks: between words (Windows' word breaker), as near
    the middle as it can be, and not beside a one-character word - the breaker splits
    木頭|人, and a break there read 「…木頭／人娃娃…」, an even split 「…尾／牙…」. A title
    whose writer marked the break needs none of this (see `title_lines`). 0: none."""
    from app.media import zh_words

    edges = sorted({0, len(text)} | set(zh_words.boundaries(text) or ()))
    best, best_cost = 0, 1e9
    for i, c in enumerate(edges[1:-1], start=1):
        # Both neighbours real words (two characters or more) and neither line under a
        # third of the title; otherwise the title stays on one line, smaller but whole.
        if c - edges[i - 1] < 2 or edges[i + 1] - c < 2 or min(c, len(text) - c) < len(text) / 3:
            continue
        cost = abs(c - len(text) / 2)
        if cost < best_cost:
            best, best_cost = c, cost
    return best


def title_lines(text: str) -> tuple[str, int]:
    """(the title without a break mark, where it breaks or 0): a writer may mark the
    break of a two-line title with 「／」 or 「/」."""
    for mark in ("／", "/"):
        if mark in text:
            head, _sep, tail = text.partition(mark)
            head, tail = head.strip(), tail.replace(mark, "").strip()
            if head and tail:
                return head + tail, len(head)
    return text, 0


def _in_beats(captions: list) -> list:
    """[(caption, [beat, beat])]: a line of 8+ characters shown as two beats, split
    between whole words - about six characters on screen at a time, like the 100
    high-view Shorts (median 6), at a size that reads instead of a long line shrunk."""
    out = []
    for c in captions:
        # Where the writer marked it with 「／」 (Windows' word breaker splits many lines
        # into single characters and found no break in 「綠衣參賽者全部看傻」, which then
        # stayed one small line beside big short ones).
        text, cut = _beat_mark(c.text)
        if cut:
            c.text = text
            if c.end is None or c.end - c.start < 1.2 or "\n" in text:
                continue
        else:
            if len(text) < 8 or "\n" in text or c.end is None or c.end - c.start < 1.6:
                continue
            cut = _title_break(text)
        if not cut:
            continue
        mid = round(c.start + (c.end - c.start) * cut / len(text), 3)
        first = Caption(**{**c.__dict__, "text": text[:cut], "end": mid, "mark": None})
        second = Caption(**{**c.__dict__, "text": text[cut:], "start": mid, "mark": None})
        out.append((c, [first, second]))
    return out


def _reading_time(text: str) -> float:
    """Seconds a line needs on screen to be read: about 0.17 s a character, 1.2 s at least."""
    return max(1.2, 0.17 * len(str(text or "").replace("／", "")))


def _beat_mark(text: str) -> tuple[str, int]:
    """(the line without its beat mark, where it splits or 0). Only the full-width 「／」
    counts: a half-width slash in a line is content (「1/2 杯」)."""
    if "／" not in text:
        return text, 0
    head, _sep, tail = text.partition("／")
    head, tail = head.strip(), tail.replace("／", "").strip()
    return (head + tail, len(head)) if head and tail else ((head + tail) or text.replace("／", ""), 0)


def _without_break_marks(captions: list) -> None:
    """A writer's 「／」 marks where a line splits into two beats; it is never drawn,
    on a line too short to split or in an edit that does not split lines at all."""
    for c in captions:
        if "／" in c.text:
            c.text = _beat_mark(c.text)[0]


def _one_text_at_a_time(captions: list, title_until: float, total: float) -> None:
    """A line appears only once the text before it is fully gone. Owner, 2026-10-11:
    「第一個文字沒有完全消失，就會又出現下一段文字」 - the first line dropped in while the
    hook title was still fading out (2.7-3.0 s), and a line moved onto a beat could
    start under the one before it. Lines written for the film (not the words heard,
    which stay on the speaker's clock) start after the title, and each ends before
    the next begins."""
    for c in captions:
        if title_until and c.start < title_until:
            c.start = round(title_until + 0.05, 3)
    captions.sort(key=lambda c: c.start)
    for prev, nxt in zip(captions, captions[1:]):
        end = prev.end if prev.end is not None else total
        if end > nxt.start - 0.05:
            prev.end = round(max(prev.start, nxt.start - 0.05), 3)


def _film_peak(plan: "Plan", on_film, total: float) -> float:
    """The film time of its liveliest moment: the strongest moment the footage was seen
    to have, else about two thirds in (where a short usually peaks)."""
    best, at = -1.0, total * 0.68
    for m in plan.moments or []:
        for t in on_film(m["path"], m["t"])[:1]:
            if float(m.get("energy", 0)) > best:
                best, at = float(m.get("energy", 0)), t
    return max(0.0, min(total, at))


def _music_high_point_on(plan: "Plan", film_peak: float, total: float) -> None:
    """The music's high point lands on the liveliest shot. Our own track is made again
    for this film's length with its climax there; someone's own music is started at
    the place that puts its loudest stretch there (when it is long enough)."""
    import numpy as np

    if plan.music_made:
        from app.media import music_gen

        try:
            mix, _info = music_gen.generate(str(plan.music_made.get("mood") or plan.mood or "cheerful"),
                                            total + 2.0, bpm=plan.music_made.get("bpm"),
                                            peak_at=film_peak)
            music_gen.write_wav(mix, plan.music)
            plan.music_start = 0.0
        except Exception:  # noqa: BLE001 - the track made before stays
            pass
        return
    if plan.music_start:
        return
    try:
        levels, step = [], 0.5
        acc, pos = [], 0
        for pcm in _audio_chunks(plan.music, 0.0):
            mono = np.asarray(pcm).mean(axis=0)
            acc.append(mono)
            pos += mono.shape[0]
        sound = np.concatenate(acc) if acc else np.zeros(0)
        win = int(step * SAMPLE_RATE)
        levels = [float(np.sqrt(np.mean(sound[i:i + win] ** 2))) for i in range(0, sound.shape[0] - win, win)]
    except Exception:  # noqa: BLE001
        return
    length = len(levels) * step
    if length < total + 1.0 or len(levels) < 8:
        return
    span = 8                                           # a 4 s stretch
    sums = np.convolve(np.asarray(levels), np.ones(span), mode="valid")
    loudest = (int(np.argmax(sums)) + span / 2) * step
    plan.music_start = round(max(0.0, min(length - total, loudest - film_peak)), 2)


def _lines_on_the_beat(captions: list, plan: "Plan", total: float) -> None:
    """Each line comes in on the music's beat (the 卡點 of a music-cut short): a start
    within 0.3 s of a beat moves onto it, never so late that the line loses its read."""
    from app.media import video_analysis

    try:
        found = video_analysis.beats(Path(plan.music))
    except Exception:  # noqa: BLE001
        return
    grid, length = found.get("beats") or [], float(found.get("duration") or 0.0)
    if not grid or length <= 1.0:
        return
    times, offset = [], -float(plan.music_start)
    while offset < total and len(times) < 4000:
        times += [offset + b for b in grid if 0.0 <= offset + b <= total]
        offset += length
    for c in captions:
        end = c.end if c.end is not None else total
        near = min(times, key=lambda b: abs(b - c.start), default=None)
        if near is not None and abs(near - c.start) <= 0.3 and near < end - 0.8:
            c.start = round(near, 3)


def _long_shot_framings(starts, counts, fps: int, clips, focus) -> list:
    """A long shot of a montage, cut into ~2.7 s pieces by a change of framing (wide,
    closer, wide...): the jump cut editors use inside one take, no camera movement."""
    out = []
    for k, clip in enumerate(clips):
        if getattr(clip, "is_image", False):
            continue
        a, b = starts[k] / fps, (starts[k] + counts[k]) / fps
        if b - a <= 4.2:
            continue
        pieces = max(2, round((b - a) / 2.7))
        step = (b - a) / pieces
        for i in range(1, pieces, 2):
            out.append(fx.Effect("zoom_cut", round(a + i * step, 3), round(min(b, a + (i + 1) * step), 3),
                                 strength=1.2, focus=focus))
    return out


def _on_film_clock(clips, starts, speeds, fps, counts=None):
    """A function: (source file, second in it) -> the film times it is on screen.

    With the clips' frame `counts` a shot ends where it really does on the film - at
    its last frame, or where the next shot starts coming in. Without them a clip used
    whole (no `end`) had no end at all, so a line written at 2.6 s of a 3.1 s clip
    (「綠衣參賽者全部看傻」) stayed up 3 s into the next scene."""
    from pathlib import Path as _P

    spans = []
    for k, c in enumerate(clips):
        base = starts[k] / fps
        film_end = None
        if counts is not None:
            film_end = (starts[k] + counts[k]) / fps
            if k + 1 < len(starts):
                film_end = min(film_end, starts[k + 1] / fps)
        if getattr(c, "is_image", False):
            # A photo is on screen for its seconds; its second 0 is where it starts.
            seconds = float(c.seconds or IMAGE_SECONDS)
            if film_end is not None:
                seconds = min(seconds, film_end - base)
            spans.append((str(_P(str(c.path)).resolve()), 0.0, seconds, base, 1.0))
            continue
        a, speed = float(c.start or 0.0), float(speeds[k] or 1.0)
        end = c.end if c.end is not None else float("inf")
        if film_end is not None:
            end = min(end, a + (film_end - base) * speed)
        spans.append((str(_P(str(c.path)).resolve()), a, end, base, speed))

    def at(path, t) -> list[float]:
        return [t0 for t0, _end in with_end(path, t)]

    def shot_start(path, t) -> list[float]:
        """Where each shot showing that second begins on the film."""
        key = str(_P(str(path)).resolve())
        return [round(base, 2) for p, a, b, base, _speed in spans if p == key and a <= float(t) < b]

    def with_end(path, t) -> list[tuple[float, float]]:
        """(film time, film time its shot ends) for each place the second is used."""
        key = str(_P(str(path)).resolve())
        return [(round(base + (float(t) - a) / speed, 2),
                 round(base + ((b if b != float("inf") else a + 1e6) - a) / speed, 2))
                for p, a, b, base, speed in spans if p == key and a <= float(t) < b]
    at.spans = with_end
    at.shot_start = shot_start
    return at


# The move for what was seen happening.
_MOVE_FOR = {"laugh": ("zoom_punch", ""), "cheer": ("zoom_punch", ""), "toast": ("zoom_punch", ""),
             "prize": ("zoom_punch", ""), "reveal": ("zoom_punch", ""), "dance": ("zoom_slow", ""),
             "action": ("zoom_punch", ""), "cute": ("zoom_slow", ""), "talk": ("zoom_punch", ""),
             "calm": ("zoom_slow", "")}


def _seen_moment_effects(seen_at: list, focus, seed: int, mood: str) -> list:
    """Effects on the moments the vision model saw peak, chosen by what happens there;
    a move used just before is swapped for another, and confetti twice at most."""
    out, last, confetti, placed = [], "", 0, []
    sparkle_at = (float(focus[0]), max(0.12, float(focus[1]) - 0.18)) if focus else (0.5, 0.3)
    spare = list(_ACCENTS["calm" if mood in _CALM_MOODS else "lively"])
    for n, (t, m) in enumerate(sorted(seen_at, key=lambda x: x[0])):
        if any(abs(t - p) < 1.2 for p in placed):
            continue
        main, extra = _MOVE_FOR.get(m.get("kind"), ("zoom_punch", ""))
        if main == "confetti" and confetti >= 2:
            main, extra = "flash", "zoom_punch"
        if main == last:
            main, extra = spare[(seed + n) % len(spare)]
        for kind in (main, extra):
            if not kind:
                continue
            if kind == "confetti":
                out.append(fx.Effect("confetti", t))
                confetti += 1
            elif kind == "sparkle":
                out.append(fx.Effect("sparkle", t, focus=sparkle_at))
            elif kind in ("zoom_punch", "zoom_slow"):
                out.append(fx.Effect(kind, t, t + (1.0 if kind == "zoom_punch" else 2.0), strength=0.85, focus=focus))
            elif kind == "rgb_split":
                out.append(fx.Effect("rgb_split", t, t + 0.3))
            elif kind == "shake":
                out.append(fx.Effect("shake", t, t + 0.5, strength=0.7))
            else:
                out.append(fx.Effect(kind, t))
        last = main
        placed.append(t)
    return out


def _beat_without_emoji(beat: dict) -> dict:
    """A storyboard beat's words with any emoji taken out (callouts, lists, counters)."""
    out = dict(beat)
    for key in ("text", "title", "label", "suffix", "prefix"):
        if isinstance(out.get(key), str):
            out[key] = _td.without_emoji(out[key])
    if isinstance(out.get("items"), list):
        out["items"] = [_td.without_emoji(i) if isinstance(i, str) else i for i in out["items"]]
    return out


def edit(plan: Plan, out_path: Path,
         progress: Optional[Callable[[float], None]] = None,
         transcribe: Optional[Callable] = None,
         known_words: Optional[Callable[[Path], Optional[list]]] = None) -> dict:
    """Render the plan to an MP4. Returns what was actually written, measured.

    `transcribe(wav_path) -> [(start, end, text)]` hears the finished sound when
    auto_captions is asked for; without one, auto captions are reported missing."""
    import av
    import numpy as np

    if not plan.clips:
        raise VideoEditError("沒有要剪的影片或照片。")
    if not plan.emoji:
        plan.title = _td.without_emoji(plan.title) if plan.title else plan.title
        for c in plan.captions:
            c.text = _td.without_emoji(c.text)
        for lt in plan.lower_thirds or []:
            for key in ("name", "title"):
                if isinstance(getattr(lt, key, None), str):
                    setattr(lt, key, _td.without_emoji(getattr(lt, key)))
    if plan.transition == "mix" and plan.viral:
        # The model reached for 「a different transition at every cut」 on its own: a
        # motion-blur whip and a light leak came back into a party film. A high-view
        # edit cuts like the 100 measured Shorts unless a transition is named.
        plan.transition = "auto"
    if plan.transition == "auto":
        # The editor's call: hard cuts, and a simple transition at some changes of scene,
        # in this film's own order (fx.scene_cuts).
        sources = [str(c.path) for c in plan.clips]
        plan.transition = fx.scene_cuts(sources, _film_seed(plan, out_path)) or "none"
    elif plan.transition == "mix":
        # Asked for a different transition at every cut: the simple set, in this film's
        # own order.
        pool = list(fx.MIX_POOL)
        s_ = _film_seed(plan, out_path)
        plan.transition = pool[s_ % len(pool):] + pool[:s_ % len(pool)]
    if plan.look == "vintage" and not any(getattr(e, "kind", "") == "film_grain" for e in plan.effects):
        # A vintage colour without grain reads as a filter; with it, as film.
        plan.effects = list(plan.effects) + [fx.Effect("film_grain", 0.0, 1e9, strength=0.8)]
    if not isinstance(plan.transition, (list, tuple)) and plan.transition not in TRANSITIONS:
        plan.transition = "none"
    if plan.steady:
        plan.transition = fx.calm_transition(plan.transition)
        plan.first_transition = fx.calm_transition(plan.first_transition)
        plan.last_transition = fx.calm_transition(plan.last_transition)
    infos = [probe(c.path) for c in plan.clips]
    clips = list(plan.clips)
    if plan.highlight_seconds:
        clips, infos = _expand_highlights(plan, infos)
    if plan.beat_sync:
        if plan.music is None:
            raise VideoEditError("照拍子剪需要一首配樂。")
        clips, infos, plan.music_start = _cut_on_beats(plan, clips, infos)
    speeds = [1.0 if c.is_image else _clip_speed(c, plan) for c in clips]
    videos = [i for i in infos if i.get("kind") == "video"] or infos
    first = max(videos, key=lambda i: (i["width"] or 0) * (i["height"] or 0))
    size = target_size(plan.aspect, (first["width"], first["height"]) if not plan.long_side
                       else (int(plan.long_side), int(plan.long_side)))
    fps = int(plan.fps or min(30, round(next((i["fps"] for i in infos if i.get("fps")), 30) or 30)))
    cut_kinds = plan.transition
    pulses: list = []                       # beat pulses added (reported in checks)
    follows: list = []                      # screen-recording zooms added (reported in checks)
    if (plan.first_transition or plan.last_transition) and len(clips) > 1:
        # The hook's cut and the loop's cut are their own; the rest keep the plan's.
        n_cuts = len(clips) - 1
        cut_kinds = [fx.transition_for(plan.transition, k - (1 if plan.first_transition else 0))
                     for k in range(n_cuts)]
        if plan.first_transition:
            cut_kinds[0] = plan.first_transition
        if plan.last_transition:
            cut_kinds[-1] = plan.last_transition
    lengths = [_clip_seconds(c, i) / s + (0.0 if c.is_image else max(0.0, c.freeze))
               for c, i, s in zip(clips, infos, speeds)]
    if plan.photos_hold_their_seconds:
        lengths = photo_lengths_with_laps(clips, lengths, cut_kinds, plan.transition_seconds)
    counts, overlaps, starts, natural = layout(lengths, cut_kinds, plan.transition_seconds, fps)
    if natural / fps > MAX_OUTPUT_SECONDS and not plan.max_seconds:
        raise VideoEditError(f"成品會有 {natural / fps / 60:.0f} 分鐘，超過 {MAX_OUTPUT_SECONDS // 60} 分鐘的上限；"
                             "請先剪短或分段。")
    cap_s = min(MAX_OUTPUT_SECONDS, float(plan.max_seconds or MAX_OUTPUT_SECONDS))
    n_frames = max(1, min(natural, int(round(cap_s * fps))))
    total = n_frames / fps
    steadied = _steady_plan(plan, clips, infos, starts, n_frames) if plan.stabilize else None
    denoised = None

    work = Path(tempfile.mkdtemp(prefix="xiaoyan_cut_"))
    sound = None
    try:
        # ── sound, on the same timeline, on disk ──
        n_samples = int(round(total * SAMPLE_RATE))
        sound = np.memmap(work / "sound.f32", dtype="float32", mode="w+", shape=(2, max(1, n_samples)))
        has_sound = False
        # A hard cut in the middle of a waveform clicks. Every piece of sound eases
        # in and out over ~25 ms - too short to hear as a fade, long enough to kill
        # the pop (the same thing an editor's tool does at every cut).
        micro = int(0.025 * SAMPLE_RATE)
        silent_clips = []                         # clips whose sound did not arrive
        if plan.original_volume > 0:
            for k, (clip, info, speed) in enumerate(zip(clips, infos, speeds)):
                at = int(round(starts[k] / fps * SAMPLE_RATE))
                span = int(round(counts[k] / fps * SAMPLE_RATE))
                if at >= n_samples or clip.is_image or not info.get("has_audio"):
                    continue
                head = max(micro, int(round(overlaps[k - 1][1] / fps * SAMPLE_RATE)) if k > 0 else 0)
                tail = max(micro, int(round(overlaps[k][1] / fps * SAMPLE_RATE)) if k < len(overlaps) else 0)
                # A held (frozen) last frame is silent; the sound eases out where it stops.
                held = min(counts[k] - 1, int(round(max(0.0, clip.freeze) * fps)))
                audible = span - int(round(max(0, held) / fps * SAMPLE_RATE))
                chunks = _audio_chunks(clip.path, clip.start, clip.end, speed)
                if clip.reverse:
                    whole = [c for c in chunks if c.shape[1]]
                    chunks = [np.ascontiguousarray(np.concatenate(whole, axis=1)[:, ::-1])] if whole else []
                pos = 0
                for pcm in chunks:
                    if pos >= audible or at + pos >= n_samples:
                        break
                    take = min(pcm.shape[1], audible - pos, n_samples - at - pos)
                    part = pcm[:, :take] * float(plan.original_volume)
                    idx = np.arange(pos, pos + take)
                    env = np.ones(take, dtype=np.float32)
                    if head:
                        env = np.minimum(env, (idx / head).clip(0, 1))
                    if tail:
                        env = np.minimum(env, ((audible - idx) / tail).clip(0, 1))
                    sound[:, at + pos:at + pos + take] += part * env
                    pos += take
                    has_sound = True
                if pos < audible // 2:
                    silent_clips.append(round(starts[k] / fps, 2))
        if plan.denoise:
            # Only the footage's own sound is in `sound` yet: the music and the narration
            # that join it below are never mistaken for noise.
            denoised = (_quieten_noise(plan, sound, clips, infos, speeds, starts, counts, fps, n_samples)
                        if has_sound else {"ok": False, "skipped": {"": "no_own_sound"}})
        captions = list(plan.captions)
        on_film = _on_film_clock(clips, starts, speeds, fps, counts)
        if plan.viral and not captions and plan.seen_lines:
            # No lines from the model: the ones written from the pictures themselves.
            placed = []
            for line in plan.seen_lines:
                # The same second can be on screen twice (the cold-open hook is cut from
                # a clip that plays again later): the line goes to the later showing, and
                # never under the hook's own title.
                showings = [(s_, b_) for s_, b_ in zip(on_film.spans(line["path"], line["t"]),
                                                       on_film.shot_start(line["path"], line["t"]))
                            if s_[0] >= plan.skip_until]
                for (at, shot_end), shot_from in showings[:1]:
                    # On screen while its own shot is: a line about the maid must not
                    # stay up over the next scene.
                    if shot_end - at < 1.0 or any(abs(at - p_) < 1.6 for p_, _e, _c, _f in placed):
                        continue
                    # Gone a moment before the cut (a transition into the next shot
                    # carried the last line over the new picture).
                    cap = Caption(str(line["text"]), at, min(total, at + 3.0, shot_end - 0.2), position="lower",
                                  size="large", style=plan.glyph_lines or "sticker",
                                  font=plan.caption_font or plan.font)
                    placed.append((at, shot_end, cap, max(shot_from, plan.skip_until)))
            placed.sort(key=lambda x: x[0])
            for n_, (at, shot_end, cap, shot_from) in enumerate(placed):
                if n_ + 1 < len(placed) and placed[n_ + 1][0] < cap.end:
                    cap.end = placed[n_ + 1][0]          # the next line takes over
                # Time to read it (about 0.17 s a character): two lines in a 3 s shot
                # each placed at the second they describe left 「這個笑聲／全場都聽到了」
                # 1.1 s. It starts earlier inside its own shot, never over the line before.
                need = _reading_time(cap.text)
                if cap.end - cap.start < need:
                    prev = placed[n_ - 1][2] if n_ else None
                    # The line before gives up only what it does not need to be read.
                    floor = (prev.start + _reading_time(prev.text) + 0.05) if prev is not None else 0.0
                    start = round(max(shot_from + 0.1, floor, cap.end - need, 0.0), 3)
                    if start < cap.start:
                        cap.start = start
                        if prev is not None and prev.end > start - 0.05:
                            prev.end = round(start - 0.05, 3)
                if cap.end - cap.start >= 0.9:
                    captions.append(cap)
                    plan.captions.append(cap)
        film_peak = _film_peak(plan, on_film, total)
        if plan.music is not None and not plan.beat_sync:
            _music_high_point_on(plan, film_peak, total)
        heard = None
        script_report = None
        heard_words: list = []
        heard_lines: list[tuple[float, float, str]] = []
        # Words already heard in the source (a cut made by its transcript) are moved
        # onto the film's clock: exact, and nothing is listened to twice.
        mapped = (_words_on_timeline(clips, infos, speeds, starts, counts, fps, known_words)
                  if (plan.auto_captions or plan.auto_effects) and known_words is not None
                  and plan.original_volume > 0 else None)

        def loudness_of(a: float, b: float) -> float:
            """How loud the film's own sound is between two moments (stress detection)."""
            i, j = int(a * SAMPLE_RATE), int(b * SAMPLE_RATE)
            if j <= i or not has_sound:
                return 0.0
            part = np.asarray(sound[:, i:min(j, n_samples)]).mean(axis=0)
            return float(np.sqrt((part.astype(np.float64) ** 2).mean())) if part.size else 0.0

        words = mapped or []
        if plan.subtitle_fixes:
            from app.media import edit_history

            words = edit_history.fix_words(words, plan.subtitle_fixes)
            if mapped is not None:
                mapped = words
        if plan.auto_captions:
            if mapped is None and (transcribe is None or not has_sound):
                heard = "unavailable" if transcribe is None else "no_speech"
            else:
                if mapped is not None:
                    segments, words = None, mapped
                else:
                    wav = work / "speech.wav"
                    _write_speech_wav(sound, wav)
                    got = transcribe(str(wav)) or []
                    segments, words = ((got.get("segments") or [], got.get("words") or [])
                                       if isinstance(got, dict) else (got, []))
                    if plan.subtitle_fixes:
                        from app.media import edit_history

                        words = edit_history.fix_words(words, plan.subtitle_fixes)
                        segments = [(s_[0], s_[1], edit_history.fix_text(s_[2], plan.subtitle_fixes))
                                    if isinstance(s_, (list, tuple)) and len(s_) >= 3 else s_
                                    for s_ in segments or []]
                look = dict(position=plan.caption_position, size=plan.caption_size,
                            color=plan.caption_color, box=not (plan.caption_text_style or plan.text_style),
                            font=plan.caption_font or plan.font,
                            style=plan.caption_text_style or plan.text_style, accent=plan.accent,
                            align=plan.caption_align, mark_look=plan.caption_look)
                if plan.script and (words or segments):
                    from app.media import script_align

                    trouble = script_align.problem(plan.script)
                    script_text = "" if trouble else script_align.read_script(plan.script)
                    if plan.subtitle_fixes and script_text:
                        # A correction the owner gave for a subtitle is a correction to the
                        # script the subtitles now come from (fixed only in the heard words,
                        # the script's own wording came straight back).
                        from app.media import edit_history

                        script_text = edit_history.fix_text(script_text, plan.subtitle_fixes)
                    # Sentence times are enough when word times were not asked for.
                    by_script = script_align.align(words or [tuple(s_[:3]) for s_ in segments or []
                                                             if isinstance(s_, (list, tuple)) and len(s_) >= 3],
                                                   script_text) if script_text else {}
                    if by_script:
                        # What was heard is kept beside the script's words: a storyboard
                        # quote copied from the transcript (「開架1380萬」) is found there.
                        heard_words = list(words or [])
                        words, segments = by_script["words"], by_script["segments"]
                        # A line heard again inside the cold open is the hook replaying it,
                        # not the speaker saying it twice.
                        script_report = {"matched": by_script["matched"], "heard": by_script.get("heard", 0.0),
                                         "unscripted": by_script["unscripted"][:12],
                                         "repeated": [r_ for r_ in by_script.get("repeated") or []
                                                      if r_[0] >= plan.skip_until][:12]}
                    elif trouble:
                        script_report = {"matched": 0.0, "unscripted": [], "problem": trouble}
                    else:
                        script_report = {"matched": 0.0, "unscripted": [], "not_this_talk": True}
                made_caps, heard_lines = _styled_captions(plan.caption_style, words, segments, look,
                                                          size[0] < size[1], loudness_of)
                captions += made_caps
                heard = len(heard_lines)
        auto_moments: list[float] = []
        if plan.follow_action:
            follows = _follow_zooms(plan, clips, infos, speeds, starts, counts, fps, size)
            plan.effects = list(plan.effects) + follows
        if "zoom_punch" in plan.auto_effects and words:
            from app.media import footage_read

            # A punch-in where the speaker stresses a point, not at random.
            auto_moments = footage_read.emphasis(words, loudness_of, total=total)
            plan.effects = list(plan.effects) + [fx.Effect("zoom_punch", max(0.0, t - 0.05), t + 1.1)
                                                 for t in auto_moments]
        if "flash" in plan.auto_effects and has_sound:
            auto_moments = _loud_peaks(sound, n_samples, total)
            plan.effects = list(plan.effects) + [fx.Effect("flash", t) for t in auto_moments]
        dressing = None
        # The face as the film's frame shows it (after the crop that keeps it in view).
        first_video = next((i for i in infos if i.get("kind") == "video"), None)
        film_focus = (to_film(plan.focus, first_video, size, plan.focus)
                      if plan.focus and first_video and plan.fit == "crop" else plan.focus)
        film_faces = ([to_film(b, first_video, size, plan.focus) for b in plan.face_boxes]
                      if plan.face_boxes and first_video and plan.fit == "crop" else plan.face_boxes)
        if plan.title and plan.title_avoid_faces and film_faces:
            plan.title_position = _band_without_faces(film_faces)
        if plan.viral and not plan.steady and words and sum(max(0.0, e - s) for s, e, _w in words) >= 0.2 * total:
            # A new framing each sentence (jump-cut punch-ins), centred on the face - for
            # a film someone talks through. A few words heard under party music made one
            # "sentence" that held a crop over the whole film after a jump.
            plan.effects = list(plan.effects) + _zoom_cuts(words, film_focus, total)
        speaking_at_end = any(e > total - 3.0 and s < total for s, e, _w in (words or []))
        if plan.viral and plan.ending_line and total > 6.0 and not speaking_at_end:
            # (Never over the speaker's own last sentence.)
            # A third of high-view Shorts end on a punchline or a call (18 / 15 of 100);
            # the film used to just stop. Lines that would sit under it end first.
            closing_at = round(total - 2.6, 2)
            for c in captions:
                if c.end is None or c.end > closing_at:
                    if c.start >= closing_at - 0.4:
                        c.end = c.start                  # nothing left of it: dropped below
                    else:
                        c.end = closing_at
            captions[:] = [c for c in captions if c.end is None or c.end > c.start]
            plan.captions = [c for c in plan.captions if c in captions]
            ending = Caption(plan.ending_line, closing_at, total, position="lower", size="large",
                             style=plan.glyph_title or plan.glyph_lines or "variety",
                             font=plan.caption_font or plan.font, anim="stagger", shine=True)
            captions.append(ending)
            plan.captions.append(ending)
        if plan.viral and not plan.steady:
            # Long shots get a new framing every ~2.7 s (100 high-view Shorts change shot
            # about that often); a cut, not a camera move. Where sentences already reframe
            # (a talk's own zoom cuts) nothing is added; a 9 s take of someone laughing
            # with a few words in it was left one framing for its whole length.
            framed = [(e.start, e.until(total)) for e in plan.effects if e.kind == "zoom_cut"]
            plan.effects = list(plan.effects) + [
                e for e in _long_shot_framings(starts, counts, fps, clips, film_focus)
                if not any(a < e.until(total) and e.start < b for a, b in framed)]
        if plan.viral:
            # The lines the model wrote come in with a bounce too, unless it chose how;
            # big enough to read on a phone, and above the bottom ~15% a platform covers
            # with its own buttons (the 尾牙 lines sat small at the very bottom).
            for c in captions:
                if c.size in ("small", "medium"):
                    c.size = "large"
                if c.position == "bottom":
                    c.position = "lower"
            beats_ = _in_beats([c for c in captions if c in plan.captions and not c.shine and not c.kept])
            if beats_:
                for old_, new_ in beats_:
                    i_ = captions.index(old_)
                    captions[i_:i_ + 1] = new_
                    j_ = plan.captions.index(old_)
                    plan.captions[j_:j_ + 1] = new_
            _dress_lines([c for c in captions if c in plan.captions and not c.shine and not c.kept],
                         _film_seed(plan, out_path),
                         plan.mood, plan.accent, plan.caption_look, plan.glyph_lines, plan.glyph_title)
            if plan.music is not None:
                # The closing line keeps its place (moved onto a beat it overlapped the
                # line before it).
                _lines_on_the_beat([c for c in captions if c in plan.captions and not c.shine and not c.kept],
                                   plan, total)
            _one_text_at_a_time([c for c in captions if c in plan.captions],
                                plan.title_seconds if plan.title else 0.0, total)
            captions[:] = [c for c in captions if c not in plan.captions or (c.end or total) - c.start >= 0.6]
            plan.captions = [c for c in plan.captions if (c.end or total) - c.start >= 0.6]
        _without_break_marks(captions)
        if plan.storyboard or (plan.viral and (words or captions)):
            from app.media import motion_graphics as mg
            from app.media import storyboard as sb

            beats = [dict(b) for b in plan.storyboard]
            if plan.viral and not any(b.get("kind") in ("emoji", "illustration") for b in beats):
                if plan.auto_emoji:
                    # The lines the model wrote say what the film is about better than
                    # what was heard under the music.
                    found = (sb.emoji_from_captions(plan.captions) if plan.captions
                             else sb.auto_emoji(mg.karaoke_chunks(words, max_chars=12)) if words
                             else sb.emoji_from_captions(captions))
                    found = [b for b in found
                             if not any(abs(b["start"] - float(t)) < 0.6 for t in plan.auto_emoji_skip)]
                    if plan.emoji:
                        beats += found
                    elif plan.moments:
                        # The moments the footage was seen to peak at - a laugh, the
                        # room cheering - and the move that suits each.
                        seen_at = [(at, m) for m in plan.moments for at in on_film(m["path"], m["t"])]
                        plan.effects = list(plan.effects) + _seen_moment_effects(
                            seen_at, film_focus, _film_seed(plan, out_path), plan.mood)
                    else:
                        # The moment still lands without an emoji: a party moment gets a
                        # confetti burst (twice at most), the others a sparkle and a punch-in.
                        plan.effects = list(plan.effects) + _accent_moments(
                            found, film_focus, _film_seed(plan, out_path), plan.mood)
            if not plan.emoji:
                beats = [_beat_without_emoji(b) for b in beats if b.get("kind") != "emoji"]
            title_band = {"top": (0.04, 0.24), "upper": (0.18, 0.38), "center": (0.40, 0.60)}.get(
                plan.title_position or "top", (0.04, 0.24))
            dressing = sb.place(beats, words, total, focus=film_focus, accent=plan.accent,
                                font=plan.caption_font or plan.font, faces=film_faces,
                                aspect=size[0] / size[1],
                                reserved=[(title_band, 0.0, plan.title_seconds)] if plan.title else [],
                                skip_until=plan.skip_until, heard=heard_words,
                                look=(plan.glyph_title or plan.glyph_lines or ("variety" if plan.viral else "")),
                                subjects=list(plan.subjects) + [
                                    ((to_film(b, first_video, size, plan.focus) if first_video and plan.fit == "crop"
                                      else b), 0.0, total) for b in plan.subject_boxes])
            plan.stickers = list(plan.stickers) + dressing["stickers"]
            plan.overlays = list(plan.overlays) + dressing["overlays"]
            captions += dressing["captions"]
        pulses = (_beat_pulses(plan.music, plan.music_start, total, plan.focus,
                               peaks=[e.start for e in plan.effects if e.kind in fx.PUNCTUAL_MOVES])
                  if plan.beat_pulse and not plan.steady and plan.music is not None else [])
        if plan.steady:
            plan.effects = fx.steady_effects(plan.effects)
        plan.effects = fx.one_move_at_a_time(list(plan.effects) + pulses, total)
        pulses = [e for e in plan.effects if e.kind == "pulse" and not e.asked]
        # Narration: the music steps back while the voice speaks (an editor's ducking).
        duck = _duck_gain(plan.voiceover, n_samples) if plan.voiceover is not None else None
        live = _highlight_gain(_live_moments(plan, on_film, sound if has_sound else None, total), n_samples)
        if live is not None:
            duck = live if duck is None else duck * live
        if plan.music is not None:
            music_pos = 0
            while music_pos < n_samples:
                wrote = 0
                for pcm in _audio_chunks(plan.music, plan.music_start if music_pos == 0 else 0.0):
                    take = min(pcm.shape[1], n_samples - music_pos)
                    gain = float(plan.music_volume)
                    if duck is not None:
                        gain = gain * duck[(music_pos + np.arange(take)) // _DUCK_WINDOW]
                    sound[:, music_pos:music_pos + take] += pcm[:, :take] * gain
                    music_pos += take
                    wrote += take
                    if music_pos >= n_samples:
                        break
                if not wrote:
                    raise VideoEditError(f"「{plan.music.name}」裡沒有聲音，不能當配樂。")
            tail = min(n_samples, int(1.5 * SAMPLE_RATE))
            if tail and not plan.fade_out:
                sound[:, n_samples - tail:n_samples] *= _ramp(tail, False)
            has_sound = True
        if plan.voiceover is not None:
            voice_pos = 0
            for pcm in _audio_chunks(plan.voiceover):
                take = min(pcm.shape[1], n_samples - voice_pos)
                if take <= 0:
                    break
                sound[:, voice_pos:voice_pos + take] += pcm[:, :take] * float(plan.voiceover_volume)
                voice_pos += take
            if not voice_pos:
                raise VideoEditError("旁白檔裡沒有聲音。")
            has_sound = True
            peak = 0.0
            for a in range(0, n_samples, SAMPLE_RATE * 30):
                peak = max(peak, float(np.abs(np.asarray(sound[:, a:a + SAMPLE_RATE * 30])).max()))
            if peak > 0.98:                       # narration over music must not clip
                for a in range(0, n_samples, SAMPLE_RATE * 30):
                    sound[:, a:a + SAMPLE_RATE * 30] *= 0.98 / peak
        sfx_count = 0
        if plan.sound_effects:
            from app.media import sound_fx

            sfx_count = sound_fx.mix_into(sound, n_samples, sound_fx.budget(sound_fx.spaced(
                _sound_events(plan, overlaps, starts, fps, dressing)), total), gain=0.5)
            has_sound = has_sound or sfx_count > 0
            peak = 0.0
            for a in range(0, n_samples, SAMPLE_RATE * 30):
                peak = max(peak, float(np.abs(np.asarray(sound[:, a:a + SAMPLE_RATE * 30])).max()))
            if peak > 0.98:                       # effects on top of a loud voice must not clip
                for a in range(0, n_samples, SAMPLE_RATE * 30):
                    sound[:, a:a + SAMPLE_RATE * 30] *= 0.98 / peak
        if plan.fade_in > 0:
            n = min(n_samples, int(plan.fade_in * SAMPLE_RATE))
            sound[:, :n] *= _ramp(n, True)
        if plan.fade_out > 0:
            n = min(n_samples, int(plan.fade_out * SAMPLE_RATE))
            if n:
                sound[:, n_samples - n:n_samples] *= _ramp(n, False)

        # ── self-check of the sound: a jump at a hard cut is a click ──
        hard_cuts = [starts[k] for k in range(1, len(clips))
                     if overlaps[k - 1][1] == 0 and starts[k] < n_frames]
        pops = []
        if has_sound:
            for b in hard_cuts:
                at = int(round(b / fps * SAMPLE_RATE))
                if 1 <= at < n_samples:
                    jump = float(np.abs(np.asarray(sound[:, at]) - np.asarray(sound[:, at - 1])).max())
                    if jump > 0.2:
                        pops.append(round(b / fps, 2))
        checks = {"cuts_checked": len(hard_cuts), "pops": pops, "black_cuts": [],
                  "silent_clips": silent_clips}
        if script_report is not None:
            checks["script"] = script_report
        if denoised is not None:
            checks["denoise"] = denoised
        if steadied is not None:
            checks["stabilized"] = steadied
        if has_sound and plan.loudness_lufs is not None:
            # After the fades and the click check (the gain is the same everywhere, so a jump
            # stays a jump): every film plays at the platforms' level (2026-11-10).
            from app.media import loudness

            checks["loudness"] = loudness.normalise(sound, n_samples, SAMPLE_RATE, target=plan.loudness_lufs)

        for e in plan.effects:
            if getattr(e, "kind", "") != "countdown":
                continue
            end = e.until(total)
            n = int(math.ceil(end - e.start - 1e-6))
            for i in range(max(0, n)):
                captions.append(Caption(str(n - i), e.start + i, min(end, e.start + i + 1),
                                        position="center", size="giant", color="yellow", fade=True))

        # One colour for every word unless colour was asked for (owner, 2026-10-26: 「為啥
        # 文字一定要設計跳色？就算要跳也沒有對上語速…未來生成影片的文字都不要跳色」): the
        # lit word (karaoke / word box) and the coloured key phrase are dropped here, once,
        # for every caption - subtitles, written lines, storyboard words.
        if not plan.colour_marks:
            for cap_ in captions:
                cap_.mark, cap_.mark_box = None, False

        # ── pictures ──
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        review = None
        if plan.viral or plan.storyboard:
            # The editor's own check before rendering: nothing on words or faces, and in
            # the high-view style no stretch without a change.
            from app.media import edit_review

            pacing = plan.viral
            keep_effects = list(plan.effects)
            review = edit_review.plan_review(plan, captions, [s_ / fps for s_ in starts[1:]], total, size,
                                             faces=film_faces or ())
            if not pacing:
                plan.effects, review["filled"] = keep_effects, []
            checks["review"] = review
        render_to = work / "before_faces.mp4" if plan.blur_faces else out_path
        made = _render(plan, clips, infos, speeds, counts, overlaps, size, fps, n_frames,
                       total, captions, sound if has_sound else None, n_samples, render_to, progress,
                       checks=checks)
        if plan.blur_faces:
            from app.media import face_blur

            checks["faces"] = face_blur.blur_faces(render_to, out_path)
    finally:
        if sound is not None:
            del sound
        _remove_tree(work)

    result = probe(out_path)
    if not result.get("duration") or out_path.stat().st_size < 1000:
        raise VideoEditError("影片沒有寫成功。")
    if plan.viral:
        from app.media import edit_review

        checks["measured"] = edit_review.measure_output(out_path)
    checks["planned_seconds"] = round(total, 2)
    checks["auto_moments"] = [round(t, 1) for t in auto_moments]
    checks["sound_effects"] = sfx_count
    checks["beat_pulses"] = len(pulses)
    checks["follow_zooms"] = len(follows)
    if dressing is not None:
        checks["dressing"] = {"placed": dressing["placed"], "missed": dressing["missed"]}
    checks["duration_ok"] = abs(float(result["duration"]) - total) <= max(0.3, 2.0 / fps)
    checks["frames_ok"] = made == n_frames
    return {"path": str(out_path), "seconds": result["duration"], "width": result["width"],
            "checks": checks,
            "height": result["height"], "fps": fps, "has_audio": result["has_audio"],
            "frames": made, "bytes": out_path.stat().st_size, "clips_used": len(clips),
            "captions_heard": heard, "caption_count": len(captions),
            # What was heard, so a wrong word can be corrected and the cut made again.
            "heard_lines": [{"start": s, "end": e, "text": t} for s, e, t in heard_lines],
            "beats": (dressing or {}).get("beats") or [],
            # The cut as laid out, for the owner's own editor (capcut_draft.from_layout).
            "layout": {
                "fps": fps, "total": total,
                "clips": [{"path": str(c.path), "start": float(c.start or 0.0),
                           "end": float(c.end if c.end is not None else (i.get("duration") or 0.0)),
                           "speed": float(speeds[k] or 1.0), "image": c.is_image,
                           "film_start": starts[k] / fps, "film_seconds": counts[k] / fps}
                          for k, (c, i) in enumerate(zip(clips, infos))],
                "captions": [{"text": c.text, "start": float(c.start), "end": float(c.end if c.end is not None else total)}
                             for c in captions if str(c.text or "").strip()],
                "title": plan.title, "title_seconds": float(plan.title_seconds),
                "music": str(plan.music) if plan.music is not None else "",
                "music_start": float(plan.music_start or 0.0), "music_volume": float(plan.music_volume),
                "voiceover": str(plan.voiceover) if plan.voiceover is not None else "",
                "original_volume": float(plan.original_volume)}}


def _styled_captions(style: str, words, segments, look: dict, narrow: bool, loudness_of):
    """Subtitles from what was said, in the style the footage was given:
      karaoke    - a few words, the one being said lit up
      pop        - two or three words at a time, each group bouncing in, stressed words
                   in the accent colour (talking to camera)
      highlight  - whole short lines, their stressed words in the accent colour
      typewriter - each line writes itself out (calm, photos)
      plain      - whole lines
    Returns (captions, heard_lines)."""
    from app.media import footage_read
    from app.media import motion_graphics as mg

    caps: list[Caption] = []
    if style == "viral" and words:
        # High-view short-video subtitles: a few words at a time a bit above the
        # platform's buttons, the word being said on a block of the accent colour,
        # each group bouncing in. Stress phrases stay in the accent colour too.
        from app.media import zh_words

        said = mg.joined_text(words)
        chunks = mg.karaoke_chunks(words, max_chars=6 if narrow else 9, max_gap=0.3,
                                   cuts=zh_words.subtitle_boundaries(said),
                                   phrases=zh_words.phrase_boundaries(said))
        lines = [(c["start"], c["end"], c["text"]) for c in chunks]
        viral_look = {**look, "position": "lower" if look.get("position") in ("bottom", "lower") else
                      look.get("position", "lower")}
        if viral_look.get("mark_look") == "card":
            viral_look["style"] = "plain"         # the card is the backing; no outline on top
        for c in chunks:
            for i, (start, end, text, span) in enumerate(mg.karaoke_spans([c])):
                caps.append(Caption(text, start, end, mark=span, mark_box=True,
                                    anim="pop" if i == 0 else "", **viral_look))
        return caps, lines
    look = {k: v for k, v in look.items() if k != "mark_look"}
    if style in ("pop", "highlight", "karaoke", "typewriter") and words:
        width = {"pop": 6 if narrow else 8, "karaoke": 8 if narrow else 12}.get(style, 12 if narrow else 16)
        from app.media import zh_words

        said = mg.joined_text(words)
        chunks = mg.karaoke_chunks(words, max_chars=width, max_gap=0.35 if style == "pop" else 0.6,
                                   cuts=zh_words.subtitle_boundaries(said),
                                   phrases=zh_words.phrase_boundaries(said))
        lines = [(c["start"], c["end"], c["text"]) for c in chunks]
        if style == "karaoke":
            for start, end, text, span in mg.karaoke_spans(chunks):
                caps.append(Caption(text, start, end, mark=span, **look))
            return caps, lines
        for c in chunks:
            spans = footage_read.key_spans(c["text"]) if style in ("pop", "highlight") else ()
            caps.append(Caption(c["text"], c["start"], c["end"], mark=spans or None,
                                anim={"pop": "pop", "typewriter": "typewriter"}.get(style, ""), **look))
        return caps, lines
    if segments is None:
        lines = [(c["start"], c["end"], c["text"]) for c in mg.karaoke_chunks(words, max_chars=16)]
    else:
        lines = subtitle_lines(segments)
    for start, end, text in lines:
        caps.append(Caption(text, float(start), float(end),
                            anim="typewriter" if style == "typewriter" else "", **look))
    return caps, lines


_BANDS_FOR_TITLE = {"top": (0.04, 0.24), "upper": (0.18, 0.38), "center": (0.40, 0.60)}


def _band_without_faces(faces) -> str:
    """The title band that covers the least face (top first when free)."""
    def covered(band: str) -> float:
        a, b = _BANDS_FOR_TITLE[band]
        return sum(max(0.0, min(b, y + h) - max(a, y)) * w for _x, y, w, h in faces)
    return min(("top", "upper", "center"), key=lambda band: (covered(band) > 0.01, covered(band)))


def variant_path(out_path: Path, aspect: str) -> Path:
    """「台南美食.mp4」 in 16:9 → 「台南美食_16x9.mp4」 beside it."""
    out_path = Path(out_path)
    return out_path.with_name(f"{out_path.stem}_{aspect.replace(':', 'x')}{out_path.suffix}")


def plans_for_shapes(plan: Plan, aspects) -> list[tuple[str, Plan]]:
    """The same edit for other screen shapes (Reels 9:16, YouTube 16:9, a square post):
    a copy of the plan taken BEFORE it is rendered, since rendering adds the dressing
    it measured for its own frame. Each copy lays its words and pictures out again
    for its own frame; a picture made tall is shown whole on a blurred fill rather
    than cut to a strip."""
    import copy

    out = []
    for a in dict.fromkeys(_aspects.normalize(x) for x in aspects or []):
        if a == "original" or a == _aspects.normalize(plan.aspect):
            continue
        p = copy.deepcopy(plan)
        p.aspect = a
        if p.fit == "crop" and not p.focus and all(c.is_image for c in p.clips):
            p.fit = "blur"
        out.append((a, p))
    return out


def _on_film(point, info: dict, size: tuple[int, int], plan) -> tuple[float, float]:
    """A point of the source picture where the film shows it (cropped, or fitted
    inside the frame with bands)."""
    if plan.fit == "crop":
        return to_film(point, info, size, plan.focus)
    sw, sh = info.get("width") or size[0], info.get("height") or size[1]
    W, H = size
    scale = min(W / sw, H / sh)
    ox, oy = (W - sw * scale) / 2, (H - sh * scale) / 2
    return ((point[0] * sw * scale + ox) / W, (point[1] * sh * scale + oy) / H)


def _follow_zooms(plan, clips, infos, speeds, starts, counts, fps, size) -> list:
    """For screen recordings: ease in on each place where the screen changes, on the
    film's clock (the clip's start, trims and speed applied)."""
    from app.media import footage_read

    out = []
    for k, (clip, info, speed) in enumerate(zip(clips, infos, speeds)):
        if clip.is_image or clip.reverse:
            continue
        lo, hi = starts[k] / fps, (starts[k] + counts[k]) / fps
        end = clip.end if clip.end is not None else float("inf")
        for a, b, x, y in footage_read.focus_segments(footage_read.action_spots(clip.path)):
            if b <= clip.start or a >= end:
                continue
            t0 = lo + (max(a, clip.start) - clip.start) / speed
            t1 = min(hi, lo + (min(b, end) - clip.start) / speed)
            if t1 - t0 >= 0.8:
                # The smaller the screen sits in the frame, the further in.
                shown = min(1.0, (size[0] / size[1]) / max(0.1, (info.get("width") or 16) / (info.get("height") or 9)))
                strength = 2.5 if plan.fit == "crop" or shown > 0.8 else 5.0
                out.append(fx.Effect("zoom_follow", round(t0, 2), round(t1, 2), strength=strength,
                                     focus=_on_film((x, y), info, size, plan)))
    return out


def _beat_pulses(music: Path, music_start: float, total: float, focus=None, peaks=None) -> list:
    """A short lean-in on the music's beats, on the film's clock (the music loops from
    its start after the first pass), in BURSTS where the film peaks - not all the way
    through. Every beat for a slow tempo, every other one when fast.

    It used to pulse on every other beat from the first second to the last: 34 pulses
    in a 34 s party film, on top of hand-held footage, and the owner said the picture
    kept jumping and was uncomfortable to watch. An editor bumps the beat on the drop:
    here up to four beats after each of the film's own peaks (`peaks`, the moments the
    footage was seen or heard to peak) and the closing stretch, about one second in
    six at most."""
    from app.media import video_analysis

    try:
        found = video_analysis.beats(Path(music))
    except Exception:  # noqa: BLE001 - music the analyser cannot read gets no pulse, not a failed edit
        return []
    grid, length, bpm = found.get("beats") or [], float(found.get("duration") or 0.0), found.get("bpm") or 0
    if not grid or length <= 1.0:
        return []
    every = 2 if bpm > 110 else 1
    out, offset, first = [], -float(music_start), True
    while offset < total:
        for b in grid[::every]:
            if first and b < music_start:
                continue
            t = offset + b
            if 0.2 <= t < total - 0.3:
                out.append(fx.Effect("pulse", t, t + min(0.3, 0.8 * 60.0 / max(60.0, bpm) * every),
                                     strength=1.0, focus=focus))
        offset = (length - float(music_start)) if first else offset + length
        first = False
    windows = [(float(p) + 1.0, float(p) + 4.0) for p in (peaks or [])] + [(total * 0.82, total)]
    out = [e for e in out if any(a <= e.start < b for a, b in windows)]
    picked: list = []
    for a, b in windows:
        picked += [e for e in out if a <= e.start < b and e not in picked][:4]
    picked.sort(key=lambda e: e.start)
    return picked[:max(3, int(total / 6))]


def _zoom_cuts(words, focus, total: float) -> list:
    """Jump-cut punch-ins: each ~2-3 s of speech gets its own framing (wide, close,
    medium, closer), changing exactly where a new sentence starts - a visual change
    every couple of seconds even in one long take."""
    from app.media import motion_graphics as mg

    chunks = mg.karaoke_chunks(words, max_chars=14, max_gap=0.45)
    segments: list[list[float]] = []
    for c in chunks:
        if segments and c["start"] - segments[-1][0] < 2.2:
            segments[-1][1] = c["end"]
        else:
            segments.append([c["start"], c["end"]])
    pattern = (0.0, 1.0, 0.45, 1.35)
    out = []
    for i, (a, b) in enumerate(segments):
        nxt = segments[i + 1][0] if i + 1 < len(segments) else total
        if pattern[i % 4] > 0:
            out.append(fx.Effect("zoom_cut", a, max(b, nxt), strength=pattern[i % 4], focus=focus))
    return out


def _sound_events(plan: Plan, overlaps, starts, fps: int, dressing) -> list:
    """Where a sound belongs: a whoosh under each moving transition, an impact under
    the opening title, a swish on each punch-in and flash, and whatever the
    storyboard's beats asked for (pop / impact / tick / ding)."""
    events = []
    for k, (kind, lap) in enumerate(overlaps):
        if kind == "none" or k + 1 >= len(starts):
            continue
        at = (starts[k + 1] + lap / 2) / fps
        soft = kind in ("crossfade", "blur", "fade_black", "light_leak", "dreamy", "burn", "ripple")
        events.append((at, "swish" if soft else "whoosh"))
    if plan.title:
        events.append((0.05, "impact"))
    for e in plan.effects:
        kind = getattr(e, "kind", "")
        if kind in ("zoom_punch", "flash", "glitch", "rgb_split"):
            events.append((e.start, "swish"))
        elif kind == "confetti":
            events.append((e.start, "pop"))
        elif kind == "sparkle":
            events.append((e.start, "ding"))
    if dressing:
        events += dressing["sfx"]
    events += [tuple(e) for e in plan.sfx]
    return events


def _loud_peaks(sound, n_samples: int, total: float, *, spacing: float = 4.0) -> list[float]:
    """The film's loudest jumps (a drop, a cheer), a few seconds apart - where a flash
    belongs in a montage."""
    import numpy as np

    step = SAMPLE_RATE // 4
    n = n_samples // step
    if n < 8:
        return []
    env = np.array([float(np.abs(np.asarray(sound[:, i * step:(i + 1) * step])).mean()) for i in range(n)])
    rise = np.maximum(0.0, np.diff(env, prepend=env[0]))
    if rise.max() <= 0:
        return []
    order = np.argsort(-rise)
    picked: list[float] = []
    for i in order[: n]:
        if rise[i] < 0.5 * rise.max() or len(picked) >= max(1, int(total // 6)):
            break
        t = i * step / SAMPLE_RATE
        if all(abs(t - p) >= spacing for p in picked) and 0.5 < t < total - 0.5:
            picked.append(t)
    return sorted(picked)


def _words_on_timeline(clips, infos, speeds, starts, counts, fps, known_words) -> Optional[list]:
    """Each clip's source words at their place in the finished film; None when any
    clip with sound has no known words (then the finished sound is listened to)."""
    out = []
    for k, (clip, info, speed) in enumerate(zip(clips, infos, speeds)):
        if clip.is_image or not info.get("has_audio"):
            continue
        words = known_words(clip.path)
        if words is None:
            return None
        lo, hi = starts[k] / fps, (starts[k] + counts[k]) / fps
        end = clip.end if clip.end is not None else float("inf")
        for s, e, w in words:
            s, e = float(s), float(e)
            # A word only grazed by the cut (the padding around a kept word) is not in it.
            if min(e, end) - max(s, clip.start) < 0.5 * max(0.01, e - s):
                continue
            t0 = lo + (max(s, clip.start) - clip.start) / speed
            t1 = min(hi, lo + (min(e, end) - clip.start) / speed)
            if t1 > t0:
                out.append((round(t0, 3), round(t1, 3), w))
    return out


_DUCK_WINDOW = 2400                         # 50 ms


def _live_moments(plan: "Plan", on_film, own_sound, total: float) -> list[tuple[float, float]]:
    """Where the film's OWN sound should be heard over the music: the laughs, cheers and
    reveals the footage was seen to have, and the stretches where its own sound jumps
    well above itself (the room roaring). High-view party edits let those through; the
    music used to cover them from first frame to last."""
    import numpy as np

    spans = []
    for m in plan.moments or []:
        if m.get("kind") in ("laugh", "cheer", "toast", "prize", "reveal", "talk") and float(m.get("energy", 0)) >= 7:
            for t in on_film(m["path"], m["t"])[:1]:
                spans.append((max(0.0, t - 0.3), min(total, t + 1.8)))
    if own_sound is not None and plan.original_volume > 0:
        try:
            mono = np.asarray(own_sound).mean(axis=0)
            win = SAMPLE_RATE // 2
            levels = np.array([float(np.sqrt(np.mean(mono[i:i + win] ** 2)))
                               for i in range(0, max(0, mono.shape[0] - win), win)])
            if levels.size >= 8:
                loud = levels > max(1e-4, np.median(levels) * 2.2)
                for i in np.flatnonzero(loud):
                    spans.append((i * 0.5, min(total, i * 0.5 + 1.0)))
        except Exception:  # noqa: BLE001
            pass
    spans.sort()
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1] + 0.3:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged[:12]


def _highlight_gain(spans, n_samples: int):
    """Per 50 ms window, how loud the music may be: down to a third over each live
    span, with soft edges; None when there is none."""
    import numpy as np

    if not spans:
        return None
    n_win = n_samples // _DUCK_WINDOW + 1
    gain = np.ones(n_win, dtype=np.float32)
    per_s = SAMPLE_RATE / _DUCK_WINDOW
    for a, b in spans:
        gain[int(a * per_s):int(b * per_s) + 1] = 0.35
    soft = max(1, int(0.3 * per_s))
    padded = np.pad(gain, soft, mode="edge")
    return np.convolve(padded, np.ones(soft) / soft, "same")[soft:-soft].astype(np.float32)


def _duck_gain(path: Path, n_samples: int):
    """Per 50 ms of film, how loud the music may be: lowered (with soft edges) while
    the narration speaks, full in its pauses."""
    import numpy as np

    n_win = n_samples // _DUCK_WINDOW + 1
    energy = np.zeros(n_win, dtype=np.float64)
    pos = 0
    for pcm in _audio_chunks(path):
        power = (pcm.astype(np.float64) ** 2).mean(axis=0)
        idx = (pos + np.arange(power.size)) // _DUCK_WINDOW
        keep = idx < n_win
        energy += np.bincount(idx[keep], weights=power[keep], minlength=n_win)[:n_win]
        pos += power.size
        if pos >= n_samples:
            break
    speaking = np.sqrt(energy / _DUCK_WINDOW) > 0.012
    hold = int(0.35 * SAMPLE_RATE / _DUCK_WINDOW)
    speaking = np.convolve(speaking.astype(np.float32), np.ones(2 * hold + 1), "same") > 0
    gain = 1.0 - 0.65 * speaking.astype(np.float32)
    soft = max(1, int(0.25 * SAMPLE_RATE / _DUCK_WINDOW))
    padded = np.pad(gain, soft, mode="edge")
    return np.convolve(padded, np.ones(soft) / soft, "same")[soft:-soft].astype(np.float32)


def _write_speech_wav(sound, path: Path) -> None:
    """Mono 16 kHz WAV of the assembled sound, written in pieces."""
    import wave

    import numpy as np

    n = sound.shape[1]
    step = SAMPLE_RATE * 30
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16_000)
        for a in range(0, n, step):
            mono = np.asarray(sound[:, a:a + step]).mean(axis=0)
            idx = np.arange(0, mono.shape[0], SAMPLE_RATE / 16_000)
            pcm = np.interp(idx, np.arange(mono.shape[0]), mono)
            w.writeframes((np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes())


def _remove_tree(folder: Path) -> None:
    import shutil

    for _ in range(3):
        try:
            shutil.rmtree(folder)
            return
        except OSError:
            import time

            time.sleep(0.2)


def _encoder_preset(total_seconds: float) -> str:
    return "veryfast" if total_seconds <= 600 else "superfast"


def _render(plan: Plan, clips, infos, speeds, counts, overlaps, size, fps, n_frames, total,
            captions, sound, n_samples, out_path: Path, progress,
            checks: Optional[dict] = None) -> int:
    import av
    import numpy as np

    from app.media import motion_graphics as mg

    out = av.open(str(out_path), "w")
    k = 0
    try:
        vstream = out.add_stream("libx264", rate=fps)
        vstream.width, vstream.height = size
        vstream.pix_fmt = "yuv420p"
        vstream.options = {"crf": "21", "preset": _encoder_preset(total)}
        vstream.thread_type = "AUTO"
        astream = None
        if sound is not None:
            astream = out.add_stream("aac", rate=SAMPLE_RATE, layout="stereo")
            astream.bit_rate = 160_000
        audio_written = 0
        chunk = 1024

        def write_audio_until(seconds: float) -> None:
            nonlocal audio_written
            if astream is None:
                return
            goal = min(n_samples, int(seconds * SAMPLE_RATE))
            while audio_written + chunk <= goal or (goal == n_samples and audio_written < goal):
                part = np.ascontiguousarray(sound[:, audio_written:audio_written + chunk])
                frame = av.AudioFrame.from_ndarray(part, format="fltp", layout="stereo")
                frame.sample_rate = SAMPLE_RATE
                frame.pts = audio_written
                frame.time_base = Fraction(1, SAMPLE_RATE)
                for packet in astream.encode(frame):
                    out.mux(packet)
                audio_written += part.shape[1]

        W, H = size
        boundaries = []
        acc = 0
        for i, count in enumerate(counts[:-1]):
            acc += count - overlaps[i][1]
            boundaries.append((acc, overlaps[i][0]))
        half = max(1, int(round(plan.transition_seconds * fps / 2)))
        title = bool(plan.title)
        title_style = plan.title_style if plan.title_style in mg.TITLE_STYLES else "fade"
        logo = (_logo_layer(str(plan.watermark), W, H, plan.watermark_position,
                            float(plan.watermark_opacity)) if plan.watermark is not None else None)
        thirds = [(lt, lt.until(total)) for lt in plan.lower_thirds if getattr(lt, "name", "")]
        effects = [e for e in plan.effects if getattr(e, "kind", "") in fx.EFFECTS
                   and e.kind != "countdown"]
        insets = _Insets(plan.overlays, W, H, fps, total)
        bar = _rgb(plan.progress_bar) if plan.progress_bar else None
        bar_h = max(4, H // 160) // 2 * 2
        # Self-check: a hard cut that lands on a black picture (outside a fade) is a flash.
        watch = {}                                  # frame -> the cut it sits beside
        for (b, kind), (_k, lap) in zip(boundaries, overlaps):
            if lap == 0 and kind != "fade_black" and plan.fade_in * fps < b < n_frames - plan.fade_out * fps:
                watch[b - 1] = watch[b] = b

        def put_moving(target, t: float, yuv: bool) -> None:
            """The title move and the name bars, onto either picture form."""
            if title and t < plan.title_seconds:
                lift_ = ()
                if plan.title_size == "hook":
                    # Its letters come in, gleam, ripple once and lift away; how they
                    # come in differs from film to film (chosen from the title itself).
                    entrance = mg.HOOK_ENTRANCES[sum(map(ord, plan.title)) % len(mg.HOOK_ENTRANCES)]
                    pose = mg.hook_title_motion(entrance, t, plan.title_seconds, len(plan.title))
                    lift_ = pose["lift"]
                    g0 = pose["gleam_at"]
                    gleam = int((t - g0) / 0.6 * text_fx.SHINE_STEPS) if g0 <= t < g0 + 0.6 else -1
                else:
                    pose = mg.title_pose(title_style, t, plan.title_seconds, len(plan.title))
                    gleam = -1
                if pose["alpha"] > 0:
                    shown = (plan.title[:plan.title_break] + "\n" + plan.title[plan.title_break:]
                             if 0 < plan.title_break < len(plan.title) and plan.title_size == "hook"
                             else plan.title)
                    layer = _text_layer(shown, W, H, plan.title_position or "top", plan.title_size or "large",
                                        plan.title_color or "white", False, None, pose["reveal"],
                                        pose["scale"], "yellow", plan.font, plan.text_style or "",
                                        plan.accent, "center", False, "", lift_, gleam)
                    dy = int(pose["dy"] * H)
                    if yuv:
                        fx.put_yuv_layer(target, H, layer[2], pose["alpha"], dy=dy)
                    else:
                        fx.put_layer(target, layer[0], layer[1], pose["alpha"], dy=dy)
            for lt, end in thirds:
                if lt.start <= t < end:
                    layer = mg.lower_third_layer(lt.name, lt.title, W, H, _rgb(lt.color))
                    dx, alpha = mg.lower_third_pose(lt, t, end, W)
                    if yuv:
                        fx.put_yuv_layer(target, H, layer[2], alpha, dx=dx)
                    else:
                        fx.put_layer(target, layer[0], layer[1], alpha, dx=dx)

        def moving_parts(t: float) -> bool:
            """Effects and insets on screen at `t`."""
            return insets.on(t) or any(e.start <= t < e.until(total) for e in effects)

        def needs_rgb(t: float) -> bool:
            """Insets and colour effects need an RGB copy; a camera move alone (zoom
            cuts, punch-ins, shake) is done on the encoder's own planes."""
            return insets.on(t) or any(e.start <= t < e.until(total) and e.kind not in fx.CAMERA_EFFECTS
                                       for e in effects)

        def put_bar_yuv(arr, t: float) -> None:
            width = int(W * min(1.0, t / max(1e-6, total))) // 2 * 2
            if width <= 0:
                return
            Yp, Up, Vp = fx.planes(arr, H)
            r, g, b = (c / 255 for c in bar)
            Yp[H - bar_h:H, :width] = int(16 + 65.481 * r + 128.553 * g + 24.966 * b)
            Up[(H - bar_h) // 2:H // 2, :width // 2] = int(128 - 37.797 * r - 74.203 * g + 112.0 * b)
            Vp[(H - bar_h) // 2:H // 2, :width // 2] = int(128 + 112.0 * r - 93.786 * g - 18.214 * b)

        def drawn_on(t: float) -> bool:
            if logo is not None or (title and t < plan.title_seconds) or bar is not None:
                return True
            if moving_parts(t):
                return True
            if any(lt.start <= t < end for lt, end in thirds):
                return True
            if plan.fade_in > 0 and t < plan.fade_in or plan.fade_out > 0 and total - t < plan.fade_out:
                return True
            if any(b - half <= k < b + half for b, kind in boundaries if kind == "fade_black"):
                return True
            if any(c.start <= t < (c.end if c.end is not None else total + 1) for c in captions):
                return True
            return any(s.start <= t < (s.end if s.end is not None else total + 1) for s in plan.stickers)

        def as_array(frame):
            return frame.to_ndarray(format="rgb24") if not isinstance(frame, np.ndarray) else frame

        def stickers_at(t: float) -> bool:
            return any(s.start <= t < (s.end if s.end is not None else total) for s in plan.stickers)

        def dim_at(t: float) -> float:
            dim = 1.0
            if plan.fade_in > 0 and t < plan.fade_in:
                dim = min(dim, t / plan.fade_in)
            if plan.fade_out > 0 and total - t < plan.fade_out:
                dim = min(dim, (total - t) / plan.fade_out)
            for b, kind in boundaries:
                if kind == "fade_black" and abs(k - b + 0.5) < half:
                    dim = min(dim, abs(k - b + 0.5) / half)
            return dim

        def finish(frame) -> None:
            nonlocal k
            t = k / fps
            if not isinstance(frame, np.ndarray) and drawn_on(t) and not stickers_at(t) \
                    and not needs_rgb(t):
                # Text, logo, fades and camera moves straight onto the encoder's picture.
                arr = frame.to_ndarray().copy()
                if effects:
                    scale, dx, dy = fx.camera_pose(fx.active_effects(effects, t, total), t, total)
                    if abs(scale - 1) > 1e-3 or abs(dx) > 1e-4 or abs(dy) > 1e-4:
                        fx.camera_yuv(arr, H, scale, dx, dy)
                dim = dim_at(t)
                if dim < 1.0:
                    fx.dim_yuv(arr, H, max(0.0, dim))
                put_moving(arr, t, True)
                for cap_ in captions:
                    end = cap_.end if cap_.end is not None else total + 1
                    if cap_.start <= t < end:
                        _put_caption_yuv(arr, H, W, cap_, t, end)
                if logo is not None:
                    fx.put_yuv_layer(arr, H, logo[2])
                if bar is not None:
                    put_bar_yuv(arr, t)
                vf = av.VideoFrame.from_ndarray(arr, format="yuv420p")
            elif isinstance(frame, np.ndarray) or drawn_on(t):
                img = np.array(as_array(frame), copy=True)
                if effects:
                    img = fx.apply_effects(img, effects, t, total, k, stage="camera")
                insets.put(img, t)
                if effects:
                    img = np.ascontiguousarray(fx.apply_effects(img, effects, t, total, k, stage="finish"))
                dim = 1.0
                if plan.fade_in > 0 and t < plan.fade_in:
                    dim = min(dim, t / plan.fade_in)
                if plan.fade_out > 0 and total - t < plan.fade_out:
                    dim = min(dim, (total - t) / plan.fade_out)
                for b, kind in boundaries:
                    if kind == "fade_black" and abs(k - b + 0.5) < half:
                        dim = min(dim, abs(k - b + 0.5) / half)
                if dim < 1.0:
                    img = (img * max(0.0, dim)).astype(np.uint8)
                put_moving(img, t, False)
                for cap_ in captions:
                    end = cap_.end if cap_.end is not None else total + 1
                    if cap_.start <= t < end:
                        _put_caption(img, cap_, t, end)
                for st in plan.stickers:
                    end = st.end if st.end is not None else total
                    if st.start <= t < end:
                        fx.put_sticker(img, st, t, end)
                if logo is not None:
                    fx.put_layer(img, logo[0], logo[1])
                if bar is not None:
                    width = int(W * min(1.0, t / max(1e-6, total)))
                    img[H - bar_h:H, :width] = bar
                vf = av.VideoFrame.from_ndarray(img, format="rgb24").reformat(format="yuv420p")
            else:
                vf = frame
            # Frames from a filter graph carry their source's time base; arrays carry
            # none. Mixed, the encoder rescaled them differently and the muxer refused
            # the out-of-order result. Every frame is stamped on the film's own clock.
            vf.time_base = Fraction(1, fps)
            vf.pts = k
            if checks is not None and k in watch:
                at = round(watch[k] / fps, 2)
                if at not in checks["black_cuts"] and float(vf.to_ndarray()[:H].mean()) < 20:
                    checks["black_cuts"].append(at)
            for packet in vstream.encode(vf):
                out.mux(packet)
            k += 1
            write_audio_until(k / fps)
            if progress and k % (fps * 5) == 0:
                progress(min(1.0, k / n_frames))

        # Two queues, never one: the frames carried IN from the previous clip, and the
        # frames this clip saves to cross into the next. With one queue a clip's own
        # saved frame was taken back by its next frame as a 「none」 transition - every
        # other tail frame was dropped, one frame was left to cross with, and every
        # overlapping transition (crossfade, zoom, the ported gl ones) played as a hard cut.
        held: deque = deque()
        for i, (clip, info, count, speed) in enumerate(zip(clips, infos, counts, speeds)):
            if k >= n_frames:
                break
            in_kind, in_lap = overlaps[i - 1] if i > 0 else ("none", 0)
            keep = overlaps[i][1] if i < len(overlaps) else 0
            carried, held = held, deque()
            frames = _clip_frames(clip, info, count, speed, fps, size, plan)
            for j, frame in enumerate(frames):
                if k >= n_frames:
                    break
                if carried:                               # crossing into this clip
                    prev = carried.popleft()
                    finish(fx.transition(in_kind, prev, as_array(frame), (j + 1) / (in_lap + 1)))
                elif j >= count - keep:
                    held.append(as_array(frame))          # saved to cross into the next
                else:
                    finish(frame)
            while carried and k < n_frames:               # a clip shorter than its crossing
                finish(carried.popleft())
        while held and k < n_frames:
            finish(held.popleft())
        insets.close()
        for packet in vstream.encode():
            out.mux(packet)
        write_audio_until(n_frames / fps)
        if astream is not None:
            for packet in astream.encode():
                out.mux(packet)
    finally:
        out.close()
    return k


class _Insets:
    """The overlays of a film (picture in picture, split screen, green screen): each
    one's frames pulled as the film reaches it, fitted to its box once."""

    def __init__(self, overlays, W: int, H: int, fps: int, total: float):
        self.items = []
        self.W, self.H, self.fps = W, H, fps
        for ov in overlays or []:
            try:
                info = probe(ov.path)
            except VideoEditError:
                continue
            layout = ov.layout if ov.layout in fx.LAYOUTS else "bottom-right"
            box = fx.overlay_box(layout, W, H, info.get("width") or 16, info.get("height") or 9, ov.size)
            if info.get("kind") == "video":
                own = max(0.1, float(info.get("duration") or 0) - max(0.0, ov.source_start))
                default_end = ov.start + own
            else:
                default_end = total
            end = min(total, ov.end if ov.end is not None and ov.end > ov.start else default_end)
            if end <= ov.start:
                continue
            self.items.append({"ov": ov, "info": info, "box": box, "layout": layout, "end": end,
                               "frames": None, "still": None, "last": None})

    def on(self, t: float) -> bool:
        return any(it["ov"].start <= t < it["end"] for it in self.items)

    def _picture(self, it):
        import numpy as np
        from PIL import Image, ImageOps

        x, y, w, h = it["box"]
        if it["info"].get("kind") != "video":
            if it["still"] is None:
                with Image.open(it["ov"].path) as im:
                    im = ImageOps.exif_transpose(im)
                    im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
                    it["still"] = np.asarray(_cover(im, (w, h)))
            return it["still"]
        if it["frames"] is None:
            count = int(round((it["end"] - it["ov"].start) * self.fps)) + 1
            clip = Clip(it["ov"].path, start=max(0.0, it["ov"].source_start))
            it["frames"] = _video_frames(clip, it["info"], count, 1.0, self.fps, (w, h), Plan(clips=[]))
        frame = next(it["frames"], None)
        if frame is not None:
            it["last"] = frame.to_ndarray(format="rgb24")
        return it["last"]

    def put(self, img, t: float) -> None:
        for it in self.items:
            ov = it["ov"]
            if ov.start <= t < it["end"]:
                picture = self._picture(it)
                if picture is None:
                    continue
                if ov.motion == "in" and it["info"].get("kind") != "video":
                    # A cut-away still is never frozen: it pushes in while shown.
                    p = (t - ov.start) / max(0.1, it["end"] - ov.start)
                    picture = fx.camera(picture, 1.0 + 0.1 * p) if picture.shape[2] == 3 else picture
                alpha = 1.0
                if ov.fade > 0:
                    alpha = max(0.0, min(1.0, (t - ov.start) / ov.fade, (it["end"] - t) / ov.fade))
                fx.put_overlay(img, picture, it["box"], ov.chroma_key, it["layout"], alpha)

    def close(self) -> None:
        for it in self.items:
            gen = it.get("frames")
            if gen is not None:
                gen.close()


def _caption_alpha(cap: Caption, t: float, end: float) -> float:
    if not cap.fade:
        return 1.0
    return max(0.0, min(1.0, (t - cap.start) / 0.35, (end - t) / 0.35))


def _caption_move(cap: Caption, t: float, width: int, height: int) -> tuple[int, int, float]:
    """(dx, dy, alpha) of a caption coming in: slides, drops with a bounce, shakes on
    landing, flickers like a fault. Easing after Robert Penner's curves (the same ones
    pytweening ships, BSD) and pycaps' entrance timings (MIT): about a third of a second."""
    import math

    since = max(0.0, t - cap.start)
    if cap.anim == "rise" and since < 0.32:
        k = 1 - (1 - since / 0.32) ** 3
        return 0, int(round(height * 0.05 * (1 - k))), k
    if cap.anim == "slide" and since < 0.3:
        k = 1 - 2 ** (-10 * since / 0.3)
        return int(round(width * 0.3 * (1 - k))), 0, min(1.0, since / 0.12)
    if cap.anim == "drop" and since < 0.5:
        x = since / 0.5
        # Penner easeOutBounce
        if x < 1 / 2.75:
            k = 7.5625 * x * x
        elif x < 2 / 2.75:
            x -= 1.5 / 2.75
            k = 7.5625 * x * x + 0.75
        elif x < 2.5 / 2.75:
            x -= 2.25 / 2.75
            k = 7.5625 * x * x + 0.9375
        else:
            x -= 2.625 / 2.75
            k = 7.5625 * x * x + 0.984375
        return 0, int(round(-height * 0.12 * (1 - k))), 1.0
    if cap.anim == "shake" and since < 0.4:
        amp = width * 0.012 * (1 - since / 0.4)
        return int(round(amp * math.sin(since * 70))), 0, 1.0
    if cap.anim == "flicker" and since < 0.28:
        on = int(since * 30) % 3 != 1
        return int(round(width * 0.01 * math.sin(since * 120))), 0, 1.0 if on else 0.15
    return 0, 0, 1.0


def _caption_pose(cap: Caption, t: float) -> tuple[float, Optional[int]]:
    """(scale, characters shown) of a moving caption at film time `t`. A pop caption
    bounces in over a fifth of a second (overshoot, settle); a typewriter one writes
    itself at about 18 characters a second. Scales are stepped so the drawn layers
    stay few and cached."""
    since = max(0.0, t - cap.start)
    if cap.anim == "zoom" and since < 0.3:
        k = 1 - 2 ** (-10 * since / 0.3)
        return round(max(0.3, 0.3 + 0.7 * k) * 20) / 20, None
    if cap.anim == "pop" and since < 0.22:
        from app.media import motion_graphics as mg

        k = mg._ease_out_back(since / 0.22)
        return round(max(0.55, 0.55 + 0.45 * k) * 20) / 20, None
    if cap.anim == "slam" and since < 0.18:
        # Big words slam in from larger and settle (a callout landing on an impact).
        k = since / 0.18
        return round((1.7 - 0.7 * (1 - (1 - k) ** 3)) * 20) / 20, None
    if cap.anim == "typewriter":
        shown = int(since * 18) + 1
        return 1.0, (shown if shown < len(cap.text) else None)
    return 1.0, None


def _letters(cap: Caption, t: float, reveal):
    """(characters shown, per-character lift, shine step) of a caption at film time `t`.

    「stagger」: the letters drop in one after another (each falls about half its height
    and settles in a sixth of a second, 45 ms apart); 「wave」: all shown, a soft rise
    runs through them once. A shining caption gets a gleam across it after it lands.
    Lifts are rounded to steps of 10 so the drawn layers stay few and cached."""
    import math

    since = max(0.0, t - cap.start)
    n = len(cap.text)
    lift: tuple = ()
    if cap.anim == "stagger" and since < 0.045 * n + 0.2:
        shown = int(since / 0.045) + 1
        reveal = shown if shown < n else None
        lift = tuple(int(round(-50 * (1 - min(1.0, max(0.0, (since - i * 0.045) / 0.16))) ** 2 / 10)) * 10
                     for i in range(min(n, shown)))
        lift = lift if any(lift) else ()
    elif cap.anim == "wave" and since < 0.04 * n + 0.35:
        lift = tuple(int(round(-22 * math.sin(math.pi * min(1.0, max(0.0, (since - i * 0.04) / 0.35))) / 10)) * 10
                     for i in range(n))
        lift = lift if any(lift) else ()
    shine = -1
    if cap.shine:
        landed = 0.045 * n + 0.2 if cap.anim == "stagger" else 0.3
        k = (since - landed) / 0.6
        if 0.0 <= k < 1.0:
            from app.media import text_fx

            shine = int(k * text_fx.SHINE_STEPS)
    return reveal, lift, shine


def _put_caption_yuv(arr, height: int, width: int, cap: Caption, t: float, end: float) -> None:
    scale, reveal = _caption_pose(cap, t)
    reveal, lift, shine = _letters(cap, t, reveal)
    dx, dy, alpha = _caption_move(cap, t, width, height)
    _layer, _box, yuv = _text_layer(cap.text, width, height, cap.position, cap.size,
                                    cap.color, cap.box, cap.mark, reveal, scale, cap.accent or "yellow",
                                    cap.font, cap.style, cap.accent, cap.align, cap.mark_box, cap.mark_look,
                                    lift, shine)
    fx.put_yuv_layer(arr, height, yuv, _caption_alpha(cap, t, end) * alpha, dx, dy)


def _put_caption(img, cap: Caption, t: float, end: float) -> None:
    scale, reveal = _caption_pose(cap, t)
    reveal, lift, shine = _letters(cap, t, reveal)
    dx, dy, alpha = _caption_move(cap, t, img.shape[1], img.shape[0])
    layer, box, _yuv = _text_layer(cap.text, img.shape[1], img.shape[0], cap.position, cap.size,
                                   cap.color, cap.box, cap.mark, reveal, scale, cap.accent or "yellow",
                                   cap.font, cap.style, cap.accent, cap.align, cap.mark_box, cap.mark_look,
                                   lift, shine)
    fx.put_layer(img, layer, box, _caption_alpha(cap, t, end) * alpha, dx, dy)
