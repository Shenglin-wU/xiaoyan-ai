"""小言對話球 — 台灣賈維斯 視覺(PIL,反鋸齒,per-pixel alpha)。

顏色:中心深、外面淡(深藍核心 → 外圈漸淡)。
行為:待命=靜止核心球(render_rest,不動);對話/喚醒=脈動(render_frame,呼吸+外擴環)。
所有內容都套圓形遮罩 → 邊角強制透明,絕不會出現正方形框。
"""
from __future__ import annotations

import math

from PIL import Image, ImageChops, ImageDraw, ImageFilter

# 中心深 → 外面淡
CTR = (18, 52, 150)      # 中心最深
MID = (58, 120, 230)
OUT = (150, 205, 255)
PALE = (205, 232, 255)   # 邊緣最淡

_MASK = {}


def _lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _vignette(img: Image.Image) -> Image.Image:
    """把 alpha 乘上一個圓形遮罩:圓內保留、邊角歸零 → 不會有方框。"""
    S = img.size[0]
    m = _MASK.get(S)
    if m is None:
        m = Image.new("L", (S, S), 0)
        d = ImageDraw.Draw(m)
        pad = int(S * 0.03)
        d.ellipse([pad, pad, S - pad, S - pad], fill=255)
        m = m.filter(ImageFilter.GaussianBlur(S * 0.02))
        _MASK[S] = m
    img.putalpha(ImageChops.multiply(img.getchannel("A"), m))
    return img


def _core(draw, cx, cy, R):
    """中心深 → 邊緣淡 的核心球;外緣 alpha 漸隱。"""
    steps = int(R)
    for r in range(steps, 0, -1):
        u = r / steps                                  # u=1 邊緣, u=0 中心
        if u > 0.6:
            col = _lerp(OUT, PALE, (u - 0.6) / 0.4)
        elif u > 0.3:
            col = _lerp(MID, OUT, (u - 0.3) / 0.3)
        else:
            col = _lerp(CTR, MID, u / 0.3)
        a = 255 if u < 0.80 else int(255 * max(0.0, (1 - u) / 0.20))
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col + (a,))


def render_rest(base: int = 168, ss: int = 3) -> Image.Image:
    """待命:靜止的深核心球 + 柔和淡暈(都在視窗內漸隱),不動。"""
    S = base * ss
    cx = cy = S / 2
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    R = base * 0.27 * ss                               # 縮小,讓外暈在視窗內就淡掉
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([cx - R * 1.3, cy - R * 1.3, cx + R * 1.3, cy + R * 1.3],
                                 fill=PALE + (60,))
    img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(R * 0.34)))
    body = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    _core(ImageDraw.Draw(body), cx, cy, R)
    img = Image.alpha_composite(img, body.filter(ImageFilter.GaussianBlur(R * 0.03)))
    return _vignette(img).resize((base, base), Image.LANCZOS)


def render_frame(base: int = 168, t: float = 0.0, ss: int = 3) -> Image.Image:
    """活躍(對話/喚醒):核心呼吸 + 外圈往外擴散淡出。`t` 0..1 為相位。"""
    S = base * ss
    cx = cy = S / 2
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    Rmax = base * 0.43 * ss
    br = (math.sin(2 * math.pi * t) + 1) / 2

    rings = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rings)
    for i in range(4):
        ph = (t + i / 4) % 1.0
        rr = Rmax * (0.28 + 0.72 * ph)
        a = int(150 * (1 - ph) ** 1.4)
        if a <= 2:
            continue
        rd.ellipse([cx - rr, cy - rr, cx + rr, cy + rr],
                   outline=_lerp(OUT, PALE, ph) + (a,), width=max(1, int(ss * 2.0 * (1 - ph) + ss)))
    img = Image.alpha_composite(img, rings.filter(ImageFilter.GaussianBlur(Rmax * 0.012)))

    coreR = Rmax * (0.42 + 0.12 * br)
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([cx - coreR * 1.3, cy - coreR * 1.3, cx + coreR * 1.3, cy + coreR * 1.3],
                                 fill=PALE + (int(55 + 35 * br),))
    img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(Rmax * 0.12)))

    body = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    _core(ImageDraw.Draw(body), cx, cy, coreR)
    img = Image.alpha_composite(img, body.filter(ImageFilter.GaussianBlur(coreR * 0.03)))
    return _vignette(img).resize((base, base), Image.LANCZOS)


