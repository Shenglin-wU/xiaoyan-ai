"""Confetti and sparkle bursts drawn over the frame - the liveliness emoji used to give.

The particle model is ported from canvas-confetti by Kiril Vatev
(https://github.com/catdad/canvas-confetti, src/confetti.js), ISC License:

    Copyright (c) 2020, Kiril Vatev
    Permission to use, copy, modify, and/or distribute this software for any purpose
    with or without fee is hereby granted, provided that the above copyright notice
    and this permission notice appear in all copies.
    THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
    REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY AND
    FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
    INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS
    OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER
    TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF
    THIS SOFTWARE.

Per tick (60 a second): x += cos(a)*v + drift, y += sin(a)*v + gravity, v *= decay,
wobble += wobbleSpeed, tilt += 0.1, and each piece is a quad from its wobble and tilt,
fading as tick / total. Here the velocity sum is taken in closed form, so any frame is
computed straight from the burst's start - the same frame always looks the same.
Units are scaled from the browser canvas (about 900 px tall) to the film's height.
"""

from __future__ import annotations

import math
from functools import lru_cache

KINDS = ("confetti", "sparkle")
SECONDS = {"confetti": 2.2, "sparkle": 0.9}
_TICKS_PER_SECOND = 60.0
# canvas-confetti's default colours.
_COLOURS = ((0x26, 0xCC, 0xFF), (0xA2, 0x5A, 0xFD), (0xFF, 0x5E, 0x7E), (0x88, 0xFF, 0x5A),
            (0xFC, 0xFF, 0x42), (0xFF, 0xA6, 0x2D), (0xFF, 0x36, 0xFF))
_SPARKS = ((255, 255, 255), (255, 236, 150), (255, 214, 90), (255, 250, 220))


@lru_cache(maxsize=32)
def _burst(kind: str, seed: int, width: int, height: int, origin: tuple) -> tuple:
    """The particles of one burst: (x0, y0, angle, v0, wobble0, wobble_speed, tilt0, colour, size)."""
    import random

    rng = random.Random(seed)
    k = height / 900.0
    shots = []
    if kind == "confetti":
        # Two cannons from the bottom corners, aimed up and in: the party look.
        for ox, oy, angle in ((0.04, 1.02, 62.0), (0.96, 1.02, 118.0)):
            for _ in range(70):
                shots.append((ox, oy, angle, 55.0, 60.0))
    else:
        ox, oy = origin
        for _ in range(34):
            shots.append((ox, oy, 90.0, 360.0, 24.0))
    out = []
    for ox, oy, angle, spread, velocity in shots:
        a = -math.radians(angle + spread * (rng.random() - 0.5))      # canvas y grows downward
        v0 = (velocity * 0.5 + rng.random() * velocity) * k
        colour = rng.choice(_COLOURS if kind == "confetti" else _SPARKS)
        size = (rng.uniform(0.8, 1.3) if kind == "confetti" else rng.uniform(0.7, 1.6)) * k
        out.append((ox * width, oy * height, a, v0, rng.random() * 10.0,
                    min(0.11, rng.random() * 0.1 + 0.05), rng.random() * math.pi, colour, size))
    return tuple(out)


def draw(img, kind: str, elapsed: float, *, seed: int = 0, origin: tuple = (0.5, 0.35)):
    """The frame with the burst `elapsed` seconds in (a new array). Nothing after it ends."""
    import numpy as np
    from PIL import Image, ImageDraw

    seconds = SECONDS.get(kind, 1.5)
    if elapsed < 0 or elapsed >= seconds:
        return img
    height, width = img.shape[:2]
    tick = elapsed * _TICKS_PER_SECOND
    total = seconds * _TICKS_PER_SECOND
    fade = 1.0 - tick / total
    decay = 0.9 if kind == "confetti" else 0.86
    gravity = (3.0 if kind == "confetti" else 0.6) * height / 900.0
    travel = (1.0 - decay ** tick) / (1.0 - decay)       # sum of v0 * decay^n over n < tick
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    pen = ImageDraw.Draw(layer)
    for x0, y0, a, v0, wobble0, wobble_speed, tilt0, colour, size in _burst(
            kind, int(seed), width, height, (round(origin[0], 3), round(origin[1], 3))):
        x = x0 + math.cos(a) * v0 * travel
        y = y0 + math.sin(a) * v0 * travel + gravity * tick
        alpha = int(255 * max(0.0, min(1.0, fade * (1.6 if kind == "sparkle" else 1.0))))
        if alpha <= 0 or not (-40 < x < width + 40 and -40 < y < height + 40):
            continue
        if kind == "confetti":
            wobble = wobble0 + wobble_speed * tick
            tilt = tilt0 + 0.1 * tick
            wx = x + 10 * size * math.cos(wobble)
            wy = y + 10 * size * math.sin(wobble)
            r = 2.5 * size
            ts, tc = math.sin(tilt) * r, math.cos(tilt) * r
            quad = [(x, y), (wx, y + ts), (wx + tc, wy + ts), (x + tc, wy)]
            pen.polygon(quad, fill=colour + (alpha,))
        else:
            # A four-pointed star that twinkles as it flies out.
            twinkle = 0.6 + 0.4 * math.sin(tick * 0.6 + wobble0)
            r = 15 * size * twinkle * (0.5 + 0.5 * fade)
            q = r * 0.28
            star = [(x, y - r), (x + q, y - q), (x + r, y), (x + q, y + q),
                    (x, y + r), (x - q, y + q), (x - r, y), (x - q, y - q)]
            pen.polygon(star, fill=colour + (alpha,))
    rgba = np.asarray(layer)
    a = rgba[:, :, 3:4].astype(np.float32) / 255.0
    if not a.any():
        return img
    out = img.astype(np.float32) * (1.0 - a) + rgba[:, :, :3].astype(np.float32) * a
    return out.astype(np.uint8)
