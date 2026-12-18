"""Transitions, stickers, camera moves, effects and overlays, on plain RGB arrays
(height x width x 3, uint8).

Only the frames that need them come here - the frames of a transition, the seconds a
sticker or an effect is on screen - so the rest of the film never leaves FFmpeg.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

# Transitions that need the two clips on screen together (they overlap in time).
OVERLAP_TRANSITIONS = ("crossfade", "slide_left", "slide_right", "slide_up", "slide_down",
                       "wipe", "zoom", "circle", "page_turn", "flash", "glitch", "spin", "blur",
                       "whip_left", "whip_right", "whip_up", "light_leak",
                       # ported from gl-transitions (MIT): app/media/gl_transitions.py
                       "directional_warp", "zoom_through", "cross_zoom", "rgb_glitch", "swirl", "ripple", "dreamy", "burn", "pixelize", "blinds")
TRANSITIONS = ("none", "fade_black", "mix", "auto") + OVERLAP_TRANSITIONS
# What an editor of high-view short videos reaches for at a change of scene - and only
# there. Owner, 2026-10-09: the confetti, the sparkles and some transitions looked bad;
# 「參考網路熱門影片去剪，不一定要加特效」. Creator guides agree: the hard cut is the default
# on TikTok / Reels / Shorts, a transition is for a real change of place or subject and
# the simple ones work (a swirl on a talking head reads as amateur). The ported
# gl-transitions stay available when the owner asks for one by name.
# The ones the 100 Shorts used most when they used one at all (white flash 16, slide 9).
SCENE_POOL = ("flash", "slide_left", "whip_left")
# 「mix」 (asked for: a different transition at every cut) draws from the simple set too.
MIX_POOL = ("crossfade", "whip_left", "zoom", "slide_left", "whip_up", "zoom_through", "light_leak")


def scene_cuts(sources: list, seed: int = 0) -> list[str]:
    """The cuts of a film the editor decides: hard cuts. Measured on 100 high-view
    Shorts (docs/short_video_reference.md), 99% of cuts are hard and 9% of the videos
    use any transition at all - so a film with six or more changes of scene gets ONE
    simple transition at the change nearest its middle, and nothing else."""
    out = ["none"] * max(0, len(sources) - 1)
    changes = [k - 1 for k in range(1, len(sources)) if sources[k] != sources[k - 1]]
    if len(changes) >= 6:
        middle = min(changes, key=lambda k: abs(k - len(out) / 2))
        out[middle] = SCENE_POOL[seed % len(SCENE_POOL)]
    return out


def transition_for(kind, cut_index: int) -> str:
    """The transition at cut `cut_index`: one kind, 「mix」, or a list taken in turn
    (「翻頁和縮放輪流」 -> ["page_turn", "zoom"])."""
    if isinstance(kind, (list, tuple)):
        kinds = [k for k in kind if k in TRANSITIONS and k not in ("mix", "auto")] or ["none"]
        return kinds[cut_index % len(kinds)]
    if kind == "mix":
        return MIX_POOL[cut_index % len(MIX_POOL)]
    return kind if kind in TRANSITIONS and kind != "auto" else "none"


def _smooth(p: float) -> float:
    p = max(0.0, min(1.0, p))
    return p * p * (3 - 2 * p)


def _scaled(img, factor: float):
    """The picture zoomed by `factor` about its centre, same size (nearest sampling)."""
    import numpy as np

    h, w = img.shape[:2]
    ys = ((np.arange(h) - h / 2) / factor + h / 2).clip(0, h - 1).astype(np.intp)
    xs = ((np.arange(w) - w / 2) / factor + w / 2).clip(0, w - 1).astype(np.intp)
    return img[ys][:, xs]


@lru_cache(maxsize=8)
def _radius_map(h: int, w: int):
    import numpy as np

    yy, xx = np.ogrid[:h, :w]
    return np.sqrt((yy - h / 2) ** 2 + (xx - w / 2) ** 2) / math.hypot(h / 2, w / 2)


def transition(kind: str, a, b, p: float):
    """The frame `p` (0..1) of the way from picture `a` to picture `b`."""
    import numpy as np

    from app.media import gl_transitions

    if kind in gl_transitions.KINDS:
        return gl_transitions.render(kind, a, b, p)     # their own easing, linear progress in
    p = _smooth(p)
    h, w = a.shape[:2]
    if kind == "crossfade":
        return (a * (1 - p) + b * p).astype(np.uint8)
    if kind in ("slide_left", "slide_right"):
        off = int(round(p * w))
        out = np.empty_like(a)
        if kind == "slide_left":
            out[:, :w - off] = a[:, off:]
            out[:, w - off:] = b[:, :off]
        else:
            out[:, off:] = a[:, :w - off]
            out[:, :off] = b[:, w - off:]
        return out
    if kind in ("slide_up", "slide_down"):
        off = int(round(p * h))
        out = np.empty_like(a)
        if kind == "slide_up":
            out[:h - off] = a[off:]
            out[h - off:] = b[:off]
        else:
            out[off:] = a[:h - off]
            out[:off] = b[h - off:]
        return out
    if kind == "wipe":
        edge = p * (w + 40) - 20
        ramp = ((edge - np.arange(w)) / 20.0 + 0.5).clip(0, 1)[None, :, None]
        return (b * ramp + a * (1 - ramp)).astype(np.uint8)
    if kind == "zoom":
        # The outgoing shot rushes forward and dissolves into the next.
        zoomed = _scaled(a, 1.0 + 0.6 * p)
        return (zoomed * (1 - p) + b * p).astype(np.uint8)
    if kind == "circle":
        r = _radius_map(h, w)
        mask = ((p * 1.08 - r) / 0.04 + 0.5).clip(0, 1)[..., None]
        return (b * mask + a * (1 - mask)).astype(np.uint8)
    if kind == "page_turn":
        # The old page folds away to the left, darkening at the fold, over the new one
        # (which is shaded where the page still lies on it).
        out = b.copy()
        page_w = int(round((1 - p) * w))
        if page_w > 0:
            xs = (np.arange(page_w) * (w / page_w)).astype(np.intp).clip(0, w - 1)
            page = a[:, xs].astype(np.float32)
            shade = np.linspace(1.0, 0.55 + 0.45 * (1 - p), page_w, dtype=np.float32)[None, :, None]
            out[:, :page_w] = (page * shade).astype(np.uint8)
            shadow_w = min(w - page_w, max(4, int(w * 0.06 * (1 - p))))
            if shadow_w > 0:
                fall = np.linspace(0.45, 1.0, shadow_w, dtype=np.float32)[None, :, None]
                strip = out[:, page_w:page_w + shadow_w].astype(np.float32)
                out[:, page_w:page_w + shadow_w] = (strip * fall).astype(np.uint8)
        return out
    if kind == "flash":
        # Into light and out of it: the cut hides in the brightest frame - never a full
        # white frame (a whole-screen white flash in the party film read as harsh).
        white = 0.72 * (min(1.0, 2 * p) if p < 0.5 else min(1.0, 2 * (1 - p)))
        base = a if p < 0.5 else b
        return (base * (1 - white) + 255 * white).astype(np.uint8)
    if kind == "glitch":
        out = glitch(a if p < 0.5 else b, 1.0 - abs(2 * p - 1), seed=int(p * 997))
        return out
    if kind == "spin":
        # The old shot whips round and away, the new one whips in from the other side.
        if p < 0.5:
            q = 2 * p
            return camera(a, 1.0 + 0.35 * q, 0.0, 0.0, 70 * q * q, blur=q)
        q = 2 * (1 - p)
        return camera(b, 1.0 + 0.35 * q, 0.0, 0.0, -70 * q * q, blur=q)
    if kind in ("whip_left", "whip_right", "whip_up"):
        # A whip pan: both shots slide fast with a heavy blur along the move, so the
        # cut hides inside the motion (the fast swipe of high-view short videos).
        cv2 = _cv2()
        horizontal = kind != "whip_up"
        span = w if horizontal else h
        off = int(round(p * span))
        out = np.empty_like(a)
        if kind == "whip_left":
            out[:, :w - off] = a[:, off:]
            out[:, w - off:] = b[:, :off]
        elif kind == "whip_right":
            out[:, off:] = a[:, :w - off]
            out[:, :off] = b[:, w - off:]
        else:
            out[:h - off] = a[off:]
            out[h - off:] = b[:off]
        if cv2 is not None:
            k = int(1 + 2 * round(span * 0.06 * math.sin(math.pi * p)))
            if k > 2:
                out = cv2.blur(out, (k, 1) if horizontal else (1, k))
        return out
    if kind == "light_leak":
        # A warm flare washes over the cut and away (film light leak).
        mixed = a * (1 - p) + b * p
        glow = math.sin(math.pi * p)
        yy, xx = np.ogrid[:h, :w]
        cx = w * (0.2 + 0.6 * p)
        spot = np.exp(-(((xx - cx) / (0.55 * w)) ** 2 + ((yy - 0.35 * h) / (0.7 * h)) ** 2))[..., None]
        warm = np.array([255, 170, 80], dtype=np.float32)
        return np.clip(mixed + warm * spot * glow * 0.85, 0, 255).astype(np.uint8)
    if kind == "blur":
        amount = math.sin(math.pi * p)
        mixed = (a * (1 - p) + b * p).astype(np.uint8)
        return soften(mixed, amount)
    return b


# ── camera moves and picture effects ────────────────────────────────────────

def _cv2():
    try:
        import cv2

        return cv2
    except Exception:  # noqa: BLE001 - effects degrade to plain numpy
        return None


def camera(img, scale: float = 1.0, dx: float = 0.0, dy: float = 0.0, angle: float = 0.0,
           blur: float = 0.0):
    """The picture as a camera would see it: zoomed by `scale` about the centre, moved
    by (dx, dy) as fractions of the frame, turned `angle` degrees; edges are filled by
    reflection so a shake or a spin never shows a black corner."""
    import numpy as np

    h, w = img.shape[:2]
    cv2 = _cv2()
    if cv2 is None:
        return _scaled(img, max(1.0, scale)) if abs(scale - 1) > 1e-3 else img
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, scale)
    m[0, 2] += dx * w
    m[1, 2] += dy * h
    out = cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    if blur > 0.05:
        k = int(1 + 2 * round(blur * w * 0.02))
        out = cv2.blur(out, (k, 1 + 2 * round(blur * 2)))
    return np.ascontiguousarray(out)


CAMERA_EFFECTS = ("zoom_punch", "zoom_slow", "zoom_cut", "shake", "pulse", "zoom_follow")


def camera_yuv(arr, height: int, scale: float, dx: float, dy: float):
    """camera() on a yuv420p frame in place: the Y plane and the half-size U and V
    planes warped with the same move - no RGB round trip (a zoom cut on every frame
    of a talk spent most of its time converting colour)."""
    cv2 = _cv2()
    if cv2 is None:
        return arr
    width = arr.shape[1]
    for plane, w, h in ((arr[:height], width, height),) + tuple(
            (p, width // 2, height // 2) for p in planes(arr, height)[1:]):
        m = cv2.getRotationMatrix2D((w / 2, h / 2), 0.0, scale)
        m[0, 2] += dx * w
        m[1, 2] += dy * h
        plane[:] = cv2.warpAffine(plane, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    return arr


def soften(img, amount: float):
    """Out of focus by `amount` (0..1)."""
    if amount <= 0.02:
        return img
    cv2 = _cv2()
    if cv2 is None:
        return img
    h, w = img.shape[:2]
    small = cv2.resize(img, (max(2, w // 4), max(2, h // 4)), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), 0.5 + 6 * amount)
    soft = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
    return cv2.addWeighted(soft, amount, img, 1 - amount, 0) if amount < 1 else soft


def glitch(img, strength: float, seed: int = 0):
    """A digital fault: colour planes pulled apart and bands of rows torn sideways."""
    import numpy as np

    if strength <= 0.02:
        return img
    h, w = img.shape[:2]
    rng = np.random.default_rng(seed)
    shift = max(1, int(w * 0.02 * strength))
    out = img.copy()
    out[..., 0] = np.roll(img[..., 0], shift, axis=1)
    out[..., 2] = np.roll(img[..., 2], -shift, axis=1)
    for _ in range(int(3 + 9 * strength)):
        y0 = int(rng.integers(0, max(1, h - 2)))
        y1 = min(h, y0 + int(rng.integers(2, max(3, int(h * 0.06)))))
        out[y0:y1] = np.roll(out[y0:y1], int(rng.integers(-1, 2) * w * 0.08 * strength), axis=1)
    return out


EFFECTS = ("confetti", "sparkle",          # particle bursts (app/media/particles.py)
           "rgb_split", "film_grain",          # colour split burst; grain + vignette
           "zoom_punch", "zoom_slow", "zoom_cut", "shake", "flash", "glitch", "blur", "countdown", "pulse",
           "zoom_follow")


@dataclass
class Effect:
    kind: str
    start: float = 0.0
    end: Optional[float] = None
    strength: float = 1.0
    focus: Optional[tuple] = None            # (x, y) 0..1 the zoom centres on (a face), else the middle
    asked: bool = False                      # the owner asked for this one: never thinned out

    def until(self, total: float) -> float:
        default = {"confetti": 2.2, "sparkle": 0.9, "rgb_split": 0.3, "film_grain": 2.0,
                   "flash": 0.35, "zoom_punch": 1.2, "glitch": 0.5, "shake": 1.0, "zoom_cut": 3.0,
                   "pulse": 0.3}.get(self.kind, 2.0)
        return min(total, self.end if self.end is not None and self.end > self.start else self.start + default)


# Camera moves that land on a moment. Two at once, or one every second, read as the
# picture jumping (owner, 2026-10-09: 「畫面會一直跳動…看著會不舒服」 and 「未來小言剪或
# 做的影片不要一直跳動，要考慮觀看者的眼睛是否舒服」). The viewer's eyes come first:
PUNCTUAL_MOVES = ("zoom_punch", "shake", "pulse", "zoom_slow")
# at most this many automatic moves (beat pulses aside) within COMFORT_WINDOW seconds of each other,
COMFORT_MOVES, COMFORT_WINDOW = 2, 6.0
# and a whole-picture flash or fault no closer than this to the last one.
HARSH = ("flash", "glitch", "rgb_split")

# A steady film (Plan.steady): the picture never jumps. Owner, 2026-10-27, of a film made
# from pictures: 「畫面怎會亂跳？…畫面不要亂跳」 - the same picture reframed every 1.5-3 s,
# a punch-in under every heading, beat pulses, a picture flung up at a cut. These are
# a talking head's jump cuts and a party edit's accents; on a still picture they read
# as the picture jumping. Owner, 2026-11-02, of ordinary footage too: 「不管是轉場還是
# 正常畫面，她會一直畫面放大放小」 - a long shot went wide / closer / wide every 2.7 s, a
# moment pushed in and eased out, and a slow push-in grew and snapped back where it
# ended, often mid-shot. Every film is steady now unless the owner asks for moves
# (tools.video._steady_film); only a photo's own slow move and a screen recording's
# follow-zoom stay.
JOLTING_MOVES = ("zoom_punch", "shake", "pulse", "zoom_cut", "zoom_slow", "glitch", "flash", "rgb_split")
JOLTING_TRANSITIONS = ("slide_left", "slide_right", "slide_up", "slide_down", "zoom", "flash", "glitch",
                       "spin", "whip_left", "whip_right", "whip_up", "light_leak", "page_turn",
                       "directional_warp", "zoom_through", "cross_zoom", "rgb_glitch", "swirl", "ripple",
                       "pixelize")


def calm_transition(kind):
    """A transition that moves the picture fast becomes a crossfade; a list, each of it."""
    if isinstance(kind, (list, tuple)):
        return [calm_transition(k) for k in kind]
    return "crossfade" if kind in JOLTING_TRANSITIONS else kind


def steady_effects(effects) -> list:
    """The effects without the ones that jolt the picture."""
    return [e for e in effects if getattr(e, "kind", "") not in JOLTING_MOVES]
HARSH_GAP = 4.0


def one_move_at_a_time(effects, total: float, gap: float = 1.0) -> list:
    """The effects, easy on the eyes: an automatic camera move that crowds another is
    dropped (no kept move on screen within `gap` seconds), no more than COMFORT_MOVES
    of them in any COMFORT_WINDOW seconds, and automatic flashes / faults at least
    HARSH_GAP apart. Earlier in the list wins (the owner's own and the moment moves
    come before beat pulses); what the owner asked for is always kept."""
    kept_spans: list[tuple[float, float, str]] = []
    harsh_at: list[float] = []
    out = []
    for e in effects:
        if e.kind in HARSH and not e.asked:
            if any(abs(e.start - h) < HARSH_GAP for h in harsh_at):
                continue
            harsh_at.append(e.start)
        if e.kind not in PUNCTUAL_MOVES:
            out.append(e)
            continue
        if not e.asked and e.kind != "pulse" and sum(
                1 for x, _y, k in kept_spans if k != "pulse" and abs(x - e.start) < COMFORT_WINDOW) >= COMFORT_MOVES:
            continue
        a, b = e.start, e.until(total)
        # Beat pulses are a rhythm: they crowd other moves, not each other.
        crowded = any(a < y + gap and x < b + gap for x, y, k in kept_spans
                      if not (e.kind == "pulse" and k == "pulse"))
        if crowded and not e.asked:
            continue
        kept_spans.append((a, b, e.kind))
        out.append(e)
    return out


def camera_pose(effects, t: float, total: float) -> tuple[float, float, float]:
    """(scale, dx, dy) the camera effects on screen at `t` add up to."""
    scale, dx, dy = 1.0, 0.0, 0.0
    for e in effects:
        end = e.until(total)
        if not e.start <= t < end:
            continue
        s = max(0.2, min(3.0, float(e.strength or 1.0)))
        since, left = t - e.start, end - t
        zoom = 1.0
        if e.kind == "zoom_punch":
            # Snap in fast, hold, ease back out: the 「重點」 punch-in of a talking video.
            k_in = min(1.0, since / 0.25)
            k_out = min(1.0, left / 0.35)
            zoom = 1.0 + 0.14 * s * (1 - (1 - k_in) ** 3) * (k_out * k_out * (3 - 2 * k_out))
        elif e.kind == "zoom_slow":
            zoom = 1.0 + 0.15 * s * (since / max(0.1, end - e.start))
        elif e.kind == "zoom_cut":
            # A new framing held for a sentence (a jump-cut punch-in): no easing - the
            # change itself is the cut.
            zoom = 1.0 + 0.12 * s
        elif e.kind == "zoom_follow":
            # A screen recording: the view eases in on where things are happening (the
            # field being typed in, the dialog that opened), holds, and eases back out.
            # Up to about 2x: a whole screen fitted into a tall frame is small.
            ease_in = min(1.0, since / 0.4)
            ease_out = min(1.0, left / 0.4)
            k = (1 - (1 - ease_in) ** 2) * (1 - (1 - ease_out) ** 2)
            zoom = 1.0 + 0.18 * max(0.2, min(6.0, float(e.strength or 1.0))) * k
            # The place moves to the middle as the view closes in (a person watching a
            # tutorial looks at the middle), never so far that the frame's edge shows.
            fx_, fy_ = (e.focus or (0.5, 0.5))
            lim = 0.5 / zoom
            cx = min(1 - lim, max(lim, 0.5 + (float(fx_) - 0.5) * k))
            cy = min(1 - lim, max(lim, 0.5 + (float(fy_) - 0.5) * k))
            scale *= zoom
            dx += (0.5 - cx) * zoom
            dy += (0.5 - cy) * zoom
            continue
        elif e.kind == "pulse":
            # A beat of the music: the picture leans in on the hit and settles back
            # before the next one (the bounce of a music-cut short video).
            zoom = 1.0 + 0.035 * s * max(0.0, 1.0 - since / max(0.05, end - e.start)) ** 2
        if zoom != 1.0:
            scale *= zoom
            if e.focus:
                # Zoom about the face, not the middle: the focus point stays where it is.
                dx += (float(e.focus[0]) - 0.5) * (1.0 - zoom)
                dy += (float(e.focus[1]) - 0.5) * (1.0 - zoom)
        elif e.kind == "shake":
            fade = min(1.0, left / 0.2)
            scale *= 1.0 + 0.04 * s
            dx += 0.012 * s * fade * (math.sin(t * 53) + 0.6 * math.sin(t * 31 + 1.3))
            dy += 0.012 * s * fade * (math.sin(t * 47 + 0.7) + 0.6 * math.sin(t * 29))
    return scale, dx, dy


def active_effects(effects, t: float, total: float) -> list:
    return [e for e in effects if e.kind != "countdown" and e.start <= t < e.until(total)]


def apply_effects(img, effects, t: float, total: float, frame_no: int, stage: str = "all"):
    """The picture with every effect on screen at `t` applied (a new array, or `img`).

    stage "camera" moves the main shot only (an inset or split half stays put on top of
    it); "finish" is the flash / fault / blur over the whole composed frame."""
    import numpy as np

    active = active_effects(effects, t, total)
    if not active:
        return img
    if stage in ("all", "camera"):
        scale, dx, dy = camera_pose(active, t, total)
        if abs(scale - 1) > 1e-3 or abs(dx) > 1e-4 or abs(dy) > 1e-4:
            img = camera(img, scale, dx, dy)
    if stage == "camera":
        return img
    for e in active:
        s = max(0.2, min(3.0, float(e.strength or 1.0)))
        end = e.until(total)
        if e.kind == "glitch":
            img = glitch(img, min(1.0, 0.7 * s), seed=frame_no)
        elif e.kind == "blur":
            ramp = min(1.0, (t - e.start) / 0.3, (end - t) / 0.3)
            img = soften(img, min(1.0, 0.8 * s) * ramp)
        elif e.kind == "flash":
            white = max(0.0, 1.0 - (t - e.start) / max(0.05, end - e.start)) * min(1.0, 0.9 * s)
            img = (img * (1 - white) + 255 * white).astype(np.uint8)
        elif e.kind == "rgb_split":
            fade = max(0.0, 1.0 - (t - e.start) / max(0.05, end - e.start))
            img = rgb_split(img, 0.012 * s * fade)
        elif e.kind == "film_grain":
            img = film_grain(img, s, seed=frame_no)
        elif e.kind in ("confetti", "sparkle"):
            from app.media import particles

            img = particles.draw(img, e.kind, t - e.start, seed=int(e.start * 100),
                                 origin=tuple(e.focus) if e.focus else (0.5, 0.32))
    return img


def rgb_split(img, amount: float):
    """Red and blue pulled apart sideways by `amount` of the width - the colour-split
    hit of short videos. After pixijs/filters RGBSplitFilter and movielite's
    ChromaticAberration (both MIT): one channel offset each way, green stays put."""
    import numpy as np

    h, w = img.shape[:2]
    px = int(round(w * max(0.0, amount)))
    if px < 1:
        return img
    out = img.copy()
    out[:, px:, 0] = img[:, :w - px, 0]          # red to the right
    out[:, :px, 0] = img[:, :1, 0]
    out[:, :w - px, 2] = img[:, px:, 2]          # blue to the left
    out[:, w - px:, 2] = img[:, -1:, 2]
    return out


@lru_cache(maxsize=4)
def _vignette(h: int, w: int):
    """glfx.js vignette (MIT, Evan Wallace): colour *= smoothstep(0.8, size*0.799,
    dist * (amount + size)), size 0.5 and amount 0.5, distance from the centre in uv."""
    import numpy as np

    yy, xx = np.ogrid[:h, :w]
    dist = np.sqrt(((xx + 0.5) / w - 0.5) ** 2 + ((yy + 0.5) / h - 0.5) ** 2)
    x = dist * 1.0
    e0, e1 = 0.8, 0.5 * 0.799
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return (t * t * (3 - 2 * t)).astype(np.float32)[..., None]


def film_grain(img, strength: float = 1.0, seed: int = 0):
    """Film grain and a soft vignette over the frame (glfx.js noise + vignette, MIT):
    each pixel moved by a little noise, the corners darkened. The noise is seeded by
    the frame, so the same frame always looks the same."""
    import numpy as np

    h, w = img.shape[:2]
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    noise = rng.normal(0.0, 4.5 * float(strength), (h // 2 + 1, w // 2 + 1)).astype(np.float32)
    noise = np.repeat(np.repeat(noise, 2, 0), 2, 1)[:h, :w, None]      # grain a little coarser than a pixel
    v = _vignette(h, w)
    out = (img.astype(np.float32) + noise) * (0.72 + 0.28 * v)
    return np.clip(out, 0, 255).astype(np.uint8)


# ── overlays: picture in picture, split screen, green screen ────────────────

LAYOUTS = ("top-right", "top-left", "bottom-right", "bottom-left", "left", "right", "top", "bottom",
           "full")


@dataclass
class Overlay:
    path: Path
    start: float = 0.0
    end: Optional[float] = None
    layout: str = "bottom-right"
    source_start: float = 0.0               # where in the overlay's own video to begin
    chroma_key: bool = False                # take out a green (or blue) backdrop
    size: float = 0.34                      # picture in picture: share of the frame's width
    fade: float = 0.0                       # seconds it fades in and out (a cut-away)
    motion: str = ""                        # "in": a still picture pushes in slowly while shown


def overlay_box(layout: str, W: int, H: int, src_w: int, src_h: int, size: float = 0.34):
    """(x, y, w, h) of the overlay in the frame; the halves of a split screen are the
    whole left/right/top/bottom half."""
    even = lambda v: max(2, int(v) // 2 * 2)  # noqa: E731
    if layout == "full":
        return 0, 0, W, H
    if layout in ("left", "right"):
        return (0 if layout == "left" else W - even(W / 2)), 0, even(W / 2), H
    if layout in ("top", "bottom"):
        return 0, (0 if layout == "top" else H - even(H / 2)), W, even(H / 2)
    w = even(W * max(0.15, min(0.6, size)))
    h = even(w * (src_h or 9) / max(1, src_w or 16))
    if h > H * 0.45:
        h = even(H * 0.45)
        w = even(h * max(1, src_w or 16) / (src_h or 9))
    m = even(min(W, H) * 0.04)
    x = m if "left" in layout else W - w - m
    y = m if "top" in layout else H - h - m
    return x, y, w, h


def key_out_green(rgb):
    """(colour, alpha 0..1) with a green or blue backdrop taken out and its spill on
    the edges toned down."""
    import numpy as np

    f = rgb.astype(np.float32)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    green = g - np.maximum(r, b)
    blue = b - np.maximum(r, g)
    use_blue = float((blue > 40).mean()) > float((green > 40).mean())
    lead = blue if use_blue else green
    alpha = 1.0 - ((lead - 25.0) / 45.0).clip(0, 1)
    if use_blue:
        f[..., 2] = np.minimum(b, np.maximum(r, g) + 10)
    else:
        f[..., 1] = np.minimum(g, np.maximum(r, b) + 10)
    return f.clip(0, 255).astype(np.uint8), alpha


def put_overlay(frame, picture, box, chroma: bool = False, layout: str = "", alpha_scale: float = 1.0):
    """Paste `picture` (h x w x 3 or 4) into `box` of the frame, in place. For a split
    screen the main shot first moves into the other half (its centre kept)."""
    import numpy as np

    x, y, w, h = box
    H, W = frame.shape[:2]
    if layout in ("left", "right"):
        keep = frame[:, (W - w) // 2:(W - w) // 2 + (W - w)].copy()
        if layout == "left":
            frame[:, w:] = keep
        else:
            frame[:, :W - w] = keep
    elif layout in ("top", "bottom"):
        keep = frame[(H - h) // 2:(H - h) // 2 + (H - h)].copy()
        if layout == "top":
            frame[h:] = keep
        else:
            frame[:H - h] = keep
    pic = picture
    alpha = None
    if pic.shape[2] == 4:
        alpha = pic[..., 3].astype(np.float32) / 255.0
        pic = pic[..., :3]
    if chroma:
        pic, keyed = key_out_green(pic)
        alpha = keyed if alpha is None else alpha * keyed
    region = frame[y:y + h, x:x + w]
    if alpha_scale < 1.0:
        import numpy as _np

        alpha = (alpha if alpha is not None else _np.ones(pic.shape[:2], dtype=_np.float32)) * alpha_scale
    if alpha is None:
        region[:] = pic[:region.shape[0], :region.shape[1]]
    else:
        a = alpha[:region.shape[0], :region.shape[1], None]
        region[:] = (pic[:region.shape[0], :region.shape[1]] * a + region * (1 - a)).astype(np.uint8)
    if layout in ("top-right", "top-left", "bottom-right", "bottom-left") and not chroma:
        line = max(2, min(W, H) // 300)       # a thin white frame keeps the inset readable
        frame[y:y + line, x:x + w] = 255
        frame[y + h - line:y + h, x:x + w] = 255
        frame[y:y + h, x:x + line] = 255
        frame[y:y + h, x + w - line:x + w] = 255
    return frame


# ── stickers ────────────────────────────────────────────────────────────────

ANIMATIONS = ("none", "pop", "bounce", "float", "spin", "pulse", "shake")
_POSITIONS = {"top-left": (0.18, 0.15), "top": (0.5, 0.15), "top-right": (0.82, 0.15),
              "left": (0.18, 0.5), "center": (0.5, 0.5), "right": (0.82, 0.5),
              "bottom-left": (0.18, 0.78), "bottom": (0.5, 0.78), "bottom-right": (0.82, 0.78)}


def _position(name: str) -> tuple[float, float]:
    """A named place, or 「x,y」 as fractions of the frame (a sticker beside a subtitle)."""
    if name in _POSITIONS:
        return _POSITIONS[name]
    try:
        x, y = (float(v) for v in str(name).split(","))
        return min(0.95, max(0.05, x)), min(0.95, max(0.05, y))
    except ValueError:
        return _POSITIONS["top-right"]


@dataclass
class Sticker:
    emoji: str = ""
    image: Optional[Path] = None
    start: float = 0.0
    end: Optional[float] = None
    position: str = "top-right"
    size: float = 0.18                      # of the frame's width
    animation: str = "pop"
    # An animated card (app/media/html_cards.py): RGBA frames shown in turn from `start`,
    # the last one held. Its own animation is in the frames, so it is not popped.
    frames: tuple = ()
    fps: int = 30


@lru_cache(maxsize=32)
def _emoji_image(emoji: str, px: int):
    from PIL import Image, ImageDraw, ImageFont

    for font_path in (r"C:\Windows\Fonts\seguiemj.ttf", "/System/Library/Fonts/Apple Color Emoji.ttc"):
        try:
            font = ImageFont.truetype(font_path, 109)
            break
        except OSError:
            font = None
    if font is None:
        return None
    canvas = Image.new("RGBA", (160 * max(1, len(emoji)), 160), (0, 0, 0, 0))
    ImageDraw.Draw(canvas).text((10, 10), emoji, font=font, embedded_color=True)
    box = canvas.getbbox()
    if not box:
        return None
    art = canvas.crop(box)
    return art.resize((px, max(1, int(art.height * px / art.width))), Image.LANCZOS)


@lru_cache(maxsize=256)
def _card_image(path: str, px: int):
    """One frame of an animated card, scaled to `px` wide (cached: a card holds ~48)."""
    from PIL import Image

    try:
        art = Image.open(path).convert("RGBA")
    except OSError:
        return None
    return art.resize((px, max(1, int(art.height * px / art.width))), Image.LANCZOS) if art.width != px else art


@lru_cache(maxsize=16)
def _picture_image(path: str, px: int):
    from PIL import Image

    art = Image.open(path).convert("RGBA")
    return art.resize((px, max(1, int(art.height * px / art.width))), Image.LANCZOS)


def _sticker_pose(anim: str, t: float) -> tuple[float, float, float, float]:
    """(scale, rotation degrees, dx, dy in sticker heights) at `t` seconds on screen."""
    if anim == "pop":
        if t < 0.35:
            s = (t / 0.35) * 1.18
        elif t < 0.5:
            s = 1.18 - 0.18 * (t - 0.35) / 0.15
        else:
            s = 1.0
        return max(0.05, s), 0.0, 0.0, 0.0
    if anim == "bounce":
        return 1.0, 0.0, 0.0, -0.25 * abs(math.sin(t * math.pi * 1.6))
    if anim == "float":
        return 1.0, 6 * math.sin(t * 1.4), 0.0, -0.08 * t
    if anim == "spin":
        return 1.0, -(t * 180) % 360, 0.0, 0.0
    if anim == "pulse":
        return 1.0 + 0.1 * math.sin(t * math.pi * 2.2), 0.0, 0.0, 0.0
    if anim == "shake":
        return 1.0, 8 * math.sin(t * 40), 0.04 * math.sin(t * 33), 0.0
    return 1.0, 0.0, 0.0, 0.0


def put_sticker(frame, sticker: Sticker, t: float, end: float):
    """Draw the sticker on the frame (in place) at film time `t`."""
    import numpy as np
    from PIL import Image

    h, w = frame.shape[:2]
    since = t - sticker.start
    if sticker.frames:
        px = max(16, int(w * max(0.04, min(0.95, sticker.size))))
        shown = sticker.frames[min(len(sticker.frames) - 1, max(0, int(since * max(1, sticker.fps))))]
        base = _card_image(str(shown), px)
    else:
        px = max(16, int(w * max(0.04, min(0.6, sticker.size))))
        base = (_picture_image(str(sticker.image), px) if sticker.image
                else _emoji_image(sticker.emoji or "⭐", px))
    if base is None:
        return frame
    scale, angle, dx, dy = (1.0, 0.0, 0.0, 0.0) if sticker.frames else _sticker_pose(sticker.animation, since)
    # Leaving: a quick shrink in the last 0.25 s for pop, a fade for the rest.
    fade = 1.0
    if end - t < 0.25:
        fade = max(0.0, (end - t) / 0.25)
        if sticker.animation == "pop":
            scale *= fade
    art = base
    if abs(scale - 1.0) > 0.02:
        art = art.resize((max(1, int(art.width * scale)), max(1, int(art.height * scale))), Image.BILINEAR)
    if abs(angle) > 0.5:
        art = art.rotate(angle, resample=Image.BILINEAR, expand=True)
    rgba = np.asarray(art, dtype=np.float32)
    fx, fy = _position(sticker.position)
    cx = int(fx * w + dx * base.height)
    cy = int(fy * h + dy * base.height)
    x0, y0 = cx - rgba.shape[1] // 2, cy - rgba.shape[0] // 2
    x1, y1 = x0 + rgba.shape[1], y0 + rgba.shape[0]
    sx0, sy0 = max(0, -x0), max(0, -y0)
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 <= x0 or y1 <= y0:
        return frame
    part = rgba[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0)]
    alpha = (part[..., 3:4] / 255.0) * fade
    region = frame[y0:y1, x0:x1].astype(np.float32)
    frame[y0:y1, x0:x1] = (part[..., :3] * alpha + region * (1 - alpha)).astype(np.uint8)
    return frame


def put_layer(frame, layer_rgba, box=None, alpha_scale: float = 1.0, dx: int = 0, dy: int = 0):
    """Composite a full-frame RGBA layer (text, logo), touching only where it has ink.

    `box` is the layer's ink box when the caller has it cached."""
    import numpy as np

    box = box if box is not None else _ink_box(layer_rgba)
    if box is None or alpha_scale <= 0:
        return frame
    y0, y1, x0, x1 = box
    part = layer_rgba[y0:y1, x0:x1].astype(np.float32)
    # Moved by (dx, dy): the part that leaves the picture is cut away.
    h, w = frame.shape[:2]
    ty0, tx0 = y0 + int(dy), x0 + int(dx)
    sy, sx = max(0, -ty0), max(0, -tx0)
    ty0, tx0 = max(0, ty0), max(0, tx0)
    ty1, tx1 = min(h, ty0 + part.shape[0] - sy), min(w, tx0 + part.shape[1] - sx)
    if ty1 <= ty0 or tx1 <= tx0:
        return frame
    part = part[sy:sy + ty1 - ty0, sx:sx + tx1 - tx0]
    alpha = part[..., 3:4] / 255.0 * alpha_scale
    region = frame[ty0:ty1, tx0:tx1].astype(np.float32)
    frame[ty0:ty1, tx0:tx1] = (part[..., :3] * alpha + region * (1 - alpha)).astype(np.uint8)
    return frame


