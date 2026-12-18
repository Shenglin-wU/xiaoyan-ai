"""Design decisions taken from the content, so no two films or pictures share a template.

「我希望小言剪影片、產圖不要套版」: every film had the same white words in the same dark
box in the middle of the picture, the same subtitle bar, one font and one rotation of
transitions; every poster the same centred band. A designer decides each of those for
the piece in hand. The model decides first (font, colours, placement, text style,
transitions - all are tool arguments); what it leaves open is decided here FROM THE
CONTENT, never from a fixed default:

  * colour      - an accent taken from the picture itself (its strongest hue)
  * placement   - the calmest part of the picture: little detail, not where the eye
                  goes (spectral-residual saliency), never across a face (Windows'
                  own detector) - so words never sit on the bowl of soup or the person
  * text colour - light or dark by what is actually behind the words
  * typeface    - by the style and mood of the piece (brush for ink painting, light
                  sans for calm, heavy sans for energetic)
  * transitions, title move, camera moves - by the mood, and varied scene to scene

Fonts are the ones Windows ships for Traditional Chinese (plus any extra installed),
looked up by role, never assumed.
"""

from __future__ import annotations

import colorsys
import hashlib
import os
from functools import lru_cache
from pathlib import Path
from typing import Optional

_FONT_DIRS = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
              Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts",
              Path("/System/Library/Fonts"), Path("/Library/Fonts")]

# Typeface roles -> files to try, in order (the first one present is used).
FONTS: dict[str, tuple[tuple[str, str], ...]] = {
    "黑體": (("msjhbd.ttc", ""), ("NotoSansTC-VF.ttf", "Bold"), ("PingFang.ttc", "")),
    "細黑": (("msjhl.ttc", ""), ("msjh.ttc", ""), ("NotoSansTC-VF.ttf", "Light"), ("PingFang.ttc", "")),
    "粗黑": (("NotoSansTC-VF.ttf", "Black"), ("msjhbd.ttc", ""), ("PingFang.ttc", "")),
    "明體": (("mingliu.ttc", ""), ("AdobeMingStd-Light.otf", ""), ("Songti.ttc", "")),
    "楷體": (("kaiu.ttf", ""), ("AdobeKaitiStd-Regular.otf", ""), ("Kaiti.ttc", "")),
}
FONT_ALIASES = {"sans": "黑體", "bold": "黑體", "light": "細黑", "heavy": "粗黑", "black": "粗黑",
                "serif": "明體", "song": "明體", "ming": "明體", "brush": "楷體", "kai": "楷體",
                "正黑": "黑體", "微軟正黑": "黑體", "細明": "明體", "新細明體": "明體", "標楷體": "楷體",
                "楷書": "楷體", "毛筆": "楷體", "圓體": "粗黑"}
TEXT_STYLES = ("box", "outline", "shadow", "accent", "underline", "plain",
               # effects on the letters themselves (app/media/text_fx.py)
               "variety", "neon", "gradient", "extrude", "sticker", "glow")


def _find(file_name: str) -> Optional[Path]:
    for folder in _FONT_DIRS:
        p = folder / file_name
        if p.exists():
            return p
    return None


def font_role(name: str) -> str:
    n = str(name or "").strip()
    n = FONT_ALIASES.get(n.lower(), FONT_ALIASES.get(n, n))
    return n if n in FONTS else "黑體"


def available_fonts() -> list[str]:
    return [role for role, files in FONTS.items() if any(_find(f) for f, _v in files)]


@lru_cache(maxsize=64)
def font(name: str, px: int):
    """A PIL font of the role `name` at `px`; the first installed file wins."""
    from PIL import ImageFont

    for file_name, variation in FONTS[font_role(name)]:
        path = _find(file_name)
        if path is None:
            continue
        try:
            f = ImageFont.truetype(str(path), px)
        except OSError:
            continue
        if variation:
            try:
                names = [v.decode() if isinstance(v, bytes) else v for v in f.get_variation_names()]
                if variation in names:
                    f.set_variation_by_name(variation)
            except Exception:  # noqa: BLE001 - not a variable font: its own weight
                pass
        return f
    from app.media.video_editor import _font

    return _font(px)