def render_cycle(base: int = 168, n: int = 40) -> list[Image.Image]:
    """活躍時的一圈無縫脈動(t = 0..1)。"""
    return [render_frame(base=base, t=i / n) for i in range(n)]


# ── Live orb: a HUD around one ball ───────────────────────────────────────────
#
# The owner: 「小言球 他的動畫一點也沒有律動感」, 「我希望還是一顆球」,
# 「小言說話 外圍會波動」, 「多一點科技感，就像這張圖(同心 HUD 光環)，但中間不要有
# 大腦」, and 「我不要中間那一圈一直變形的線」. So: a lit ball on a dark disc, a
# steady ring that brightens and thickens with the voice, a segmented data band
# whose blocks light up with the sound, a tick ring and three arcs that turn, an
# outer ring with travelling nodes and radial connectors, and ripples on onsets.
#
# Motion lives in a Pose that the caller advances frame by frame, so switching
# state never makes anything jump. At rest every part turns a whole number of
# times in IDLE_PERIOD seconds, so the rest loop can be drawn once and repeated.

HUD_WHITE = (86, 170, 246)   # the HUD lines: must read on a light desktop too (no backdrop)
HUD_BLUE = (70, 170, 255)
HUD_CYAN = (70, 190, 255)
HALO = (70, 170, 255)
SPHERE_LIGHT = (228, 248, 255)
SPHERE_MID = (63, 162, 245)
SPHERE_DARK = (26, 84, 196)   # a navy edge turned grey on the semi-transparent orb

# The ball's colour, chosen by its owner (a user, 2026-11-02: 「希望可以改變小言球的顏色」).
# Every colour above is the blue design turned to another hue: lightness kept, saturation
# scaled, so the ball keeps its shading, glow and HUD contrast in any colour.
_BLUE = {name: globals()[name] for name in ("CTR", "MID", "OUT", "PALE", "HUD_WHITE", "HUD_BLUE",
                                            "HUD_CYAN", "HALO", "SPHERE_LIGHT", "SPHERE_MID",
                                            "SPHERE_DARK")}
_BLUE_HUE = __import__("colorsys").rgb_to_hls(*(v / 255 for v in SPHERE_MID))[0]   # the design's blue
# name -> (hue 0..1 or None for the design blue, saturation scale)
TINTS = {
    "天空藍": (None, 1.0),
    "薰衣草紫": (0.75, 0.85),
    "櫻花粉": (0.92, 0.75),
    "珊瑚紅": (0.99, 0.9),
    "暖陽橘": (0.07, 1.0),
    "金黃": (0.13, 1.0),
    "薄荷綠": (0.40, 0.8),
    "青綠": (0.49, 0.95),
    "銀白": (None, 0.12),
}
DEFAULT_TINT = "天空藍"
_tint = DEFAULT_TINT


def _turned(rgb, hue, sat, light=0.0):
    import colorsys

    h, l, s = colorsys.rgb_to_hls(*(v / 255 for v in rgb))
    if hue is not None:
        h = (h + hue - _BLUE_HUE) % 1.0
    if light < 0:
        l *= 1.0 + light                    # darker: every part keeps its share of the shading
    elif light > 0:
        l += (1.0 - l) * light              # lighter: toward white
    return tuple(int(round(v * 255)) for v in colorsys.hls_to_rgb(h, l, min(1.0, s * sat)))


# How far a picked colour may darken or lighten the ball: the shading, the glow and the
# HUD lines have to stay readable on it.
_DARKEST, _LIGHTEST = -0.72, 0.62


