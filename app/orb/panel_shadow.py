"""A soft shadow and smooth corners behind the chat panel.

The panel is a borderless Tk window cut to a rounded rectangle with SetWindowRgn.
A region has no anti-aliasing, and the 1px outline it used to carry was cut away
at the corners and kept along the straight edges - the owner saw 「有些地方有線，
有些地方沒線」. The outline is gone. This layered window sits directly under the
panel and paints, with real per-pixel alpha, a blurred shadow plus an
anti-aliased white body whose corner radius is a little SMALLER than the panel's
region: the panel's stair-stepped corner pixels are all inside the smooth curve,
and the sliver between them is filled by the smooth body underneath.

Windows only. Elsewhere (and if anything fails) the panel simply has no shadow.
"""
from __future__ import annotations

import ctypes
import tkinter as tk

from PIL import Image, ImageDraw, ImageFilter

from app.orb import layered

MARGIN = 18          # room for the blur around the panel
BODY_RADIUS = 14     # the smooth corner painted here
REGION_DIAMETER = 34  # CreateRoundRectRgn takes a diameter: radius 17 > BODY_RADIUS
_SS = 4              # corner supersampling
_SHADOW_RGB = (16, 36, 72)
_SHADOW_ALPHA = 150          # 「跟白色背景融為一體」: 95 vanished on white
_SHADOW_DROP = 4
EDGE_RGBA = (196, 203, 212, 255)   # a hairline around the panel, as LINE draws


def _corner_tile(radius: int) -> Image.Image:
    big = radius * _SS
    tile = Image.new("L", (big, big), 0)
    ImageDraw.Draw(tile).pieslice([0, 0, 2 * big - 1, 2 * big - 1], 180, 270, fill=255)
    return tile.resize((radius, radius), Image.LANCZOS)


