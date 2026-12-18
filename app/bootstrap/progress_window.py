"""The 「小言 AI 正在準備」 window shown while the launcher gets 小言 ready.

Owner, 2026-11-20: the old window was a plain Windows dialog with a stock progress bar
that stopped and jumped. This one is a per-pixel-alpha layered window drawn here: a
rounded card in 小言's blue and cream with a soft shadow, a breathing orb, a progress bar
that eases to each new value with a light sweeping over it, and the real step text.

Standard library only (ctypes + GDI): it runs on the bundled Python before any package
exists. Drawing is done once for the still parts; a frame only copies prepared rows,
so it costs a millisecond or two and never slows the setup it reports on.
"""
from __future__ import annotations

import ctypes
import math
import struct
import sys
import threading
import time
import zlib
from ctypes import wintypes
from pathlib import Path
from typing import Callable

try:
    from . import orb_picture
except ImportError:                       # copied out and run on its own
    import orb_picture  # type: ignore

CLASS_NAME = "XiaoyanLauncherWindow"
WINDOW_TITLE = "小言 AI 正在準備"

# ---- colours (B, G, R order is handled when packing) -------------------------------
CARD_TOP = (255, 255, 255)
CARD_BOTTOM = (251, 247, 239)          # cream
CARD_EDGE = (218, 226, 239)
ACCENT_A = (58, 120, 230)              # the orb's blues (#3A78E6 -> #5FB6F5)
ACCENT_B = (95, 182, 245)
TRACK = (231, 237, 246)
SHADOW = (24, 44, 86)
TITLE_INK = (28, 38, 62)
STATUS_INK = (58, 72, 99)
DETAIL_INK = (124, 134, 154)
BRAND_INK = (42, 95, 200)

# ---- layout in logical pixels (scaled by the screen's DPI) --------------------------
CARD_W, CARD_H, RADIUS = 500, 200, 20
MARGIN_L, MARGIN_R, MARGIN_T, MARGIN_B = 30, 30, 22, 40
SHADOW_DY, SHADOW_SIGMA, SHADOW_ALPHA = 10, 11.0, 0.20
ORB_R, ORB_CX, ORB_CY = 27, 64, 62      # ball centre, relative to the card
TEXT_X = 126
BAR_Y, BAR_H = 104, 8
PERCENT_W = 44

_WIN = sys.platform == "win32"