def tint_of(value) -> tuple:
    """(hue or None, saturation scale[, lightness shift]) for a named tint or a "#rrggbb"
    picked colour; None when the value is neither.

    A picked colour used to give only its hue and saturation: black, white and every grey
    came out as the same grey ball, and navy as the same blue as sky blue (owner,
    2026-11-10: 「我調整一些顏色小言球不會變色」). How dark or light the colour is counts too.
    """
    import colorsys

    if value in TINTS:
        return TINTS[value]
    text = str(value or "")
    if len(text) == 7 and text.startswith("#"):
        try:
            r, g, b = (int(text[i:i + 2], 16) / 255 for i in (1, 3, 5))
        except ValueError:
            return None
        h, l, s = colorsys.rgb_to_hls(r, g, b)
        _bh, base_l, base_s = colorsys.rgb_to_hls(*(v / 255 for v in _BLUE["SPHERE_MID"]))
        if l < base_l:
            light = max(_DARKEST, l / base_l - 1.0)
        else:
            light = min(_LIGHTEST, (l - base_l) / (1.0 - base_l))
        if abs(light) < 0.08:
            light = 0.0
        # A grey has no hue of its own: the ball keeps the design's and loses its colour.
        return (h if s > 0.04 else None), max(0.05, min(1.4, s / base_s)), round(light, 3)
    return None


def set_tint(value) -> str:
    """Colour the ball: a name from TINTS or a "#rrggbb" colour. Unknown values give the
    design blue. Returns the tint now in use. Renderers made after this use it."""
    global _tint
    found = tint_of(value)
    if found is None:
        value, found = DEFAULT_TINT, TINTS[DEFAULT_TINT]
    hue, sat = found[0], found[1]
    light = found[2] if len(found) > 2 else 0.0
    for name, rgb in _BLUE.items():
        changed = hue is not None or sat != 1.0 or light != 0.0
        globals()[name] = _turned(rgb, hue, sat, light) if changed else rgb
    _tint = value
    return value


def current_tint() -> str:
    return _tint


IDLE, LISTEN, THINK, SPEAK = "idle", "listen", "think", "speak"
IDLE_PERIOD = 12.0
_CORE_STEPS = 16
_CORE_MIN, _CORE_MAX = 0.96, 1.12
_SEGMENTS = 14
_LEVEL_STEPS = 8
_CONNECTORS = ((-0.5, 1.0), (0.5, 1.0), (math.pi * 0.5, 0.9), (math.pi * 1.25, 0.8),
               (-2.3, 0.85), (2.6, 0.9))

# radians per second at rest. Each part moves exactly one of its own symmetry
# steps per period (dots a quarter turn - big and small alternate -, arcs a third,
# ticks twenty ticks, the band one segment), so the loop repeats seamlessly and
# stays slow; the ball breathes three times.
_IDLE_SPEED = {"dots": (math.pi / 2) / IDLE_PERIOD, "arcs": (math.tau / 3) / IDLE_PERIOD,
               "ticks": (math.pi / 3) / IDLE_PERIOD, "band": -(math.tau / 14) / IDLE_PERIOD,
               "breath": 3 * math.tau / IDLE_PERIOD}


class Pose:
    """Where every moving part is (radians)."""

    __slots__ = ("dots", "arcs", "ticks", "band", "breath", "think", "flicker")

    def __init__(self):
        for name in self.__slots__:
            setattr(self, name, 0.0)

    def copy(self) -> "Pose":
        other = Pose()
        for name in self.__slots__:
            setattr(other, name, getattr(self, name))
        return other

    def advance(self, dt: float, state: str = IDLE, level: float = 0.0) -> "Pose":
        if state == IDLE:
            for name, speed in _IDLE_SPEED.items():
                setattr(self, name, getattr(self, name) + speed * dt)
        else:
            # 「不要轉太快，請依照語速來轉」: the turn follows the (smoothed) voice
            # level - a pause barely moves, a burst of syllables moves it on.
            spin = 0.9 if state == THINK else 0.25 + 0.9 * level
            self.dots += 0.15 * spin * dt
            self.arcs += 0.50 * spin * dt
            self.ticks += 0.22 * spin * dt
            self.band -= 0.22 * spin * dt
            self.think += 2.2 * dt
            self.flicker += 9.0 * dt
            self.breath = 0.0
        return self


# How far each part must turn to look the same again (its symmetry).
_SYMMETRY = {"dots": math.pi / 2,   # big and small dots alternate
             "arcs": math.tau / 3, "ticks": math.pi / 60,
             "band": math.tau / _SEGMENTS, "breath": math.tau}