# ── drawing straight onto the encoder's own picture (yuv420p) ───────────────
# Text that stays on screen (subtitles run under most of a film) cost a full RGB
# round trip every frame: 0.7x real time. Converted ONCE to the encoder's colour
# space and pasted into the Y, U and V planes only where it has ink, it costs almost
# nothing. (BT.601 limited range, as swscale writes yuv420p from RGB.)

def yuv_layer(layer_rgba, box):
    """A layer's ink, as (y0, x0, Y, aY, U, V, aUV) ready for the planes; None if blank."""
    import numpy as np

    if box is None:
        return None
    y0, y1, x0, x1 = box
    y0, x0 = y0 // 2 * 2, x0 // 2 * 2
    y1 = min(layer_rgba.shape[0], (y1 + 1) // 2 * 2)
    x1 = min(layer_rgba.shape[1], (x1 + 1) // 2 * 2)
    part = layer_rgba[y0:y1, x0:x1].astype(np.float32)
    r, g, b = part[..., 0] / 255, part[..., 1] / 255, part[..., 2] / 255
    a = part[..., 3] / 255
    Y = 16 + 65.481 * r + 128.553 * g + 24.966 * b
    U = 128 - 37.797 * r - 74.203 * g + 112.0 * b
    V = 128 + 112.0 * r - 93.786 * g - 18.214 * b

    def half(x):
        return x.reshape(x.shape[0] // 2, 2, x.shape[1] // 2, 2).mean(axis=(1, 3))

    a2 = half(a)
    with np.errstate(invalid="ignore", divide="ignore"):
        U2 = np.where(a2 > 0, half(U * a) / a2, 128)
        V2 = np.where(a2 > 0, half(V * a) / a2, 128)
    return (y0, x0, Y, a, U2, V2, a2)


def planes(arr, height: int):
    """Views of the Y, U and V planes of a yuv420p ndarray (height*3/2 x width)."""
    width = arr.shape[1]
    q = height // 4
    Yp = arr[:height]
    Up = arr[height:height + q].reshape(height // 2, width // 2)
    Vp = arr[height + q:height + 2 * q].reshape(height // 2, width // 2)
    return Yp, Up, Vp


def put_yuv_layer(arr, height: int, layer, alpha_scale: float = 1.0, dx: int = 0, dy: int = 0):
    """Paste a yuv_layer, moved by (dx, dy) pixels (a name bar sliding in, a title
    rising); whatever moves off the picture is cut away."""
    import numpy as np

    if layer is None or alpha_scale <= 0:
        return arr
    y0, x0, Y, a, U, V, a2 = layer
    y0, x0 = y0 + int(dy) // 2 * 2, x0 + int(dx) // 2 * 2
    if x0 < 0:
        cut = -x0
        Y, a, U, V, a2 = Y[:, cut:], a[:, cut:], U[:, cut // 2:], V[:, cut // 2:], a2[:, cut // 2:]
        x0 = 0
    if y0 < 0:
        cut = -y0
        Y, a, U, V, a2 = Y[cut:], a[cut:], U[cut // 2:], V[cut // 2:], a2[cut // 2:]
        y0 = 0
    Yp, Up, Vp = planes(arr, height)
    h, w = Y.shape
    h, w = min(h, Yp.shape[0] - y0), min(w, Yp.shape[1] - x0)
    if h <= 0 or w <= 0:
        return arr
    aa = a[:h, :w] * alpha_scale
    reg = Yp[y0:y0 + h, x0:x0 + w].astype(np.float32)
    Yp[y0:y0 + h, x0:x0 + w] = (Y[:h, :w] * aa + reg * (1 - aa)).astype(np.uint8)
    cy, cx, ch, cw = y0 // 2, x0 // 2, h // 2, w // 2
    a2 = a2[:ch, :cw] * alpha_scale
    for P, C in ((Up, U), (Vp, V)):
        reg = P[cy:cy + ch, cx:cx + cw].astype(np.float32)
        P[cy:cy + ch, cx:cx + cw] = (C[:ch, :cw] * a2 + reg * (1 - a2)).astype(np.uint8)
    return arr


def dim_yuv(arr, height: int, dim: float):
    """Towards black: luma scaled to its floor (16), chroma to neutral (128)."""
    import numpy as np

    Yp, Up, Vp = planes(arr, height)
    Yp[:] = (16 + (Yp.astype(np.float32) - 16) * dim).clip(16, 235).astype(np.uint8)
    for P in (Up, Vp):
        P[:] = (128 + (P.astype(np.float32) - 128) * dim).astype(np.uint8)
    return arr


def _ink_box(layer):
    import numpy as np

    alpha = layer[..., 3]
    rows = np.flatnonzero(alpha.any(axis=1))
    if rows.size == 0:
        return None
    cols = np.flatnonzero(alpha.any(axis=0))
    return int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1