def body_mask(w: int, h: int, radius: int = BODY_RADIUS) -> Image.Image:
    """Opaque rectangle with four anti-aliased quarter-circle corners."""
    radius = max(1, min(radius, w // 2, h // 2))
    mask = Image.new("L", (w, h), 255)
    tile = _corner_tile(radius)
    mask.paste(tile, (0, 0))
    mask.paste(tile.transpose(Image.FLIP_LEFT_RIGHT), (w - radius, 0))
    mask.paste(tile.transpose(Image.FLIP_TOP_BOTTOM), (0, h - radius))
    mask.paste(tile.transpose(Image.ROTATE_180), (w - radius, h - radius))
    return mask


def render(w: int, h: int, *, fill=(255, 255, 255), margin: int = MARGIN,
           radius: int = BODY_RADIUS) -> Image.Image:
    """RGBA image of size (w + 2*margin, h + 2*margin): shadow, then the body."""
    full_w, full_h = w + 2 * margin, h + 2 * margin
    shade = Image.new("L", (full_w, full_h), 0)
    ImageDraw.Draw(shade).rounded_rectangle(
        [margin, margin + _SHADOW_DROP, margin + w - 1, margin + h - 1 + _SHADOW_DROP],
        radius=radius, fill=_SHADOW_ALPHA)
    shade = shade.filter(ImageFilter.GaussianBlur(margin / 3.0))
    img = Image.new("RGBA", (full_w, full_h), _SHADOW_RGB + (0,))
    img.putalpha(shade)
    # One pixel outside the panel all round: supersampled so the corners stay smooth.
    ss = _SS
    ring = Image.new("L", ((w + 2) * ss, (h + 2) * ss), 0)
    ImageDraw.Draw(ring).rounded_rectangle([0, 0, (w + 2) * ss - 1, (h + 2) * ss - 1],
                                           radius=(radius + 1) * ss, outline=255, width=ss)
    ring = ring.resize((w + 2, h + 2), Image.LANCZOS)
    edge = Image.new("RGBA", (w + 2, h + 2), EDGE_RGBA[:3] + (0,))
    edge.putalpha(ring.point(lambda v: v * EDGE_RGBA[3] // 255))
    img.alpha_composite(edge, (margin - 1, margin - 1))
    face = Image.new("RGBA", (w, h), tuple(fill) + (255,))
    face.putalpha(body_mask(w, h, radius))
    img.alpha_composite(face, (margin, margin))
    return img


def _hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


_SWP_NOSIZE, _SWP_NOMOVE, _SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010


def _place_below(hwnd: int, above_hwnd: int) -> None:
    try:
        ctypes.windll.user32.SetWindowPos(
            ctypes.c_void_p(hwnd), ctypes.c_void_p(above_hwnd), 0, 0, 0, 0,
            _SWP_NOSIZE | _SWP_NOMOVE | _SWP_NOACTIVATE)
    except Exception:  # noqa: BLE001
        pass


class PanelShadow:
    """Keeps one layered shadow window under ``panel``: moves, resizes, shows and
    hides with it (bound to the panel's own Map / Unmap / Configure events)."""

    def __init__(self, panel: tk.Toplevel, owner: tk.Misc, fill: str = "#FFFFFF"):
        self.panel = panel
        self.fill = _hex_rgb(fill)
        self.win: tk.Toplevel | None = None
        self._hwnd = 0
        self._size: tuple[int, int] | None = None
        self._bgra = b""
        self._pending = False
        if not layered.available():
            return
        try:
            win = tk.Toplevel(owner)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            win.withdraw()
            self.win = win
        except tk.TclError:
            self.win = None
            return
        panel.bind("<Map>", self._on_panel_event, add="+")
        panel.bind("<Unmap>", lambda e: self.hide() if e.widget is panel else None, add="+")
        panel.bind("<Configure>", self._on_panel_event, add="+")

    @property
    def enabled(self) -> bool:
        return self.win is not None

    def _on_panel_event(self, event) -> None:
        if event.widget is not self.panel or self._pending or not self.enabled:
            return
        self._pending = True
        try:
            self.panel.after_idle(self.sync)
        except tk.TclError:
            self._pending = False

    def _ensure_hwnd(self) -> int:
        """The shadow's real top-level window, read again every time.

        Read once while the window was still unmapped, GetAncestor handed back
        Tk's inner child; every paint then went to a window that cannot be
        layered and the shadow never showed.
        """
        if self.win is None:
            return 0
        self.win.update_idletasks()
        hwnd = layered.root_hwnd(self.win)
        if hwnd and hwnd != self._hwnd and hwnd != self.win.winfo_id():
            layered.make_layered(hwnd)
            layered.set_clickthrough(hwnd, True)
            self._hwnd = hwnd
            self._size = None              # repaint on the new window
        return self._hwnd if hwnd == self._hwnd else 0

    def sync(self) -> None:
        self._pending = False
        if self.win is None:
            return
        try:
            if self.panel.state() == "withdrawn":
                self.hide()
                return
            w, h = self.panel.winfo_width(), self.panel.winfo_height()
            x, y = self.panel.winfo_rootx(), self.panel.winfo_rooty()
            m = MARGIN
            self.win.geometry(f"{w + 2 * m}x{h + 2 * m}+{x - m}+{y - m}")
            if self.win.state() == "withdrawn":
                self.win.deiconify()
        except tk.TclError:
            return
        if w <= 1 or h <= 1:
            return
        hwnd = self._ensure_hwnd()
        if not hwnd:
            return
        if (w, h) != self._size:
            self._bgra = layered.premultiplied_bgra(render(w, h, fill=self.fill))
            self._size = (w, h)
        layered.paint(hwnd, self._bgra, w + 2 * MARGIN, h + 2 * MARGIN)
        _place_below(hwnd, layered.root_hwnd(self.panel))

    def hide(self) -> None:
        if self.win is None:
            return
        try:
            self.win.withdraw()
        except tk.TclError:
            pass
