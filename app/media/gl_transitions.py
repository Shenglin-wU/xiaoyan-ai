"""Transitions ported from gl-transitions (https://github.com/gl-transitions/gl-transitions).

MIT License - Copyright (c) 2017-present gl-transitions contributors. Each transition
below names its own author and licence as in its .glsl file, all MIT:

    directional_warp  pschroen                    (directionalwarp.glsl)
    zoom_through      0gust1                      (SimpleZoom.glsl)
    cross_zoom        rectalogic, ported by gre   (CrossZoom.glsl; from glfx.js zoomblur)
    rgb_glitch        Gunnar Roth, after natewave (GlitchMemories.glsl)
    swirl             Sergey Kosarevsky, ported by gre (Swirl.glsl)
    ripple            gre                         (ripple.glsl)
    dreamy            mikolalysenko               (Dreamy.glsl)
    burn              gre                         (burn.glsl)
    pixelize          gre, after benraziel        (pixelize.glsl)
    blinds            gre                         (windowslice.glsl)

    Permission is hereby granted, free of charge, to any person obtaining a copy of
    this software and associated documentation files (the "Software"), to deal in the
    Software without restriction, including without limitation the rights to use,
    copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the
    Software, and to permit persons to whom the Software is furnished to do so, subject
    to the following conditions: The above copyright notice and this permission notice
    shall be included in all copies or substantial portions of the Software.
    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED.

A GLSL transition is a function of the pixel position `uv` (0..1) and `progress`; here
the same maths runs over a whole frame of uv coordinates at once and the two pictures
are sampled with cv2.remap (clamped at the edges like a GL texture). The frames are
plain RGB arrays (height x width x 3, uint8), the same as app/media/video_effects.py.
"""

from __future__ import annotations

import math
from functools import lru_cache

KINDS = ("directional_warp", "zoom_through", "cross_zoom", "rgb_glitch", "swirl", "ripple",
         "dreamy", "burn", "pixelize", "blinds")
# The calm ones: a soft sound under them, not a whoosh.
SOFT = ("dreamy", "burn", "ripple")


def _smoothstep(e0, e1, x):
    import numpy as np

    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


@lru_cache(maxsize=8)
def _grid(h: int, w: int):
    import numpy as np

    u = ((np.arange(w, dtype=np.float32) + 0.5) / w)[None, :].repeat(h, 0)
    v = ((np.arange(h, dtype=np.float32) + 0.5) / h)[:, None].repeat(w, 1)
    return u, v