def _mix(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def _clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else hi if v > hi else v


def _rr_distance(px, py, cx, cy, hw, hh, r):
    """Signed distance from a point to a rounded rectangle (negative inside)."""
    qx = abs(px - cx) - (hw - r)
    qy = abs(py - cy) - (hh - r)
    ox, oy = (qx if qx > 0 else 0.0), (qy if qy > 0 else 0.0)
    return math.hypot(ox, oy) + min(max(qx, qy), 0.0) - r


def _px(rgb, a):
    """Premultiplied BGRA bytes for a colour with alpha 0..1."""
    a = _clamp(a)
    return bytes((int(rgb[2] * a + 0.5), int(rgb[1] * a + 0.5), int(rgb[0] * a + 0.5), int(a * 255 + 0.5)))


class Layout:
    def __init__(self, scale: float):
        s = self.s = max(1.0, scale)
        S = self.S = lambda v: int(round(v * s))
        self.card_x, self.card_y = S(MARGIN_L), S(MARGIN_T)
        self.card_w, self.card_h, self.radius = S(CARD_W), S(CARD_H), S(RADIUS)
        self.w = self.card_x + self.card_w + S(MARGIN_R)
        self.h = self.card_y + self.card_h + S(MARGIN_B)
        cx, cy = self.card_x, self.card_y
        self.orb_cx, self.orb_cy, self.orb_r = cx + S(ORB_CX), cy + S(ORB_CY), S(ORB_R)
        self.orb_patch = orb_picture.size_for(s)          # the ball's picture, square
        self.orb_x0 = self.orb_cx - self.orb_patch // 2
        self.orb_y0 = self.orb_cy - self.orb_patch // 2
        tx = cx + S(TEXT_X)
        right = cx + self.card_w - S(28)
        self.title_rect = (tx, cy + S(26), right, cy + S(54))
        self.status_rect = (tx, cy + S(60), right, cy + S(84))
        self.bar_x, self.bar_y = tx, cy + S(BAR_Y)
        self.bar_w = right - S(PERCENT_W) - tx
        self.bar_h = S(BAR_H)
        self.percent_rect = (right - S(PERCENT_W) + S(6), self.bar_y - S(6), right, self.bar_y + self.bar_h + S(6))
        self.detail_rect = (tx, cy + S(126), right, cy + self.card_h - S(18))
        self.brand_rect = (cx + S(20), cy + S(118), cx + S(108), cy + S(138))


def _card_row_color(layout: Layout, py: float):
    t = _clamp((py - layout.card_y) / max(1, layout.card_h))
    return _mix(CARD_TOP, CARD_BOTTOM, t)


def render_background(layout: Layout) -> bytearray:
    """Shadow + card, premultiplied BGRA, top-down rows."""
    L = layout
    w, h = L.w, L.h
    out = bytearray(w * h * 4)
    hw, hh = L.card_w / 2.0, L.card_h / 2.0
    ccx, ccy = L.card_x + hw, L.card_y + hh
    scx, scy = ccx, ccy + SHADOW_DY * L.s
    sigma = SHADOW_SIGMA * L.s
    tight = 2.5 * L.s
    r = float(L.radius)
    edge = CARD_EDGE

    def pixel(px, py, card_color):
        d = _rr_distance(px, py, ccx, ccy, hw, hh, r)
        cov = _clamp(0.5 - d)
        if cov >= 1.0 and d < -1.5:
            col = card_color
        else:
            inner = _clamp(-d - 0.5)
            col = _mix(edge, card_color, inner)
        if cov >= 1.0:
            return _px(col, 1.0)
        ds = _rr_distance(px, py, scx, scy, hw, hh, r)
        sa = SHADOW_ALPHA * 0.5 * math.erfc(ds / (sigma * 1.41421356))
        sa += 0.07 * 0.5 * math.erfc(d / (tight * 1.41421356))
        sa = _clamp(sa)
        # card (coverage cov) over shadow (alpha sa)
        a = cov + sa * (1 - cov)
        if a <= 0:
            return b"\x00\x00\x00\x00"
        rgb = (col[0] * cov + SHADOW[0] * sa * (1 - cov),
               col[1] * cov + SHADOW[1] * sa * (1 - cov),
               col[2] * cov + SHADOW[2] * sa * (1 - cov))
        return bytes((int(rgb[2] + 0.5), int(rgb[1] + 0.5), int(rgb[0] + 0.5), int(a * 255 + 0.5)))

    # Columns whose distance does not depend on x (the straight middle of the card)
    # are worked out once per row and repeated; the corners and the margins are worked
    # out pixel by pixel on the left and mirrored to the right.
    mid_l = int(math.ceil(L.card_x + r + 1))
    mid_r = w - mid_l
    for y in range(h):
        py = y + 0.5
        row = y * w * 4
        card_color = _card_row_color(L, py)
        left = bytearray()
        for x in range(mid_l):
            left += pixel(x + 0.5, py, card_color)
        out[row:row + mid_l * 4] = left
        mid = pixel(ccx, py, card_color)
        out[row + mid_l * 4:row + mid_r * 4] = mid * (mid_r - mid_l)
        right = bytearray()
        for x in range(mid_l - 1, -1, -1):
            right += left[x * 4:x * 4 + 4]
        out[row + mid_r * 4:row + w * 4] = right
    return out


def _blend_over(dst: bytearray, off: int, rgb, a: float) -> None:
    """Paint a straight colour with alpha `a` over an opaque premultiplied pixel."""
    if a <= 0.002:
        return
    inv = 1.0 - a
    dst[off] = int(dst[off] * inv + rgb[2] * a + 0.5)
    dst[off + 1] = int(dst[off + 1] * inv + rgb[1] * a + 0.5)
    dst[off + 2] = int(dst[off + 2] * inv + rgb[0] * a + 0.5)


def render_orb_frame(layout: Layout, base: bytes, glow: float) -> bytes:
    """The orb patch (square, `orb_patch` wide) over the card for one glow level."""
    L = layout
    n = L.orb_patch
    out = bytearray()
    W = L.w
    for y in range(n):
        off = ((L.orb_y0 + y) * W + L.orb_x0) * 4
        out += base[off:off + n * 4]
    R = float(L.orb_r)
    c = n / 2.0
    hx, hy = c - 0.38 * R, c - 0.42 * R
    halo_w = 9.0 * L.s
    for y in range(n):
        py = y + 0.5
        for x in range(n):
            px = x + 0.5
            dist = math.hypot(px - c, py - c)
            i = (y * n + x) * 4
            if dist > R - 0.5:
                g = math.exp(-((dist - R) / halo_w) ** 2) * (0.20 + 0.32 * glow)
                _blend_over(out, i, (110, 170, 255), g)
            cov = _clamp(R + 0.5 - dist)
            if cov <= 0:
                continue
            t = _clamp(math.hypot(px - hx, py - hy) / (1.55 * R))
            if t < 0.45:
                col = _mix((178, 226, 255), (94, 151, 239), t / 0.45)
            else:
                col = _mix((94, 151, 239), (36, 84, 196), (t - 0.45) / 0.55)
            rim = _clamp((dist - 0.72 * R) / (0.28 * R))
            col = _mix(col, (130, 196, 255), rim * 0.35 * (0.6 + 0.4 * glow))
            spec = math.hypot((px - (c - 0.30 * R)) / 1.25, py - (c - 0.48 * R)) / (0.36 * R)
            if spec < 1.0:
                col = _mix(col, (255, 255, 255), (1.0 - spec) ** 2 * 0.75)
            _blend_over(out, i, col, cov)
    return bytes(out)


def render_bar_strips(layout: Layout, base: bytes):
    """The bar's empty track and its completely filled look, as rows over the card."""
    L = layout
    pad = 2
    x0, y0 = L.bar_x - pad, L.bar_y - pad
    bw, bh = L.bar_w + 2 * pad, L.bar_h + 2 * pad
    r = L.bar_h / 2.0
    cx, cy = L.bar_x + L.bar_w / 2.0, L.bar_y + L.bar_h / 2.0
    track, fill = bytearray(), bytearray()
    for y in range(bh):
        off = ((y0 + y) * L.w + x0) * 4
        track += base[off:off + bw * 4]
    fill[:] = track
    for y in range(bh):
        py = y0 + y + 0.5
        for x in range(bw):
            px = x0 + x + 0.5
            cov = _clamp(0.5 - _rr_distance(px, py, cx, cy, L.bar_w / 2.0, L.bar_h / 2.0, r))
            if cov <= 0:
                continue
            i = (y * bw + x) * 4
            _blend_over(track, i, TRACK, cov)
            _blend_over(fill, i, fill_color(L, px), cov)
    return bytes(track), bytes(fill), (x0, y0, bw, bh)


def fill_color(layout: Layout, px: float):
    t = _clamp((px - layout.bar_x) / max(1, layout.bar_w))
    return _mix(ACCENT_A, ACCENT_B, t)


def ease(current: float, target: float, dt: float, half_life: float = 0.18) -> float:
    """Move toward the target smoothly whatever the frame rate."""
    if target <= current:
        return current                                     # never runs backwards
    k = 1.0 - 0.5 ** (dt / half_life)
    nxt = current + (target - current) * k
    return target if target - nxt < 0.05 else nxt


class Frames:
    """Composes one frame from the prepared parts. Independent of any window, so it can
    be rendered to a picture for review and tested without a screen."""

    ORB_FRAMES = 14
    SWEEP_S = 1.9

    def __init__(self, layout: Layout, background: bytes, picture=None):
        """`picture` = (frames, meta) of the real ball's rest loop (orb_picture.find);
        without it a ball is drawn here."""
        self.L = layout
        self.text_bg = bytearray(background)
        self.base = bytes(background)
        self.frame = bytearray(background)
        self.picture = picture
        self.loop_s = orb_picture.LOOP_S
        if picture:
            self.loop_s = float(picture[1].get("loop_s") or orb_picture.LOOP_S)
            # the card's colour under each row of the picture (B, G, R)
            self.under = [tuple(self.base[((layout.orb_y0 + y) * layout.w + layout.orb_x0) * 4:][:3])
                          for y in range(layout.orb_patch)]
            self.orb: list[bytes | None] = [None] * len(picture[0])
        else:
            self.orb = [None] * self.ORB_FRAMES
        self.track, self.fill, self.bar_box = render_bar_strips(layout, self.base)
        self.started = time.perf_counter()

    def set_text_background(self, data: bytes) -> None:
        # Words are never drawn where the orb or the bar are (see Layout), so their
        # prepared pictures stay valid when the words change.
        self.text_bg[:] = data

    def _orb_frame(self, k: int) -> bytes | None:
        if self.orb[k] is None and self.picture:
            frames, meta = self.picture
            src = int(meta["w"])
            frame = orb_picture.resample(frames[k], src, self.L.orb_patch)
            self.orb[k] = orb_picture.composite(frame, self.under)
        elif self.orb[k] is None:
            glow = 0.5 - 0.5 * math.cos(math.pi * k / (self.ORB_FRAMES - 1))
            self.orb[k] = render_orb_frame(self.L, self.base, glow)
        return self.orb[k]

    def prepare_one(self) -> bool:
        """Render one orb frame not made yet; False when all are ready."""
        for k, f in enumerate(self.orb):
            if f is None:
                self._orb_frame(k)
                return True
        return False

    def compose(self, now: float, fraction: float) -> bytearray:
        L = self.L
        W = L.w
        fr = self.frame
        fr[:] = self.text_bg
        count = len(self.orb)
        if self.picture:
            # the real ball's rest loop, at its own pace
            want = int((now - self.started) / self.loop_s * count) % count
        else:
            # breathing, ping-pong through the prepared glow levels
            t = (now - self.started) / 2.6
            phase = 0.5 - 0.5 * math.cos(2 * math.pi * t)
            want = int(round(phase * (count - 1)))
        k = want if self.orb[want] is not None else next(
            (i for i in sorted(range(count), key=lambda i: abs(i - want)) if self.orb[i] is not None), None)
        if k is not None:
            patch = self.orb[k]
            n = L.orb_patch
            for y in range(n):
                off = ((L.orb_y0 + y) * W + L.orb_x0) * 4
                fr[off:off + n * 4] = patch[y * n * 4:(y + 1) * n * 4]
        # bar
        x0, y0, bw, bh = self.bar_box
        fill_end = L.bar_x + L.bar_w * _clamp(fraction)
        r = L.bar_h / 2.0
        cut = max(0, min(bw, int(math.floor(fill_end - r)) - x0))
        for y in range(bh):
            so = y * bw * 4
            off = ((y0 + y) * W + x0) * 4
            fr[off:off + cut * 4] = self.fill[so:so + cut * 4]
            fr[off + cut * 4:off + bw * 4] = self.track[so + cut * 4:so + bw * 4]
        if fraction > 0:
            # the rounded end of the filled part, worked out for this width
            hw = max(r, (fill_end - L.bar_x) / 2.0)
            cx = L.bar_x + hw
            cy = L.bar_y + L.bar_h / 2.0
            for y in range(bh):
                py = y0 + y + 0.5
                for x in range(cut, min(bw, int(fill_end - x0) + 2)):
                    px = x0 + x + 0.5
                    cov = _clamp(0.5 - _rr_distance(px, py, cx, cy, hw, L.bar_h / 2.0, r))
                    if cov > 0:
                        _blend_over(fr, ((y0 + y) * W + x0 + x) * 4, fill_color(L, px), cov)
            # a soft light sweeping along the filled part
            span = fill_end - L.bar_x
            if span > 6 * L.s:
                band = 46 * L.s
                pos = ((now - self.started) % self.SWEEP_S) / self.SWEEP_S
                centre = L.bar_x - band + (span + 2 * band) * pos
                lo = max(int(centre - band), L.bar_x + 1)
                hi = min(int(centre + band), int(fill_end - r))
                for x in range(lo, hi):
                    a = 0.42 * math.exp(-((x + 0.5 - centre) / (band * 0.45)) ** 2)
                    if a < 0.01:
                        continue
                    for y in range(2, bh - 2):
                        _blend_over(fr, ((y0 + y) * W + x) * 4, (255, 255, 255), a)
        return fr


# ---------------------------------------------------------------- PNG (for review) ---
def to_png(layout: Layout, frame: bytes, path: Path, backdrop=(214, 222, 233)) -> None:
    """Write a frame over a plain backdrop as a PNG - a preview without a screen."""
    w, h = layout.w, layout.h
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            i = (y * w + x) * 4
            b, g, r, a = frame[i], frame[i + 1], frame[i + 2], frame[i + 3]
            inv = 1 - a / 255.0
            raw += bytes((min(255, int(r + backdrop[0] * inv + 0.5)),
                          min(255, int(g + backdrop[1] * inv + 0.5)),
                          min(255, int(b + backdrop[2] * inv + 0.5))))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))
    Path(path).write_bytes(png)


