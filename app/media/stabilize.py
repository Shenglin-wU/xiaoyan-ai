"""Hand-held footage, steadied.

Owner, 2026-11-15, after looking at an open-source editor that has it: 「防手震、降噪幫我做」,
「只學功能，自己重寫」. So this is the feature, written here from the textbook method, with
none of that editor's code (it is AGPL; 小言 is not):

1. **How the camera moved.** Corners are followed from each frame to the next on a small
   grey copy of the picture (Lucas-Kanade), and the move that most of them agree on -
   a shift and a small turn about the middle of the frame - is that frame's motion
   (RANSAC: people walking through the shot are outvoted by the background).
2. **What the hand added.** The moves add up to the camera's path. That path smoothed
   is where a steady hand would have been; the difference is the shake. A pan or a walk
   forward is in the smooth path and stays. How wide the smoothing is, is chosen for
   each stretch (see `correction`).
3. **Put back.** Each frame is moved by that difference before the editor fits it, and
   the picture is enlarged a few percent - one amount for the whole file - so the edge
   that slides in is never seen.

Footage that is already steady is left exactly as it is, and said so. So is footage the
method cannot help: before anything is rendered the corrections are tried on a small copy
and the shake is read again - where less than a fifth of it is gone (a frame full of
people moving, a camera swung about) the picture is kept whole rather than cropped for
nothing. A cut inside the file starts a new path. What was measured (the shake before and
on the trial, how much is cropped) rides back so the reply can say it.
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

VERSION = "2026-11-15d"
ANALYSIS_LONG_SIDE = 640        # the grey copy the corners are followed on
# The smoothing widths tried (seconds of path, about ±1 sigma each side), widest first.
WIDTHS_S = (1.2, 0.8, 0.5, 0.3)
MAX_ZOOM = 1.12                 # never crop more than this to hide the edges
MIN_ZOOM = 1.02
# Jerk under this share of the long side (a third of a pixel on a 1280 picture) is a
# steady shot - a tripod, a gimbal, a slow pan - and is left exactly as it is.
STEADY_BELOW = 0.00025
CUT_SHIFT = 0.18                # a move this large in one frame is a cut, not a hand
MERGE_GAP_S = 2.0               # pieces of one file this close are analysed as one stretch
PAD_S = 0.5
# Steadying is kept only where a trial on a small copy takes at least this share of the
# shake away. Measured on the owner's own footage (2026-11-15), trial -> the finished film
# read back: a talking clip 61% -> 62% less, a party clip 34% -> 37%; but two party clips
# whose frame is full of people moving read 23% and 21% on the trial and 2% and 34% on the
# film - there "how the camera moved" is itself an unsure reading, and a gain that small
# cannot be told from none. Those are kept whole rather than cropped 12% on a guess.
MIN_GAIN = 0.25

_MEMO: dict = {}
_LOCK = threading.Lock()


def _cv2():
    try:
        import cv2

        return cv2
    except Exception:  # noqa: BLE001 - no OpenCV: nothing is steadied, and that is said
        return None


@dataclass
class Motion:
    """Frame-to-frame camera motion of one stretch of a file, in SOURCE pixels."""
    times: list = field(default_factory=list)      # source seconds of each frame
    dx: list = field(default_factory=list)
    dy: list = field(default_factory=list)
    da: list = field(default_factory=list)         # radians, about the frame's middle
    cuts: list = field(default_factory=list)       # indexes where a new path starts
    width: int = 0
    height: int = 0


def _cache_file(path: Path, start: float, end: float) -> Optional[Path]:
    try:
        from app import paths

        st = path.stat()
        key = f"{VERSION}|{path}|{st.st_mtime_ns}|{st.st_size}|{start:.2f}|{end:.2f}"
        folder = Path(paths.DATA_ROOT) / "stabilize"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".json")
    except Exception:  # noqa: BLE001 - no cache is only slower
        return None


def measure(path: Path, start: float = 0.0, end: Optional[float] = None, *, cancelled=None) -> Optional[Motion]:
    """The camera's motion between `start` and `end` seconds of the file, or None when
    it cannot be read (no OpenCV, no picture)."""
    cv2 = _cv2()
    if cv2 is None:
        return None
    path = Path(path)
    end_key = float(end) if end is not None else -1.0
    memo_key = (str(path), round(start, 2), round(end_key, 2))
    with _LOCK:
        if memo_key in _MEMO:
            return _MEMO[memo_key]
    cache = _cache_file(path, start, end_key)
    if cache is not None and cache.exists():
        try:
            m = Motion(**json.loads(cache.read_text(encoding="utf-8")))
            with _LOCK:
                _MEMO[memo_key] = m
            return m
        except Exception:  # noqa: BLE001 - a damaged cache is measured again
            pass
    m = _measure(cv2, path, start, end, cancelled)
    if m is None:
        return None
    with _LOCK:
        _MEMO[memo_key] = m
        while len(_MEMO) > 64:
            _MEMO.pop(next(iter(_MEMO)))
    if cache is not None:
        try:
            cache.write_text(json.dumps({
                "times": [round(t, 4) for t in m.times], "dx": [round(v, 3) for v in m.dx],
                "dy": [round(v, 3) for v in m.dy], "da": [round(v, 6) for v in m.da],
                "cuts": m.cuts, "width": m.width, "height": m.height}), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    return m


def _measure(cv2, path: Path, start: float, end: Optional[float], cancelled, warp=None) -> Optional[Motion]:
    """`warp(t)` (a move in source pixels, or None) is applied to the small grey copy
    before it is read: the same footage as it would look steadied (see `trial`)."""
    import av
    import numpy as np

    out = Motion()
    prev = None
    prev_pts = None
    try:
        with av.open(str(path)) as box:
            video = next((s for s in box.streams if s.type == "video"), None)
            if video is None:
                return None
            video.thread_type = "AUTO"
            W, H = int(video.codec_context.width), int(video.codec_context.height)
            if W < 16 or H < 16:
                return None
            f = ANALYSIS_LONG_SIDE / float(max(W, H))
            aw, ah = max(16, int(round(W * f)) // 2 * 2), max(16, int(round(H * f)) // 2 * 2)
            sx, sy = W / aw, H / ah
            centre = np.array([aw / 2.0, ah / 2.0], dtype=np.float32)
            out.width, out.height = W, H
            if start > 1.0:
                try:
                    box.seek(int((start - 0.5) * 1_000_000))
                except Exception:  # noqa: BLE001 - read from the beginning instead
                    pass
            n = 0
            for frame in box.decode(video):
                if frame.pts is None:
                    continue
                t = float(frame.pts * video.time_base)
                if t < start - 1e-3:
                    continue
                if end is not None and t > end + 1e-3:
                    break
                n += 1
                if cancelled is not None and n % 30 == 0 and cancelled():
                    return None
                grey = frame.reformat(width=aw, height=ah, format="gray").to_ndarray()
                moved = warp(t) if warp is not None else None
                if moved is not None:
                    small = np.array([[moved[0, 0], moved[0, 1] * sy / sx, moved[0, 2] / sx],
                                      [moved[1, 0] * sx / sy, moved[1, 1], moved[1, 2] / sy]])
                    grey = cv2.warpAffine(grey, small, (aw, ah), flags=cv2.INTER_LINEAR,
                                          borderMode=cv2.BORDER_REPLICATE)
                move = (0.0, 0.0, 0.0)
                cut = False
                if prev is not None:
                    # Fresh corners every half second: followed for long they bunch up on
                    # whatever moves.
                    if prev_pts is None or len(prev_pts) < 40 or n % 15 == 0:
                        prev_pts = cv2.goodFeaturesToTrack(prev, maxCorners=240, qualityLevel=0.01,
                                                           minDistance=max(6, aw // 40), blockSize=5)
                    if prev_pts is not None and len(prev_pts) >= 12:
                        nxt, ok, _err = cv2.calcOpticalFlowPyrLK(prev, grey, prev_pts, None,
                                                                 winSize=(21, 21), maxLevel=3)
                        ok = ok.reshape(-1).astype(bool) if ok is not None else np.zeros(0, bool)
                        a, b = prev_pts.reshape(-1, 2)[ok], nxt.reshape(-1, 2)[ok] if nxt is not None else None
                        if b is not None and len(a) >= 12:
                            mat, inl = cv2.estimateAffinePartial2D(a - centre, b - centre, method=cv2.RANSAC,
                                                                   ransacReprojThreshold=2.0)
                            agreed = int(inl.sum()) if inl is not None else 0
                            if mat is not None and agreed >= max(8, len(a) // 5):
                                move = (float(mat[0, 2]) * sx, float(mat[1, 2]) * sy,
                                        float(math.atan2(mat[1, 0], mat[0, 0])))
                                if (abs(move[0]) > CUT_SHIFT * W or abs(move[1]) > CUT_SHIFT * H
                                        or abs(move[2]) > 0.12):
                                    move, cut = (0.0, 0.0, 0.0), True
                                # The corners that were followed are followed on.
                                prev_pts = b[inl.reshape(-1).astype(bool)].reshape(-1, 1, 2).astype(np.float32)
                            else:
                                cut, prev_pts = True, None
                        else:
                            # Most corners were lost between two frames: another shot.
                            cut, prev_pts = len(prev_pts) >= 40, None
                    else:
                        prev_pts = None          # nothing to hold on to (a blank wall): no motion read
                out.times.append(t)
                out.dx.append(move[0])
                out.dy.append(move[1])
                out.da.append(move[2])
                if cut:
                    out.cuts.append(len(out.times) - 1)
                prev = grey
    except Exception:  # noqa: BLE001 - an unreadable file is not steadied
        return None
    return out if len(out.times) >= 3 else None


def _smooth(path, sigma: float):
    """A Gaussian over the path. The ends are continued through their end point (odd
    reflection), so a steady pan is still a straight line at the first and last frame."""
    import numpy as np

    n = len(path)
    r = int(max(1, round(sigma * 3)))
    if n < 3:
        return path.copy()
    r = min(r, n - 1)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / max(sigma, 1e-6)) ** 2)
    k /= k.sum()
    head = 2 * path[0] - path[1:r + 1][::-1]
    tail = 2 * path[-1] - path[-r - 1:-1][::-1]
    return np.convolve(np.concatenate([head, path, tail]), k, mode="valid")


@dataclass
class Steady:
    """The correction for one stretch of one file."""
    times: object
    cx: object                      # shift to apply, source pixels
    cy: object
    ca: object                      # turn to apply, radians
    width: int
    height: int
    shake: float                    # mean jerk (see _jerk) as a share of the long side
    zoom: float = 1.0
    steady_already: bool = False
    after: Optional[float] = None   # the shake a trial of this correction left (see for_file)
    no_gain: bool = False           # the trial took too little away: left as it is

    @property
    def moved(self) -> bool:
        """Whether this stretch is steadied at all."""
        return not self.steady_already and not self.no_gain

    @property
    def span(self) -> tuple[float, float]:
        return float(self.times[0]), float(self.times[-1])


def _room(zoom: float, ca, width: int, height: int):
    """How far a frame may be shifted each way before its edge shows, given the
    enlargement and what its turn already uses up."""
    import numpy as np

    turn = np.abs(ca)
    return (np.maximum(0.0, (zoom - 1.0) / 2.0 * width - turn * height / 2.0),
            np.maximum(0.0, (zoom - 1.0) / 2.0 * height - turn * width / 2.0))


def _calm(path):
    """A path with its frame-to-frame reading error taken out (a 5-frame binomial).

    For the TURN only. Measured on real footage (2026-11-15): the turn read between two
    frames of a party clip agreed with a second reading of the same frames at only 0.32
    (the shift agreed at 0.97) - at a few hundredths of a degree it is mostly reading
    error, and "correcting" it frame by frame turned the picture by that error. A hand's
    roll is slower than that and is still in the calmed path."""
    import numpy as np

    n = len(path)
    if n < 5:
        return path.copy()
    k = np.array([1.0, 4.0, 6.0, 4.0, 1.0]) / 16.0
    padded = np.concatenate([[path[0]] * 2, path, [path[-1]] * 2])
    return np.convolve(padded, k, mode="valid")


def _jerk(px, py, pa, edges, half: float) -> float:
    """The shake the eye sees: how much the frame-to-frame move CHANGES, mean, in
    pixels (a turn counted as what it does at the corner). A pan, a walk forward or a
    slow sway has a move but hardly any change of it; a trembling hand is all change."""
    import numpy as np

    total, n = 0.0, 0
    for a, b in zip(edges, edges[1:]):
        if b - a < 4:
            continue
        ax, ay, aa = np.diff(px[a:b], 2), np.diff(py[a:b], 2), np.diff(pa[a:b], 2)
        total += float((np.hypot(ax, ay) + np.abs(aa) * half).sum())
        n += len(ax)
    return total / n if n else 0.0


def correction(motion: Motion, fps: float = 30.0) -> Steady:
    """What to do to each frame so the picture follows a smooth path.

    How wide the smoothing is, is chosen for the stretch: a wide one takes out the most
    when the hand only trembles, but on footage that swings about it asks for more room
    than the enlargement gives, the corrections hit that limit and the picture lurches.
    Each width is tried against the limit and the one that leaves the least jerk is kept
    (measured on the owner's party clips, 2026-11-15: one fixed width took 14% off the
    worst of them, the chosen width 65%)."""
    import numpy as np

    times = np.asarray(motion.times, dtype=np.float64)
    n = len(times)
    W, H = motion.width, motion.height
    step = float(np.median(np.diff(times))) if n > 1 else 1.0 / fps
    edges = [0] + sorted(set(int(c) for c in motion.cuts if 0 < int(c) < n)) + [n]
    paths = [np.zeros(n), np.zeros(n), np.zeros(n)]
    for a, b in zip(edges, edges[1:]):
        for src, dst in zip((motion.dx, motion.dy, motion.da), paths):
            raw = np.asarray(src[a:b], dtype=np.float64).copy()
            if len(raw):
                raw[0] = 0.0                          # the first frame of a path has not moved
            dst[a:b] = np.cumsum(raw)
    for a, b in zip(edges, edges[1:]):
        paths[2][a:b] = _calm(paths[2][a:b])
    long_side = float(max(W, H))
    half = math.hypot(W, H) / 2.0
    jerk = _jerk(*paths, edges, half)
    zeros = np.zeros(n)
    out = Steady(times, zeros, zeros.copy(), zeros.copy(), W, H, jerk / long_side)
    if out.shake < STEADY_BELOW:
        out.steady_already = True
        return out
    best = None
    for width in WIDTHS_S:
        sigma = max(1.0, width / 2.0 / max(step, 1e-3))
        corr = [np.zeros(n), np.zeros(n), np.zeros(n)]
        for a, b in zip(edges, edges[1:]):
            if b - a < 3:
                continue
            for path, dst in zip(paths, corr):
                dst[a:b] = _smooth(path[a:b], sigma) - path[a:b]
        need_x = float(np.percentile(np.abs(corr[0]) + np.abs(corr[2]) * H / 2.0, 98)) / W
        need_y = float(np.percentile(np.abs(corr[1]) + np.abs(corr[2]) * W / 2.0, 98)) / H
        zoom = float(min(MAX_ZOOM, max(MIN_ZOOM, 1.0 + 2.0 * max(need_x, need_y) + 0.004)))
        rx, ry = _room(zoom, corr[2], W, H)
        cx, cy = np.clip(corr[0], -rx, rx), np.clip(corr[1], -ry, ry)
        left = _jerk(paths[0] + cx, paths[1] + cy, paths[2] + corr[2], edges, half)
        # A narrower smoothing has to be clearly better to be preferred: the wider one
        # also takes out the slow sway.
        if best is None or left < best[0] * 0.92:
            best = (left, zoom, cx, cy, corr[2])
    _left, out.zoom, out.cx, out.cy, out.ca = best
    return out


def _limit(st: Steady, zoom: float) -> None:
    """Corrections no larger than the file's enlargement can cover: past that the edge
    would slide into the picture, so the rest of that shake is left in."""
    import numpy as np

    rx, ry = _room(zoom, st.ca, st.width, st.height)
    st.cx, st.cy = np.clip(st.cx, -rx, rx), np.clip(st.cy, -ry, ry)
    st.zoom = zoom


class FileSteady:
    """Every steadied stretch of one file; `matrix(t)` is the move for the frame at
    source second `t` (None where the file is left alone)."""

    def __init__(self, parts: list):
        self.parts = [p for p in parts if p is not None]
        shaky = [p for p in self.parts if p.moved]
        # One enlargement for the whole file: two pieces of one take cut together must
        # not differ in size.
        self.zoom = max((p.zoom for p in shaky), default=1.0)
        for p in shaky:
            _limit(p, self.zoom)
        self.active = bool(shaky)

    def _part(self, t: float) -> Optional[Steady]:
        best, gap = None, None
        for p in self.parts:
            a, b = p.span
            d = 0.0 if a <= t <= b else min(abs(t - a), abs(t - b))
            if gap is None or d < gap:
                best, gap = p, d
        return best if gap is not None and gap <= 1.0 else None

    def matrix(self, t: float):
        import numpy as np

        if not self.active:
            return None
        p = self._part(t)
        if p is None:
            return None
        i = int(np.searchsorted(p.times, t))
        i = min(len(p.times) - 1, max(0, i))
        if i > 0 and abs(p.times[i - 1] - t) <= abs(p.times[i] - t):
            i -= 1
        z = self.zoom
        if not p.moved:
            cx = cy = ca = 0.0
        else:
            cx, cy, ca = float(p.cx[i]), float(p.cy[i]), float(p.ca[i])
        c, s = math.cos(ca) * z, math.sin(ca) * z
        mx, my = p.width / 2.0, p.height / 2.0
        # About the middle of the frame: p' = z·R(p - m) + m + shift
        return np.array([[c, -s, mx - c * mx + s * my + cx],
                         [s, c, my - s * mx - c * my + cy]], dtype=np.float64)

    def report(self) -> dict:
        """What was measured: the shake of the steadied stretches before, and after on
        the trial; how many stretches were steady already or gained too little."""
        shaky = [p for p in self.parts if p.moved]
        frames = sum(len(p.times) for p in shaky)
        tried = [p for p in shaky if p.after is not None]
        return {"pieces": len(self.parts), "steadied": len(shaky),
                "already_steady": sum(1 for p in self.parts if p.steady_already),
                "no_gain": sum(1 for p in self.parts if p.no_gain),
                "frames": frames,
                "before": round(sum(p.shake * len(p.times) for p in shaky) / frames, 5) if frames else None,
                "after": (round(sum(p.after * len(p.times) for p in tried) / sum(len(p.times) for p in tried), 5)
                          if tried else None),
                "zoom": round(self.zoom, 3)}


def merged(ranges: list) -> list:
    """Stretches of one file, joined where they nearly touch."""
    out: list = []
    for a, b in sorted((float(a), float(b)) for a, b in ranges if b > a):
        if out and a - out[-1][1] <= MERGE_GAP_S:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def trial(path: Path, steady: "FileSteady", start: float, end: float, *, cancelled=None) -> Optional[float]:
    """The shake left when the corrections are really applied: the stretch is read again
    on the small copy with every frame moved as the film will move it, by the same
    reading the shake was measured with. None when it cannot be read."""
    cv2 = _cv2()
    if cv2 is None:
        return None
    m = _measure(cv2, Path(path), start, end, cancelled, warp=steady.matrix)
    return None if m is None else correction(m).shake


def for_file(path: Path, ranges: list, *, cancelled=None) -> Optional[FileSteady]:
    """The corrections for the stretches of `path` a film uses - kept only where a
    trial shows they make the picture steadier (MIN_GAIN)."""
    parts = []
    for a, b in merged(ranges):
        m = measure(Path(path), max(0.0, a - PAD_S), b + PAD_S, cancelled=cancelled)
        if m is not None:
            parts.append(correction(m))
    if not parts:
        return None
    found = FileSteady(parts)
    if not found.active:
        return found
    for p in parts:
        if not p.moved:
            continue
        p.after = trial(path, found, *p.span, cancelled=cancelled)
        if p.after is not None and p.after > p.shake * (1.0 - MIN_GAIN):
            p.no_gain = True
    return FileSteady(parts) if any(p.no_gain for p in parts) else found


def shake_of(path: Path, start: float = 0.0, end: Optional[float] = None) -> Optional[float]:
    """How much a file shakes (mean jerk as a share of its long side): the same reading
    the correction is made from."""
    m = measure(Path(path), start, end)
    return None if m is None else correction(m).shake


def warp_yuv(arr, height: int, matrix):
    """The move applied to a yuv420p frame (height*3/2 x width) in place: the Y plane,
    and the half-size U and V planes by the same move at half the distance."""
    cv2 = _cv2()
    if cv2 is None or matrix is None:
        return arr
    width = arr.shape[1]
    if width % 2 or height % 2:
        return arr
    # The planes by ELEMENT, not by row: a height of 4n+2 puts the chroma mid-row.
    flat = arr.reshape(-1)
    q = (width // 2) * (height // 2)
    Yp = flat[:width * height].reshape(height, width)
    Up = flat[width * height:width * height + q].reshape(height // 2, width // 2)
    Vp = flat[width * height + q:width * height + 2 * q].reshape(height // 2, width // 2)
    Yp[:] =cv2.warpAffine(Yp, matrix, (width, height), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    half = matrix.copy()
    half[:, 2] *= 0.5
    for plane in (Up, Vp):
        plane[:] = cv2.warpAffine(plane, half, (width // 2, height // 2), flags=cv2.INTER_LINEAR,
                                  borderMode=cv2.BORDER_REPLICATE)
    return arr