# ── reading the picture ─────────────────────────────────────────────────────

def _small(img, side: int = 96):
    from PIL import Image

    im = img.convert("RGB")
    im.thumbnail((side, side), Image.BILINEAR)
    return im


def as_framed(img, aspect: str):
    """The picture cut to the film's shape from its centre, as the viewer will see it
    (a landscape photo in a 9:16 film shows only its middle)."""
    from app.media import aspects

    want = aspects.value(aspect)
    if not want:
        return img
    w, h = img.size
    if w / h > want:
        cw = int(h * want)
        return img.crop(((w - cw) // 2, 0, (w - cw) // 2 + cw, h))
    ch = int(w / want)
    return img.crop((0, (h - ch) // 2, w, (h - ch) // 2 + ch))


def accent_color(img) -> str:
    """The picture's strongest colour (most common vivid hue), brightened enough to
    read on dark text bands; '' when the picture is grey."""
    import numpy as np

    a = np.asarray(_small(img), dtype=np.float32) / 255.0
    flat = a.reshape(-1, 3)
    mx, mn = flat.max(axis=1), flat.min(axis=1)
    sat = (mx - mn) / np.maximum(mx, 1e-6)
    vivid = flat[(sat > 0.4) & (mx > 0.35)]
    if len(vivid) < len(flat) * 0.03:
        return ""
    hues = np.array([colorsys.rgb_to_hsv(*p)[0] for p in vivid[:: max(1, len(vivid) // 800)]])
    counts, edges = np.histogram(hues, bins=12, range=(0, 1))
    k = int(counts.argmax())
    h = (edges[k] + edges[k + 1]) / 2
    r, g, b = colorsys.hsv_to_rgb(h, 0.75, 0.95)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


_BANDS = {"top": (0.06, 0.30), "center": (0.36, 0.64), "bottom": (0.66, 0.92)}


def busy(img, band: str) -> float:
    """How much detail is in a horizontal band of the picture (edge energy, 0..~1)."""
    import numpy as np

    g = np.asarray(_small(img, 160).convert("L"), dtype=np.float32) / 255.0
    h = g.shape[0]
    a, b = _BANDS.get(band, _BANDS["bottom"])
    part = g[int(h * a):max(int(h * a) + 2, int(h * b))]
    dx = np.abs(np.diff(part, axis=1)).mean()
    dy = np.abs(np.diff(part, axis=0)).mean()
    return float(dx + dy)


@lru_cache(maxsize=32)
def _saliency_of(key: bytes, w: int, h: int):
    """Spectral-residual saliency (Hou & Zhang 2007) of a 64x64 grey picture: where the
    eye goes - the dish, the person - as opposed to merely detailed (shelves, leaves)."""
    import numpy as np
    from PIL import Image, ImageFilter

    g = np.frombuffer(key, dtype=np.uint8).reshape(h, w).astype(np.float64)
    spec = np.fft.fft2(g)
    amp, phase = np.log(np.abs(spec) + 1e-8), np.angle(spec)
    pad = np.pad(amp, 1, mode="edge")
    mean = sum(pad[i:i + h, j:j + w] for i in range(3) for j in range(3)) / 9.0
    sal = np.abs(np.fft.ifft2(np.exp((amp - mean) + 1j * phase))) ** 2
    sal = sal / (sal.max() or 1.0) * 255
    blurred = Image.fromarray(sal.astype(np.uint8)).filter(ImageFilter.GaussianBlur(3))
    out = np.asarray(blurred, dtype=np.float64)
    return out / (out.max() or 1.0)


def salient(img, band: str) -> float:
    """How much of what the eye goes to lies in that band (0..1)."""
    from PIL import Image

    g = img.convert("L").resize((64, 64), Image.BILINEAR)
    sal = _saliency_of(g.tobytes(), 64, 64)
    a, b = _BANDS.get(band, _BANDS["bottom"])
    return float(sal[int(64 * a):max(int(64 * a) + 1, int(64 * b))].mean())


def subject_box(img) -> Optional[tuple]:
    """The picture's main subject (the dish, the piggy bank, the product) as a box of
    fractions (x, y, w, h): the largest region the eye goes to. None for a picture with
    no clear subject."""
    import cv2
    import numpy as np
    from PIL import Image

    g = img.convert("L").resize((64, 64), Image.BILINEAR)
    sal = np.array(_saliency_of(g.tobytes(), 64, 64))
    sal[:4], sal[-4:], sal[:, :4], sal[:, -4:] = 0, 0, 0, 0     # the transform rings at the edges
    sal = cv2.GaussianBlur(sal, (0, 0), 2.5)
    mask = (sal >= float(np.percentile(sal, 88))).astype(np.uint8)
    n, labels, stats, cents = cv2.connectedComponentsWithStats(mask)
    if n <= 1:
        return None
    # The biggest region, favouring the middle (where a subject is framed).
    weight = [stats[i, cv2.CC_STAT_AREA] * (1.2 - min(1.0, np.hypot(*(cents[i] / 64 - 0.5)) * 1.6))
              for i in range(1, n)]
    k = 1 + int(np.argmax(weight))
    x, y, w, h, area = (int(v) for v in stats[k])
    if area < 12 or area > 64 * 64 * 0.6:
        return None                                    # a speck, or the whole picture
    # A subject stands out from what is around it; in a flat or evenly textured
    # picture the transform still lights something up, and that is not a subject.
    rgb = np.asarray(img.convert("RGB").resize((64, 64), Image.BILINEAR), dtype=np.float32)
    inside = labels == k
    if float(np.abs(rgb[inside].mean(axis=0) - rgb[~inside].mean(axis=0)).max()) < 12.0:
        return None
    return (x / 64, y / 64, w / 64, h / 64)


def faces_in(img) -> list:
    """Face boxes as fractions (x, y, w, h) of the picture, by Windows' own detector;
    [] when none are found or the detector cannot run here."""
    try:
        from app.media import face_blur

        found = face_blur.detect([_small(img, 960)])
    except Exception:  # noqa: BLE001
        return []
    if not found:
        return []
    sw, sh = _small(img, 960).size
    return [(x / sw, y / sh, w / sw, h / sh) for x, y, w, h in found[0]]


def faces_in_many(images: list) -> list:
    """faces_in for several pictures in ONE call of the detector (about a second)."""
    try:
        from app.media import face_blur

        smalls = [_small(im, 960) for im in images]
        found = face_blur.detect(smalls) if smalls else []
    except Exception:  # noqa: BLE001
        found = None
    if not found:
        return [[] for _ in images]
    return [[(x / s.width, y / s.height, w / s.width, h / s.height) for x, y, w, h in boxes]
            for s, boxes in zip(smalls, found)]


def _covers_a_face(band: str, faces) -> bool:
    a, b = _BANDS.get(band, _BANDS["bottom"])
    return any(fy < b and fy + fh > a for _fx, fy, _fw, fh in faces or [])


def band_cost(img, band: str, faces=None) -> float:
    """What words in that band would cost the picture: detail they sit on, what the
    eye goes to there, and above all a face."""
    cost = busy(img, band) + 0.2 * salient(img, band)
    if _covers_a_face(band, faces):
        cost += 1.0
    return cost


def calm_position(img, avoid: tuple = (), prefer: tuple = ("top", "bottom", "center"), faces=None) -> str:
    """Where words disturb the picture least: little detail, not where the eye goes,
    never across a face."""
    best, best_score = "top", 1e9
    for band in prefer:
        if band in avoid:
            continue
        score = band_cost(img, band, faces)
        if score < best_score:
            best, best_score = band, score
    return best


def keep_or_move(img, wanted: str, calm: str, faces=None) -> str:
    """A position the model asked for, unless the words there would cross a face or
    sit on far more of the picture than the calm band: then the calm band."""
    if wanted == calm or img is None:
        return wanted
    if _covers_a_face(wanted, faces) and not _covers_a_face(calm, faces):
        return calm
    return calm if band_cost(img, wanted, faces) > 1.3 * max(1e-6, band_cost(img, calm, faces)) else wanted


def light_behind(img, band: str) -> bool:
    """True when the picture behind that band is light (dark words read better)."""
    import numpy as np

    g = np.asarray(_small(img, 96).convert("L"), dtype=np.float32)
    h = g.shape[0]
    a, b = _BANDS.get(band, _BANDS["bottom"])
    return float(g[int(h * a):max(int(h * a) + 1, int(h * b))].mean()) > 150


def contrast_on(rgb: tuple) -> tuple:
    """Black or white, whichever reads on `rgb`."""
    r, g, b = rgb[:3]
    return (20, 20, 20) if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else (255, 255, 255)


# ── decisions by style and mood ─────────────────────────────────────────────

_MOOD_TRANSITIONS = {
    # Simple, motivated ones only (see video_effects.SCENE_POOL); every cut of a
    # production is a change of scene, so hard cuts are in the mix too.
    "energetic": ["none", "whip_left", "zoom", "none", "whip_up"],
    "cheerful": ["none", "whip_left", "crossfade", "zoom", "slide_up"],
    "warm": ["crossfade", "blur", "slide_up"],
    "emotional": ["crossfade", "fade_black", "blur"],
    "lofi": ["crossfade", "blur", "fade_black"],
    "tech": ["none", "wipe", "whip_left", "glitch"],
}
_MOOD_TITLE = {"energetic": "zoom", "cheerful": "slide_up", "warm": "fade", "emotional": "fade",
               "lofi": "typewriter", "tech": "typewriter"}
_STYLE_FONT = {"ink": "楷體", "watercolor": "細黑", "anime": "粗黑", "cartoon": "粗黑", "3d": "黑體",
               "illustration": "黑體", "cinematic": "明體", "photo": "黑體", "poster": "粗黑"}
_MOOD_FONT = {"emotional": "明體", "lofi": "細黑", "energetic": "粗黑", "tech": "黑體"}
_MOOD_TEXT = {"energetic": "accent", "cheerful": "accent", "tech": "underline", "emotional": "shadow",
              "lofi": "shadow", "warm": "shadow"}


def seed(*parts) -> int:
    return int(hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:8], 16)


def transitions_for(mood: str, n_cuts: int, key: str) -> list[str]:
    """A transition per cut, from the kinds that suit the mood, in an order of this film's own."""
    kinds = list(_MOOD_TRANSITIONS.get(mood, _MOOD_TRANSITIONS["warm"]))
    s = seed(key)
    kinds = kinds[s % len(kinds):] + kinds[:s % len(kinds)]
    return [kinds[i % len(kinds)] for i in range(max(1, n_cuts))]


CAPTION_LOOKS = ("box", "color", "underline", "card")
LOOK_ZH = {"box": "正在說的字有色塊", "color": "正在說的字變色", "underline": "正在說的字加底線",
           "card": "字幕放在白底卡片上、正在說的字變色（畫面太雜，卡片才看得清楚）"}


_ASKS_FOR_COLOUR_RE = __import__("re").compile(
    r"卡拉\s*ok|karaoke|上色|變色|跳色|高亮|highlight|螢光|逐字亮|字.{0,4}亮起來", __import__("re").I)
_DECLINES_COLOUR_RE = __import__("re").compile(r"(?:不要|不用|別|不想|取消|去掉|拿掉)\s*.{0,6}(?:跳色|變色|上色|高亮|卡拉)")


def owner_asked_for_colour(text: str = "") -> bool:
    """Words change colour in subtitles only when the owner's own words ask for it
    (owner, 2026-10-26: 「未來生成影片的文字都不要跳色」). The model choosing a karaoke or
    highlight style by itself does not count."""
    if not text:
        from app.agent import turn_context

        text = turn_context.owner_text()
    return bool(_ASKS_FOR_COLOUR_RE.search(text or "")) and not _DECLINES_COLOUR_RE.search(text or "")


_ASKS_FOR_BACKING_RE = __import__("re").compile(
    r"底色|色塊|字卡|底框|加框|背景框|黑底|白底|半透明.{0,3}底|字.{0,3}(?:背景|底)")
_DECLINES_BACKING_RE = __import__("re").compile(r"(?:不要|不用|別|不想|取消|去掉|拿掉)\s*.{0,6}(?:底色|色塊|字卡|底框|背景|框)")
BACKED_STYLES = ("box", "accent", "card")


def owner_asked_for_backing(text: str = "") -> bool:
    """A box or block behind the words only when the owner's own words ask for it (owner:
    「文字為什麼一直會有背景色」). A style the model picked does not count: a house-buying
    film came back with its title on a navy block and every subtitle on a grey card."""
    if not text:
        from app.agent import turn_context

        text = turn_context.owner_text()
    return bool(_ASKS_FOR_BACKING_RE.search(text or "")) and not _DECLINES_BACKING_RE.search(text or "")


_ASKS_FOR_MOTION_RE = __import__("re").compile(
    r"轉場|特效|震動|晃動|抖動|閃光|閃白|甩|衝擊|放大縮小|跟著節奏|節奏感|動感|跳切|推近|拉近|運鏡|"
    r"zoom|glitch|whip|punch|shake|pulse", __import__("re").I)
_DECLINES_MOTION_RE = __import__("re").compile(
    r"(?:不要|不用|別|不想|取消|去掉|拿掉|少一點|太多)\s*.{0,6}(?:轉場|特效|震動|晃|抖|閃|跳|動)|亂跳|一直跳|跳動")


def owner_asked_for_motion(text: str = "") -> bool:
    """Jolting moves (punch-ins, pulses, shakes, flung transitions) only when the owner's
    own words ask for them; 「畫面不要亂跳」 is the opposite (owner, 2026-10-27)."""
    if not text:
        from app.agent import turn_context

        text = turn_context.owner_text()
    return bool(_ASKS_FOR_MOTION_RE.search(text or "")) and not _DECLINES_MOTION_RE.search(text or "")


def without_backing(style: str, asked: bool) -> str:
    """The text style with nothing behind the letters unless asked: white with a black edge."""
    return "outline" if style in BACKED_STYLES and not asked else style


def caption_look(energy: str, behind=None, key: str = "") -> str:
    """How the word being said is picked out in short-video subtitles, from the film
    itself: over a busy picture a light card (it must stay readable), a lively film
    the accent block, a calm one an underline, the rest the word in colour - with the
    film's own seed choosing between two that suit, so two films of the same kind do
    not look stamped from one template."""
    # No background behind the words unless asked for (owner, 2026-10-09: 「文字為什麼一直
    # 會有背景色」): the letters carry their own effect (text_fx) and read on a busy
    # picture by themselves, so the said word is picked out in colour or underlined.
    suits = {"high": ("color", "color"), "medium": ("color", "underline"), "low": ("underline", "color"),
             "energetic": ("color", "color"), "cheerful": ("color", "underline"), "tech": ("color", "underline"),
             "calm": ("underline", "color"), "warm": ("underline", "color")}.get(energy, ("color", "underline"))
    return suits[seed(key) % 2] if key else suits[0]


def band_luma(img, where: str = "bottom") -> float:
    """Mean brightness (0..255) of the band subtitles sit in."""
    import numpy as np

    arr = np.asarray(img.convert("L"), dtype=np.float32)
    h = arr.shape[0]
    rows = {"top": arr[: h // 3], "center": arr[h // 3: 2 * h // 3]}.get(where, arr[h // 2:])
    return float(rows.mean()) if rows.size else 128.0


def title_style_for(mood: str) -> str:
    return _MOOD_TITLE.get(mood, "fade")


def font_for(style: str, mood: str) -> str:
    return _MOOD_FONT.get(mood) or _STYLE_FONT.get(style, "黑體")


def text_style_for(mood: str) -> str:
    return _MOOD_TEXT.get(mood, "shadow")


def motions_for(n: int, key: str, steady: bool = False) -> list[str]:
    """A camera move per still, never the same twice running. A steady film never
    pulls out after pushing in (in / out shot after shot read as the picture growing
    and shrinking - owner, 2026-11-02: 「一直畫面放大放小」): push-ins between pans."""
    moves = ["in", "left", "in", "right"] if steady else ["in", "left", "out", "right"]
    s = seed(key)
    step = 1 if s % 2 else 3                  # through all four, forwards or backwards
    return [moves[(s + i * step) % 4] for i in range(n)]