# ---------------------------------------------------------------- Win32 ---------------
if _WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
                    ("hIconSm", wintypes.HICON)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                    ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                    ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                    ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]

    def _fn(dll, name, restype, *argtypes):
        f = getattr(dll, name)
        f.restype = restype
        f.argtypes = list(argtypes)
        return f

    H = wintypes.HANDLE
    RegisterClassExW = _fn(_user32, "RegisterClassExW", wintypes.ATOM, ctypes.POINTER(WNDCLASSEXW))
    CreateWindowExW = _fn(_user32, "CreateWindowExW", wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR,
                          wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                          ctypes.c_int, wintypes.HWND, H, wintypes.HINSTANCE, ctypes.c_void_p)
    DefWindowProcW = _fn(_user32, "DefWindowProcW", LRESULT, wintypes.HWND, wintypes.UINT,
                         wintypes.WPARAM, wintypes.LPARAM)
    DestroyWindow = _fn(_user32, "DestroyWindow", wintypes.BOOL, wintypes.HWND)
    ShowWindow = _fn(_user32, "ShowWindow", wintypes.BOOL, wintypes.HWND, ctypes.c_int)
    SetForegroundWindow = _fn(_user32, "SetForegroundWindow", wintypes.BOOL, wintypes.HWND)
    SetWindowPos = _fn(_user32, "SetWindowPos", wintypes.BOOL, wintypes.HWND, wintypes.HWND, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
    FindWindowW = _fn(_user32, "FindWindowW", wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
    IsWindowVisible = _fn(_user32, "IsWindowVisible", wintypes.BOOL, wintypes.HWND)
    PostMessageW = _fn(_user32, "PostMessageW", wintypes.BOOL, wintypes.HWND, wintypes.UINT,
                       wintypes.WPARAM, wintypes.LPARAM)
    PostQuitMessage = _fn(_user32, "PostQuitMessage", None, ctypes.c_int)
    GetMessageW = _fn(_user32, "GetMessageW", wintypes.BOOL, ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                      wintypes.UINT, wintypes.UINT)
    TranslateMessage = _fn(_user32, "TranslateMessage", wintypes.BOOL, ctypes.POINTER(wintypes.MSG))
    DispatchMessageW = _fn(_user32, "DispatchMessageW", LRESULT, ctypes.POINTER(wintypes.MSG))
    SetTimer = _fn(_user32, "SetTimer", ctypes.c_size_t, wintypes.HWND, ctypes.c_size_t, wintypes.UINT,
                   ctypes.c_void_p)
    KillTimer = _fn(_user32, "KillTimer", wintypes.BOOL, wintypes.HWND, ctypes.c_size_t)
    GetDC = _fn(_user32, "GetDC", wintypes.HDC, wintypes.HWND)
    ReleaseDC = _fn(_user32, "ReleaseDC", ctypes.c_int, wintypes.HWND, wintypes.HDC)
    UpdateLayeredWindow = _fn(_user32, "UpdateLayeredWindow", wintypes.BOOL, wintypes.HWND, wintypes.HDC,
                              ctypes.POINTER(wintypes.POINT), ctypes.POINTER(SIZE), wintypes.HDC,
                              ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
                              ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD)
    LoadImageW = _fn(_user32, "LoadImageW", H, wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                     ctypes.c_int, ctypes.c_int, wintypes.UINT)
    LoadCursorW = _fn(_user32, "LoadCursorW", H, wintypes.HINSTANCE, ctypes.c_void_p)
    SystemParametersInfoW = _fn(_user32, "SystemParametersInfoW", wintypes.BOOL, wintypes.UINT,
                                wintypes.UINT, ctypes.c_void_p, wintypes.UINT)
    DrawTextW = _fn(_user32, "DrawTextW", ctypes.c_int, wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int,
                    ctypes.POINTER(wintypes.RECT), wintypes.UINT)
    MessageBoxW = _fn(_user32, "MessageBoxW", ctypes.c_int, wintypes.HWND, wintypes.LPCWSTR,
                      wintypes.LPCWSTR, wintypes.UINT)
    CreateCompatibleDC = _fn(_gdi32, "CreateCompatibleDC", wintypes.HDC, wintypes.HDC)
    DeleteDC = _fn(_gdi32, "DeleteDC", wintypes.BOOL, wintypes.HDC)
    CreateDIBSection = _fn(_gdi32, "CreateDIBSection", wintypes.HBITMAP, wintypes.HDC,
                           ctypes.POINTER(BITMAPINFO), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                           H, wintypes.DWORD)
    SelectObject = _fn(_gdi32, "SelectObject", H, wintypes.HDC, H)
    DeleteObject = _fn(_gdi32, "DeleteObject", wintypes.BOOL, H)
    CreateFontW = _fn(_gdi32, "CreateFontW", wintypes.HFONT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                      ctypes.c_int, ctypes.c_int, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                      wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                      wintypes.LPCWSTR)
    SetTextColor = _fn(_gdi32, "SetTextColor", wintypes.COLORREF, wintypes.HDC, wintypes.COLORREF)
    SetBkMode = _fn(_gdi32, "SetBkMode", ctypes.c_int, wintypes.HDC, ctypes.c_int)
    GdiFlush = _fn(_gdi32, "GdiFlush", wintypes.BOOL)

WM_DESTROY, WM_CLOSE, WM_TIMER, WM_NCHITTEST, WM_APP = 0x0002, 0x0010, 0x0113, 0x0084, 0x8000
WM_APP_CALL = WM_APP + 1
HTCAPTION = 2
WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TOPMOST, WS_EX_APPWINDOW = 0x00080000, 0x00000008, 0x00040000
DT_LEFT, DT_RIGHT, DT_CENTER, DT_VCENTER = 0x0, 0x2, 0x1, 0x4
DT_WORDBREAK, DT_SINGLELINE, DT_END_ELLIPSIS, DT_NOPREFIX = 0x10, 0x20, 0x8000, 0x800
MB_OK, MB_ICONERROR, MB_ICONWARNING, MB_ABORTRETRYIGNORE = 0x0, 0x10, 0x30, 0x2
MB_TOPMOST, MB_SETFOREGROUND = 0x40000, 0x10000
IDABORT, IDRETRY, IDIGNORE = 3, 4, 5


def make_dpi_aware() -> float:
    """Per-monitor DPI awareness, so the window is sharp; returns the scale."""
    if not _WIN:
        return 1.0
    try:
        _user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        try:
            ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            try:
                _user32.SetProcessDPIAware()
            except (AttributeError, OSError):
                pass
    try:
        _user32.GetDpiForSystem.restype = wintypes.UINT
        return max(1.0, _user32.GetDpiForSystem() / 96.0)
    except (AttributeError, OSError):
        return 1.0


def find_existing() -> int:
    if not _WIN:
        return 0
    return int(FindWindowW(CLASS_NAME, None) or 0)


def bring_forward(hwnd: int) -> bool:
    if not (_WIN and hwnd):
        return False
    ShowWindow(hwnd, 5)                       # SW_SHOW
    return bool(SetForegroundWindow(hwnd))


class ProgressWindow:
    """The window, its message loop on the calling thread, and a thread-safe API for
    the setup work running beside it."""

    TICK_MS = 15
    FADE_IN_S, FADE_OUT_S = 0.22, 0.18

    def __init__(self, icon: Path | None = None, data_root: Path | None = None):
        self._lock = threading.Lock()
        self._title = "正在準備小言 AI"
        self._status = "正在啟動…"
        self._detail = ""
        self._target = 0.03
        self._shown = 0.0
        self._percent_drawn = -1
        self._text_version = 0
        self._text_drawn = -1
        self._closing_at: float | None = None
        self._calls: list[Callable[[], None]] = []
        self.icon = icon
        self.data_root = data_root
        self.hwnd = 0
        self._last = time.perf_counter()
        self._opened = 0.0
        self._placed = False

    # ---- called from the setup thread -----------------------------------------------
    def set_title(self, text: str) -> None:
        with self._lock:
            self._title, self._text_version = text, self._text_version + 1

    def set_step(self, text: str, percent: float) -> None:
        with self._lock:
            self._status = text
            self._target = max(self._target, _clamp(percent / 100.0))
            self._text_version += 1

    def set_detail(self, text: str) -> None:
        with self._lock:
            if text != self._detail:
                self._detail, self._text_version = text, self._text_version + 1

    @property
    def detail(self) -> str:
        with self._lock:
            return self._detail

    def close(self) -> None:
        self._post(lambda: self._begin_close())

    def message(self, text: str, title: str = "小言 AI", flags: int = MB_OK | MB_ICONERROR) -> int:
        """A message box brought forward once (called from the setup thread). Like the
        window, it is not kept above everything: the owner can go on working over it."""
        if not _WIN:
            return IDIGNORE
        return MessageBoxW(None, text, title, flags | MB_SETFOREGROUND)

    # ---- window ---------------------------------------------------------------------
    def _post(self, fn: Callable[[], None]) -> None:
        with self._lock:
            self._calls.append(fn)
        if self.hwnd:
            PostMessageW(self.hwnd, WM_APP_CALL, 0, 0)

    def _begin_close(self) -> None:
        if self._closing_at is None:
            self._closing_at = time.perf_counter()

    def run(self, work: Callable[["ProgressWindow"], None]) -> None:
        """Show the window and run `work(self)` on another thread until it returns.
        If the window cannot be made, the work still runs - without a picture."""
        try:
            if not _WIN:
                raise OSError("no window on this system")
            scale = make_dpi_aware()
            self.L = Layout(scale)
            try:
                picture = orb_picture.find(self.L.orb_patch, self.data_root)
            except Exception:  # noqa: BLE001 - a missing picture only means the drawn ball
                picture = None
            self.frames = Frames(self.L, render_background(self.L), picture)
            self.frames.prepare_one()
            # The other glow levels are drawn beside the window (a frame needs ~1 ms of
            # the interpreter, so the animation keeps its pace while they are made).
            threading.Thread(target=self._prepare_orb, name="xiaoyan-orb-frames", daemon=True).start()
            self._fonts()
            self._create_window()
            if not self.hwnd:
                raise OSError("window not created")
        except Exception:  # noqa: BLE001 - the setup matters more than its window
            self.hwnd = 0
            work(self)
            return
        worker = threading.Thread(target=self._work, args=(work,), name="xiaoyan-setup", daemon=True)
        worker.start()
        msg = wintypes.MSG()
        while GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            TranslateMessage(ctypes.byref(msg))
            DispatchMessageW(ctypes.byref(msg))
        worker.join(timeout=5)
        self._release()

    def _prepare_orb(self):
        try:
            while self.frames.prepare_one():
                time.sleep(0.001)
        except Exception:  # noqa: BLE001
            pass

    def _work(self, work):
        try:
            work(self)
        finally:
            self.close()

    def _fonts(self):
        L = self.L

        def font(pt, weight):
            px = int(round(pt * 96 / 72 * L.s))
            return CreateFontW(-px, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, "Microsoft JhengHei UI")

        self.f_title = font(15, 700)
        self.f_status = font(10.5, 400)
        self.f_detail = font(9, 400)
        self.f_percent = font(9.5, 600)
        self.f_brand = font(8.5, 700)

    def _create_window(self):
        L = self.L
        self._wndproc = WNDPROC(self._proc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.lpszClassName = CLASS_NAME
        wc.hCursor = LoadCursorW(None, ctypes.c_void_p(32512))
        if self.icon and Path(self.icon).is_file():
            big = LoadImageW(None, str(self.icon), 1, 0, 0, 0x10 | 0x40)
            wc.hIcon = big
            wc.hIconSm = LoadImageW(None, str(self.icon), 1, 16, 16, 0x10)
        RegisterClassExW(ctypes.byref(wc))
        area = wintypes.RECT()
        SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0)          # SPI_GETWORKAREA
        x = area.left + (area.right - area.left - L.w) // 2
        y = area.top + (area.bottom - area.top - L.h) // 2 - L.S(30)
        # Not topmost (owner, 2026-11-20: 「使用者要用電腦就可以擋住這個 不要讓他一直在最上層」):
        # it opens in front, and any window the owner turns to covers it. It sits on the
        # taskbar (WS_EX_APPWINDOW) to be found again.
        self.hwnd = CreateWindowExW(WS_EX_LAYERED | WS_EX_APPWINDOW, CLASS_NAME,
                                    WINDOW_TITLE, WS_POPUP, x, y, L.w, L.h, None, None, None, None)
        self._pos = wintypes.POINT(x, y)
        # one DIB the frames are copied into and the text is drawn on
        screen = GetDC(None)
        self.mem_dc = CreateCompatibleDC(screen)
        ReleaseDC(None, screen)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth, bmi.bmiHeader.biHeight = L.w, -L.h
        bmi.bmiHeader.biPlanes, bmi.bmiHeader.biBitCount = 1, 32
        self.bits = ctypes.c_void_p()
        self.dib = CreateDIBSection(self.mem_dc, ctypes.byref(bmi), 0, ctypes.byref(self.bits), None, 0)
        self.old_bmp = SelectObject(self.mem_dc, self.dib)
        SetBkMode(self.mem_dc, 1)
        self._redraw_text()
        self._opened = self._last = time.perf_counter()
        self._present(0)
        # Shown in front without taking the keyboard: a start at logon or after an update
        # must not pull focus from what the owner is typing in.
        ShowWindow(self.hwnd, 4)                                         # SW_SHOWNOACTIVATE
        SetTimer(self.hwnd, 1, self.TICK_MS, None)

    def _release(self):
        for f in (self.f_title, self.f_status, self.f_detail, self.f_percent, self.f_brand):
            DeleteObject(f)
        SelectObject(self.mem_dc, self.old_bmp)
        DeleteObject(self.dib)
        DeleteDC(self.mem_dc)
        # The class holds this window's procedure: a second window in the same process
        # would otherwise send its messages to this (finished) one and never close.
        _user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        _user32.UnregisterClassW(CLASS_NAME, None)

    def _draw(self, text, rect, font, ink, flags):
        r = wintypes.RECT(*rect)
        SelectObject(self.mem_dc, font)
        SetTextColor(self.mem_dc, ink[0] | (ink[1] << 8) | (ink[2] << 16))
        DrawTextW(self.mem_dc, text, -1, ctypes.byref(r), flags | DT_NOPREFIX)

    def _redraw_text(self):
        """Draw the words on the card background (only when they change)."""
        L = self.L
        with self._lock:
            title, status, detail = self._title, self._status, self._detail
            version = self._text_version
        percent = max(0, min(100, int(round(self._shown * 100))))
        n = L.w * L.h * 4
        base = self.frames.base
        ctypes.memmove(self.bits, (ctypes.c_char * n).from_buffer_copy(base), n)
        self._draw(title, L.title_rect, self.f_title, TITLE_INK, DT_SINGLELINE | DT_END_ELLIPSIS)
        self._draw(status, L.status_rect, self.f_status, STATUS_INK, DT_SINGLELINE | DT_END_ELLIPSIS)
        self._draw(detail, L.detail_rect, self.f_detail, DETAIL_INK, DT_WORDBREAK | DT_END_ELLIPSIS)
        self._draw(f"{percent}%", L.percent_rect, self.f_percent, STATUS_INK,
                   DT_RIGHT | DT_VCENTER | DT_SINGLELINE)
        self._draw("小言 AI", L.brand_rect, self.f_brand, BRAND_INK, DT_CENTER | DT_SINGLELINE)
        GdiFlush()
        data = bytearray(ctypes.string_at(self.bits, n))
        # GDI leaves the alpha of every pixel it drew at 0; the card under the words is
        # opaque, so those rows are made opaque again.
        for rect in (L.title_rect, L.status_rect, L.detail_rect, L.percent_rect, L.brand_rect):
            x0, y0, x1, y1 = rect
            for y in range(max(0, y0), min(L.h, y1)):
                row = y * L.w * 4
                data[row + x0 * 4 + 3:row + x1 * 4:4] = b"\xff" * (x1 - x0)
        self.frames.set_text_background(bytes(data))
        self._text_drawn = version
        self._percent_drawn = percent

    def _present(self, alpha: int):
        L = self.L
        fr = self.frames.compose(time.perf_counter(), self._shown)
        ctypes.memmove(self.bits, (ctypes.c_char * len(fr)).from_buffer(fr), len(fr))
        blend = BLENDFUNCTION(0, 0, max(0, min(255, alpha)), 1)
        size = SIZE(L.w, L.h)
        src = wintypes.POINT(0, 0)
        screen = GetDC(None)
        # The position is given once; after that the owner may have dragged the window.
        where = None if self._placed else ctypes.byref(self._pos)
        UpdateLayeredWindow(self.hwnd, screen, where, ctypes.byref(size), self.mem_dc,
                            ctypes.byref(src), 0, ctypes.byref(blend), 2)
        ReleaseDC(None, screen)
        self._placed = True

    def _tick(self):
        now = time.perf_counter()
        dt = min(0.1, now - self._last)
        self._last = now
        with self._lock:
            target, version = self._target, self._text_version
        self._shown = ease(self._shown, target, dt)
        percent = int(round(self._shown * 100))
        if version != self._text_drawn or percent != self._percent_drawn:
            self._redraw_text()
        alpha = 255
        opened = now - self._opened
        if opened < self.FADE_IN_S:
            alpha = int(255 * (1 - (1 - opened / self.FADE_IN_S) ** 3))
        if self._closing_at is not None:
            gone = (now - self._closing_at) / self.FADE_OUT_S
            if gone >= 1:
                KillTimer(self.hwnd, 1)
                DestroyWindow(self.hwnd)
                return
            alpha = min(alpha, int(255 * (1 - gone) ** 2))
        self._present(alpha)

    def _proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TIMER:
                self._tick()
                return 0
            if msg == WM_NCHITTEST:
                return HTCAPTION
            if msg == WM_APP_CALL:
                with self._lock:
                    calls, self._calls = self._calls, []
                for fn in calls:
                    fn()
                return 0
            if msg == WM_CLOSE:
                return 0                      # Alt+F4 does not abandon a setup half way
            if msg == WM_DESTROY:
                PostQuitMessage(0)
                return 0
        except Exception:  # noqa: BLE001 - a drawing problem must never stop the setup
            pass
        return DefWindowProcW(hwnd, msg, wparam, lparam)


def demo(seconds: float = 12.0) -> None:
    """Show the window with scripted steps (review / tests); no setup is run."""
    steps = [("檢查小言本機執行環境…", 8, ""), ("準備網路憑證設定…", 32, ""),
             ("檢查套件版本…", 38, ""), ("下載並安裝小言需要的套件…", 46,
              "已進行 0 分 12 秒：正在下載 numpy-2.2.6-cp311-cp311-win_amd64.whl。網路慢時這一步會比較久，請不要關閉。"),
             ("檢查語音套件版本…", 56, ""), ("啟動小言背景守護服務…", 86, ""),
             ("開啟小言對話球…", 96, ""), ("完成，正在開啟小言。", 100, "")]

    def work(win: ProgressWindow):
        per = seconds / len(steps)
        for text, pct, detail in steps:
            win.set_step(text, pct)
            win.set_detail(detail or "請保持網路連線。第一次啟動可能需要幾分鐘。")
            time.sleep(per)

    import os
    data = os.environ.get("XIAOYAN_DATA_ROOT")
    ProgressWindow(Path(__file__).resolve().parents[1] / "orb" / "orb.ico",
                   Path(data) if data else None).run(work)


if __name__ == "__main__":
    demo(float(sys.argv[1]) if len(sys.argv) > 1 else 12.0)