def _sample(img, u, v):
    """The picture read at uv (0..1, top-left origin), clamped at the edges."""
    import numpy as np

    h, w = img.shape[:2]
    mx = (np.asarray(u, dtype=np.float32) * w - 0.5)
    my = (np.asarray(v, dtype=np.float32) * h - 0.5)
    try:
        import cv2

        return cv2.remap(img, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    except Exception:  # noqa: BLE001 - no OpenCV: nearest pixel, still correct
        xi = np.clip(np.rint(mx), 0, w - 1).astype(np.intp)
        yi = np.clip(np.rint(my), 0, h - 1).astype(np.intp)
        return img[yi, xi]


def _mix(a, b, t):
    import numpy as np

    t = np.asarray(t, dtype=np.float32)
    if t.ndim == 2:
        t = t[..., None]
    return a.astype(np.float32) * (1.0 - t) + b.astype(np.float32) * t


def render(kind: str, a, b, p: float):
    """The frame `p` (0..1, linear) of the way from picture `a` to picture `b`."""
    import numpy as np

    p = float(max(0.0, min(1.0, p)))
    h, w = a.shape[:2]
    u, v = _grid(h, w)
    if kind == "directional_warp":
        smooth = 0.1
        dx, dy = -1.0, -1.0                      # GL's (-1, 1) with y pointing down
        n = math.hypot(dx, dy)
        dx, dy = dx / n, dy / n
        s = abs(dx) + abs(dy)
        dx, dy = dx / s, dy / s
        d = dx * 0.5 + dy * 0.5
        m = 1.0 - _smoothstep(-smooth, 0.0, dx * u + dy * v - (d - 0.5 + p * (1.0 + smooth)))
        frm = _sample(a, (u - 0.5) * (1.0 - m) + 0.5, (v - 0.5) * (1.0 - m) + 0.5)
        to = _sample(b, (u - 0.5) * m + 0.5, (v - 0.5) * m + 0.5)
        out = _mix(frm, to, m)
    elif kind == "zoom_through":
        quick = 0.8
        amount = float(_smoothstep(0.0, quick, p))
        frm = _sample(a, 0.5 + (u - 0.5) * (1.0 - amount), 0.5 + (v - 0.5) * (1.0 - amount))
        out = _mix(frm, b, float(_smoothstep(quick - 0.2, 1.0, p)))
    elif kind == "cross_zoom":
        out = _cross_zoom(a, b, p)
    elif kind == "rgb_glitch":
        noise = (np.array([math.floor(p * 1200.0), math.floor(p * 3500.0)]) / 64.0) % 1.0
        dist = (noise - 0.5) * 0.3 * (1.0 - p) if p > 0 else np.zeros(2)
        out = np.empty(a.shape, dtype=np.float32)
        for ch, k in enumerate((0.2, 0.3, 0.5)):
            su, sv = u + dist[0] * k, v + dist[1] * k
            out[..., ch] = (_sample(a[..., ch], su, sv).astype(np.float32) * (1 - p)
                            + _sample(b[..., ch], su, sv).astype(np.float32) * p)
    elif kind == "swirl":
        cu, cv = u - 0.5, v - 0.5
        dist = np.sqrt(cu * cu + cv * cv)
        pct = np.clip(1.0 - dist, 0.0, 1.0)
        amount = p / 0.5 if p <= 0.5 else 1.0 - (p - 0.5) / 0.5
        theta = pct * pct * amount * 8.0 * math.pi
        sn, cs = np.sin(theta), np.cos(theta)
        su = cu * cs - cv * sn + 0.5
        sv = cu * sn + cv * cs + 0.5
        out = _mix(_sample(a, su, sv), _sample(b, su, sv), p)
    elif kind == "ripple":
        du, dv = u - 0.5, v - 0.5
        dist = np.sqrt(du * du + dv * dv)
        wave = (np.sin(p * dist * 100.0 - p * 50.0) + 0.5) / 30.0 * p
        out = _mix(_sample(a, u + du * wave, v + dv * wave), b, float(_smoothstep(0.2, 1.0, p)))
    elif kind == "dreamy":
        def shift(t):
            return 0.03 * t * np.cos(10.0 * (t + u))
        out = _mix(_sample(a, u, v + shift(p)), _sample(b, u, v + shift(1.0 - p)), p)
    elif kind == "burn":
        warm = np.array([0.9, 0.4, 0.2], dtype=np.float32) * 255.0
        out = _mix(a.astype(np.float32) + p * warm, b.astype(np.float32) + (1.0 - p) * warm, p)
    elif kind == "pixelize":
        d = min(p, 1.0 - p)
        dist = math.ceil(d * 50.0) / 50.0
        if dist > 0:
            size = 2.0 * dist / 20.0
            qu = (np.floor(u / size) + 0.5) * size
            qv = (np.floor(v / size) + 0.5) * size
            out = _mix(_sample(a, qu, qv), _sample(b, qu, qv), p)
        else:
            out = _mix(a, b, p)
    elif kind == "blinds":
        smooth, count = 0.5, 10.0
        pr = _smoothstep(-smooth, 0.0, u - p * (1.0 + smooth))
        s = (pr <= (count * u) % 1.0).astype(np.float32)
        out = _mix(a, b, s)
    else:
        out = b
    return np.clip(out, 0, 255).astype(np.uint8)


def _cross_zoom(a, b, p: float, samples: int = 12):
    """A zoom blur toward a centre that crosses the frame, dissolving on an exponential
    curve; drawn at half size (the blur hides it) with a dozen fixed samples."""
    import numpy as np

    def expo_in_out(t):
        if t <= 0.0:
            return 0.0
        if t >= 1.0:
            return 1.0
        t2 = t * 2.0
        return 0.5 * 2 ** (10 * (t2 - 1)) if t2 < 1 else 0.5 * (2 - 2 ** (-10 * (t2 - 1)))

    h, w = a.shape[:2]
    small = (max(2, w // 2), max(2, h // 2))
    try:
        import cv2

        sa, sb = cv2.resize(a, small, interpolation=cv2.INTER_AREA), cv2.resize(b, small, interpolation=cv2.INTER_AREA)
    except Exception:  # noqa: BLE001
        sa, sb = a[::2, ::2], b[::2, ::2]
    sh, sw = sa.shape[:2]
    u, v = _grid(sh, sw)
    cu, cv = 0.25 + 0.5 * p, 0.5
    dissolve = expo_in_out(p)
    strength = 0.2 * (1.0 - math.cos(2.0 * math.pi * p))        # 0 -> 0.4 -> 0
    acc = np.zeros(sa.shape, dtype=np.float32)
    total = 0.0
    for t in range(samples):
        pct = (t + 0.5) / samples
        weight = 4.0 * (pct - pct * pct)
        su, sv = u + (cu - u) * pct * strength, v + (cv - v) * pct * strength
        acc += _mix(_sample(sa, su, sv), _sample(sb, su, sv), dissolve) * weight
        total += weight
    out = (acc / total).astype(np.uint8)
    try:
        import cv2

        return cv2.resize(out, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    except Exception:  # noqa: BLE001
        return np.repeat(np.repeat(out, 2, 0), 2, 1)[:h, :w].astype(np.float32)