def approach(pose: Pose, target: Pose, k: float) -> float:
    """Move `pose` a fraction k toward `target` along each part's shortest way
    round; returns the largest remaining gap (radians)."""
    worst = 0.0
    for name, period in _SYMMETRY.items():
        cur, want = getattr(pose, name), getattr(target, name)
        gap = (want - cur + period / 2) % period - period / 2
        setattr(pose, name, cur + gap * k)
        worst = max(worst, abs(gap * (1 - k)))
    return worst


def _gap(pose: Pose, target: Pose) -> float:
    total = 0.0
    for name, period in _SYMMETRY.items():
        g = (getattr(target, name) - getattr(pose, name) + period / 2) % period - period / 2
        total += abs(g) / period
    return total


def nearest_idle_index(pose: Pose, n: int) -> int:
    """The rest-loop frame that looks most like `pose` (smallest total turn)."""
    if n <= 0:
        return 0
    return min(range(n), key=lambda k: _gap(pose, idle_pose(k / n)))


def idle_pose(phase: float) -> Pose:
    """The rest pose at `phase` (0..1) of the rest loop."""
    return Pose().advance(phase * IDLE_PERIOD, IDLE)


def _box(c: float, r: float) -> list[float]:
    return [c - r, c - r, c + r, c + r]


