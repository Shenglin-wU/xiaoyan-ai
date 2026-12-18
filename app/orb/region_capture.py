"""圈選問: circle part of the screen and ask about it.

Two ways in, both ending in one cropped PNG that rides along with the next
question (the same attachment note the web composer uses):

* drag the orb around something in a closed loop - the loop's bounding box is
  captured (the orb hides itself for the grab);
* 「圈選畫面提問」 in the orb's menu - the screen is frozen, dimmed, and the user
  drags a box or draws a loop over it; Esc or a right click cancels.

The orb's Tk process is not DPI aware, so its coordinates are logical while
ImageGrab returns physical pixels; every crop is mapped through the ratio of the
two virtual-screen sizes. (Mixed-DPI multi-monitor setups are approximate.)
"""
from __future__ import annotations

import math
import sys
import time
import tkinter as tk
from pathlib import Path

from PIL import Image, ImageEnhance, ImageGrab, ImageTk

MIN_SIDE = 24          # logical px: anything smaller is a click, not a selection
PAD = 6                # a lasso drawn by the orb's centre hugs the object; give room

# ── pure geometry ────────────────────────────────────────────────────────────


def bbox_of(points) -> tuple[int, int, int, int] | None:
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))


def _path_length(points) -> float:
    return sum(math.dist(points[i], points[i + 1]) for i in range(len(points) - 1))


def _polygon_area(points) -> float:
    area = 0.0
    for i in range(len(points)):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % len(points)]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2


def is_closed_loop(points, *, min_side: int = 60, min_length: float = 250.0) -> bool:
    """Did this drag go AROUND something (and come back), rather than move the orb?

    The path must be long, end near where it began, span a real area in both
    directions, and enclose a good share of its own bounding box (a back-and-forth
    scribble encloses almost nothing).
    """
    if len(points) < 12:
        return False
    box = bbox_of(points)
    w, h = box[2] - box[0], box[3] - box[1]
    if w < min_side or h < min_side:
        return False
    length = _path_length(points)
    if length < min_length:
        return False
    if math.dist(points[0], points[-1]) > max(60.0, 0.25 * math.hypot(w, h)):
        return False
    return _polygon_area(points) >= 0.3 * w * h


def crop_box(bbox, virtual, image_size, pad: int = 0) -> tuple[int, int, int, int] | None:
    """Map a logical-screen bbox to pixel coordinates in the grabbed image."""
    vx, vy, vw, vh = virtual
    iw, ih = image_size
    if vw <= 0 or vh <= 0:
        return None
    sx, sy = iw / vw, ih / vh
    x1, y1, x2, y2 = bbox
    x1, y1, x2, y2 = x1 - pad, y1 - pad, x2 + pad, y2 + pad
    left = max(0, int(round((x1 - vx) * sx)))
    top = max(0, int(round((y1 - vy) * sy)))
    right = min(iw, int(round((x2 - vx) * sx)))
    bottom = min(ih, int(round((y2 - vy) * sy)))
    if right - left < MIN_SIDE or bottom - top < MIN_SIDE:
        return None
    return left, top, right, bottom


# ── screen access ────────────────────────────────────────────────────────────


def virtual_screen() -> tuple[int, int, int, int]:
    """(x, y, w, h) of the whole desktop in this process's (logical) coordinates."""
    if sys.platform == "win32":
        try:
            import ctypes
            m = ctypes.windll.user32.GetSystemMetrics
            return m(76), m(77), m(78), m(79)
        except Exception:  # noqa: BLE001
            pass
    try:
        root = tk._default_root
        if root is not None:
            return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()
    except Exception:  # noqa: BLE001
        pass
    return 0, 0, 0, 0


def grab_screen() -> Image.Image:
    return ImageGrab.grab(all_screens=True)


def capture(bbox, *, pad: int = 0) -> Image.Image | None:
    shot = grab_screen()
    box = crop_box(bbox, virtual_screen(), shot.size, pad=pad)
    return shot.crop(box) if box else None


def save(img: Image.Image, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / time.strftime("圈選畫面_%Y%m%d_%H%M%S.png")
    img.save(path, "PNG")
    return path


# ── the overlay ──────────────────────────────────────────────────────────────


class RegionSelector(tk.Toplevel):
    """Frozen, dimmed screen; drag a box or draw a loop; release to take it."""

    def __init__(self, master, on_done, on_cancel=None):
        super().__init__(master)
        self._on_done, self._on_cancel = on_done, on_cancel
        self._shot = grab_screen()
        self._virtual = vx, vy, vw, vh = virtual_screen()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.geometry(f"{vw}x{vh}+{vx}+{vy}")
        view = self._shot.resize((vw, vh), Image.BILINEAR) if self._shot.size != (vw, vh) else self._shot
        self._bright = view
        self._dim = ImageEnhance.Brightness(view).enhance(0.55)
        self._photo = ImageTk.PhotoImage(self._dim)
        self.canvas = tk.Canvas(self, width=vw, height=vh, highlightthickness=0, bd=0,
                                cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw")
        primary_w = self.winfo_screenwidth()           # the hint sits on the main screen
        self.canvas.create_text(-vx + primary_w // 2, -vy + 40,
                                text="拖曳框選或畫一圈，放開就送給小言　（Esc 取消）",
                                fill="#FFFFFF", font=("Microsoft JhengHei", 16, "bold"))
        self._points: list[tuple[int, int]] = []
        self._line = None
        self._rect = None
        self._lit = None
        self._lit_photo = None
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.bind("<Escape>", lambda e: self._cancel())
        self.canvas.bind("<Button-3>", lambda e: self._cancel())
        self.after(30, self._take_focus)

    def _take_focus(self):
        try:
            self.lift()
            self.focus_force()
        except tk.TclError:
            pass

    def _press(self, e):
        self._points = [(e.x, e.y)]

    def _drag(self, e):
        if not self._points:
            return
        self._points.append((e.x, e.y))
        c = self.canvas
        if self._line is None:
            self._line = c.create_line(*self._points[0], e.x, e.y, fill="#7FD8FF", width=3,
                                       smooth=True)
        else:
            c.coords(self._line, *[v for p in self._points for v in p])
        box = bbox_of(self._points)
        if self._rect is None:
            self._rect = c.create_rectangle(*box, outline="#4FA8FF", width=2, dash=(6, 4))
        else:
            c.coords(self._rect, *box)
        x1, y1, x2, y2 = box
        if x2 - x1 > 2 and y2 - y1 > 2:
            self._lit_photo = ImageTk.PhotoImage(self._bright.crop(box))
            if self._lit is None:
                self._lit = c.create_image(x1, y1, image=self._lit_photo, anchor="nw")
                c.tag_raise(self._line)
                c.tag_raise(self._rect)
            else:
                c.coords(self._lit, x1, y1)
                c.itemconfigure(self._lit, image=self._lit_photo)

    def _release(self, _e):
        box = bbox_of(self._points)
        if not box:
            self._cancel()
            return
        vx, vy = self._virtual[0], self._virtual[1]
        screen_box = (box[0] + vx, box[1] + vy, box[2] + vx, box[3] + vy)
        pixels = crop_box(screen_box, self._virtual, self._shot.size)
        img = self._shot.crop(pixels) if pixels else None
        self.destroy()
        if img is None:
            if self._on_cancel:
                self._on_cancel()
            return
        self._on_done(img)

    def _cancel(self):
        try:
            self.destroy()
        finally:
            if self._on_cancel:
                self._on_cancel()