class LiveOrb:
    def __init__(self, base: int = 168, ss: int = 2):
        self.base, self.ss = base, ss
        self.S = S = base * ss
        self.c = S / 2
        self.u = S / 300                      # the approved preview was a 300px canvas
        self.core_r = S * 0.19            # 「中間的球 是否可以大一點」 (was 0.15)
        self._color = {col: Image.new("RGB", (S, S), col)
                       for col in (HUD_WHITE, HUD_BLUE, HUD_CYAN, HALO)}
        self._cores: dict[int, Image.Image] = {}     # built on first use: startup stays fast
        self._halo = self._halo_mask()
        self._static = self._static_mask()
        self._ticks = self._tick_mask()
        self._disc_edge = self._ring_mask(S * 0.225, 90, 1.0)
        self._glows: dict[int, Image.Image] = {}
        self._halos: dict[int, Image.Image] = {}

    def _w(self, px: float) -> int:
        return max(1, round(px * self.u))

    # static pieces -------------------------------------------------------------
    def _halo_mask(self) -> Image.Image:
        S, c = self.S, self.c
        m = Image.new("L", (S, S), 0)
        ImageDraw.Draw(m).ellipse(_box(c, S * 0.36), fill=255)
        return m.filter(ImageFilter.GaussianBlur(S * 0.09))

    def _ring_mask(self, r: float, alpha: int, width_px: float) -> Image.Image:
        m = Image.new("L", (self.S, self.S), 0)
        ImageDraw.Draw(m).ellipse(_box(self.c, r), outline=alpha, width=self._w(width_px))
        return m

    def _static_mask(self) -> Image.Image:
        """Outer ring and the radial connectors with their end dots."""
        S, c = self.S, self.c
        m = self._ring_mask(S * 0.40, 140, 1.4)
        d = ImageDraw.Draw(m)
        dot = 2.2 * self.u
        for q, length in _CONNECTORS:
            r1, r2 = S * 0.40, S * (0.40 + 0.03 * length)
            p2 = (c + math.cos(q) * r2, c + math.sin(q) * r2)
            d.line([(c + math.cos(q) * r1, c + math.sin(q) * r1), p2], fill=90, width=self._w(1.2))
            d.ellipse([p2[0] - dot, p2[1] - dot, p2[0] + dot, p2[1] + dot], fill=230)
        return m

    def _tick_mask(self) -> Image.Image:
        S, c = self.S, self.c
        m = Image.new("L", (S, S), 0)
        d = ImageDraw.Draw(m)
        inner = S * 0.345 - S * 0.0225
        for i in range(120):
            q = i / 120 * math.tau
            length = S * (0.02 if i % 10 == 0 else 0.008)
            d.line([(c + math.cos(q) * inner, c + math.sin(q) * inner),
                    (c + math.cos(q) * (inner + length), c + math.sin(q) * (inner + length))],
                   fill=130, width=self._w(0.8))
        return m

    def _sphere(self, scale: float) -> Image.Image:
        """A lit sphere with a soft blue glow and a crisp, anti-aliased edge."""
        import numpy as np

        S, c = self.S, self.c
        r = self.core_r * scale
        yy, xx = np.mgrid[0:S, 0:S].astype(np.float32) + 0.5
        d = np.hypot(xx - c, yy - c) / r
        hl = np.hypot(xx - (c - 0.30 * r), yy - (c - 0.35 * r)) / (1.2 * r)
        shade = np.clip(np.maximum(hl, d * 0.9), 0.0, 1.0)
        stops = np.array([0.0, 0.40, 1.0], dtype=np.float32)
        cols = np.array([SPHERE_LIGHT, SPHERE_MID, SPHERE_DARK], dtype=np.float32)
        rgb = np.stack([np.interp(shade, stops, cols[:, k]) for k in range(3)], axis=-1)
        body = np.clip((1.0 - d) * r / self.ss + 0.5, 0.0, 1.0)
        glow = (np.clip(1.0 - (d - 1.0) / 0.5, 0.0, 1.0) ** 2) * 0.55 * (d > 1.0)
        alpha = body + glow * (1.0 - body)
        mixed = (rgb * body[..., None]
                 + np.array(HUD_BLUE, np.float32) * (glow * (1.0 - body))[..., None])
        mixed = mixed / np.maximum(alpha, 1e-6)[..., None]
        arr = np.dstack([mixed, alpha * 255]).astype(np.uint8)
        return Image.fromarray(arr, "RGBA")

    def _core(self, k: int) -> Image.Image:
        img = self._cores.get(k)
        if img is None:
            img = self._sphere(_CORE_MIN + (_CORE_MAX - _CORE_MIN) * k / (_CORE_STEPS - 1))
            self._cores[k] = img
        return img

    def _halo_at(self, step: int) -> Image.Image:
        img = self._halos.get(step)
        if img is None:
            gain = 0.40 + 0.30 * step / _LEVEL_STEPS
            img = self._layer(HALO, self._halo.point(lambda v: int(v * gain)))
            self._halos[step] = img
        return img

    def _glow_at(self, step: int) -> Image.Image:
        """The steady ring's glow at a loudness step (a blur is too slow per frame)."""
        img = self._glows.get(step)
        if img is None:
            a = step / _LEVEL_STEPS
            glow = self._ring_mask(self.S * 0.255, 255, 3 + 6 * a)
            glow = glow.filter(ImageFilter.GaussianBlur(self.S * (0.012 + 0.02 * a)))
            gain = 0.7 + 0.3 * a
            img = self._layer(HUD_CYAN, glow.point(lambda v: int(v * gain)))
            self._glows[step] = img
        return img

    def _layer(self, colour, mask: Image.Image) -> Image.Image:
        plate = self._color.get(colour)
        if plate is None:
            # The ball's colour was changed after this renderer was made (the rest loop
            # is drawn in a background thread for a few seconds): its plates were made
            # for the colours of that moment. Seen live, 2026-11-11: a second colour
            # picked while the first was still being drawn ended that thread with a
            # KeyError. Whoever started it throws these frames away; it must not crash.
            plate = self._color[colour] = Image.new("RGB", (self.S, self.S), colour)
        return Image.merge("RGBA", (*plate.split(), mask))

    # one frame -----------------------------------------------------------------
    def frame(self, pose: Pose, level: float = 0.0, state: str = IDLE,
              ripples: tuple = ()) -> Image.Image:
        """One frame. level 0..1; ripples = progress values 0..1 of live ripples."""
        S, c, u = self.S, self.c, self.u
        a = max(0.0, min(1.0, float(level)))
        talk = state in (SPEAK, LISTEN)
        img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

        step = round(a * _LEVEL_STEPS)
        img.alpha_composite(self._halo_at(step))

        band = Image.new("L", (S, S), 0)
        bd = ImageDraw.Draw(band)
        step = 360 / _SEGMENTS
        for i in range(_SEGMENTS):
            s0 = math.degrees(pose.band) + i * step
            lit = max(0.0, math.sin(i * 1.7 + pose.flicker)) * a if talk else 0.0
            # brighter blocks every 7th: the rest loop turns the band half a turn
            alpha = int(255 * min(1.0, 0.22 + (0.18 if i % 7 == 0 else 0.0) + 0.6 * lit))
            outer = S * 0.345 + S * 0.0225 + lit * S * 0.012
            bd.arc(_box(c, outer), s0, s0 + step * 0.82, fill=alpha, width=round(S * 0.045))
        img.alpha_composite(self._layer(HUD_BLUE, band))

        white = ImageChops.lighter(self._static,
                                   self._ticks.rotate(-math.degrees(pose.ticks),
                                                      resample=Image.BILINEAR))
        wd = ImageDraw.Draw(white)
        for i in range(8):
            q = pose.dots + i * math.pi / 4
            x, y = c + math.cos(q) * S * 0.40, c + math.sin(q) * S * 0.40
            rad = (1.8 if i % 2 else 3.0) * u
            wd.ellipse([x - rad, y - rad, x + rad, y + rad], fill=240)
        for p in ripples:
            alpha = int(255 * 0.8 * (1 - p) ** 1.5)
            if alpha > 3:
                wd.ellipse(_box(c, S * 0.30 + p * S * 0.17), outline=alpha,
                           width=self._w(2.5 * (1 - p) + 0.5))
        for i in range(3):
            s0 = math.degrees(pose.arcs) + i * 120
            wd.arc(_box(c, S * 0.295), s0, s0 + 52, fill=220, width=self._w(3))
        img.alpha_composite(self._layer(HUD_WHITE, white))

        ring_r = S * 0.255
        img.alpha_composite(self._glow_at(step))
        img.alpha_composite(self._layer(HUD_CYAN, self._ring_mask(ring_r, int(130 + 125 * a),
                                                                  1.6 + 3.4 * a)))
        if state == THINK:
            spark = Image.new("L", (S, S), 0)  # drawn in the ring colour, fully opaque
            s0 = math.degrees(pose.think)
            ImageDraw.Draw(spark).arc(_box(c, ring_r + 2 * u), s0, s0 + 57, fill=255,
                                      width=self._w(4))
            img.alpha_composite(self._layer(HUD_WHITE, spark))

        # No dark disc behind the ball: 「感覺髒髒黑黑的，不要有黑色遮罩」. A faint
        # line is enough to separate the ball from the rings.
        img.alpha_composite(self._layer(HUD_WHITE, self._disc_edge))

        breath = 0.025 * math.sin(pose.breath) if state == IDLE else 0.0
        scale = 1.0 + breath + 0.10 * a
        k = round((scale - _CORE_MIN) / (_CORE_MAX - _CORE_MIN) * (_CORE_STEPS - 1))
        img.alpha_composite(self._core(max(0, min(_CORE_STEPS - 1, k))))

        return _vignette(img).resize((self.base, self.base), Image.LANCZOS)

    def idle_cycle(self, n: int = 180) -> list[Image.Image]:
        """The rest loop: frame i shows idle_pose(i / n); frame n would equal frame 0."""
        return [self.frame(idle_pose(i / n), 0.0, IDLE) for i in range(n)]


class Ripples:
    """Ripple bookkeeping: an onset (level rising through a threshold) adds one."""

    def __init__(self, threshold: float = 0.55, min_gap_s: float = 0.18, life_s: float = 0.75):
        self.threshold, self.min_gap_s, self.life_s = threshold, min_gap_s, life_s
        self._born: list[float] = []
        self._prev = 0.0
        self._last = -1e9

    def update(self, now: float, level: float) -> tuple:
        if self._prev <= self.threshold < level and now - self._last >= self.min_gap_s:
            self._born.append(now)
            self._last = now
        self._prev = level
        self._born = [b for b in self._born if now - b < self.life_s]
        return tuple((now - b) / self.life_s for b in self._born)


class Smoother:
    """Fast attack, slow release, so the ring jumps with a syllable and settles."""

    def __init__(self, attack: float = 0.55, release: float = 0.18):
        self.attack, self.release, self.value = attack, release, 0.0

    def update(self, target: float) -> float:
        target = max(0.0, min(1.0, float(target)))
        k = self.attack if target > self.value else self.release
        self.value += (target - self.value) * k
        return self.value
