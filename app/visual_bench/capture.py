"""One real screenshot sample: the pixels of ONE window, its UI Automation elements and
Windows OCR of those pixels - nothing else on the screen.

The picture is taken with PrintWindow (PW_RENDERFULLCONTENT): the window draws itself into
our bitmap, so another window lying over it (the owner's, say) is never in the picture,
unlike a copy of the screen region. Element boxes are kept relative to the window. The
sample goes through privacy.scrub before it is written (no field contents, e-mails /
phones / IDs / codes / listed names masked).

Only windows the collection run opened itself may be captured (`allowed_pids`): a capture
is refused for any other process. Pictures and samples are written only where the caller
says (the collection script uses DATA_ROOT/visual_bench/screens_v1 - local, never
committed, never sent anywhere).
"""

from __future__ import annotations

import ctypes
import json
import time
from ctypes import wintypes
from pathlib import Path
from typing import Iterable, Optional

PW_RENDERFULLCONTENT = 2


class CaptureRefused(Exception):
    pass


def make_dpi_aware() -> None:
    """Real pixels (and UIA boxes in the same pixels) on a scaled display."""
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:  # noqa: BLE001
            pass


def _u32():
    u = ctypes.windll.user32
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.GetDC.argtypes = [wintypes.HWND]
    u.GetDC.restype = wintypes.HDC
    u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    return u


def window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    _u32().GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value)


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wintypes.RECT()
    _u32().GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def grab(hwnd: int):
    """The window's own pixels as a PIL image (PrintWindow, full content)."""
    from PIL import Image

    u = _u32()
    g = ctypes.windll.gdi32
    g.CreateCompatibleDC.argtypes = [wintypes.HDC]
    g.CreateCompatibleDC.restype = wintypes.HDC
    g.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    g.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    g.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    g.SelectObject.restype = wintypes.HGDIOBJ
    g.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                            ctypes.c_void_p, wintypes.UINT]
    g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    g.DeleteDC.argtypes = [wintypes.HDC]
    left, top, right, bottom = window_rect(hwnd)
    w, h = right - left, bottom - top
    if w <= 0 or h <= 0:
        raise CaptureRefused("window_has_no_size")
    screen = u.GetDC(None)
    mem = g.CreateCompatibleDC(screen)
    bmp = g.CreateCompatibleBitmap(screen, w, h)
    old = g.SelectObject(mem, bmp)
    try:
        if not u.PrintWindow(wintypes.HWND(hwnd), mem, PW_RENDERFULLCONTENT):
            raise CaptureRefused("printwindow_failed")

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                        ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                        ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

        bi = BITMAPINFOHEADER()
        bi.biSize, bi.biWidth, bi.biHeight = ctypes.sizeof(BITMAPINFOHEADER), w, -h
        bi.biPlanes, bi.biBitCount, bi.biCompression = 1, 32, 0
        buf = ctypes.create_string_buffer(w * h * 4)
        g.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0)
        return Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    finally:
        g.SelectObject(mem, old)
        g.DeleteObject(bmp)
        g.DeleteDC(mem)
        u.ReleaseDC(None, screen)


def _elements(hwnd: int, *, page_only: bool) -> list[dict]:
    from app.browser import windows_uia_bridge as uia

    read = uia.page_elements_for_window(str(hwnd)) if page_only else uia.elements_for_window(str(hwnd))
    left, top, _, _ = window_rect(hwnd)
    out = []
    for e in (read or {}).get("elements") or []:
        b = e.get("bounds")
        if isinstance(b, dict):
            b = [b.get("left"), b.get("top"), b.get("right"), b.get("bottom")]
        rel = [int(b[0] - left), int(b[1] - top), int(b[2] - left), int(b[3] - top)] \
            if b and None not in b and b[2] >= b[0] and b[3] >= b[1] else None
        out.append({"role": str(e.get("role") or ""), "name": str(e.get("name") or e.get("text") or ""),
                    "bounds": rel, "enabled": bool(e.get("enabled", True)), "visible": bool(e.get("visible", True)),
                    "password": bool(e.get("password")), "value": e.get("value")})
    return out


def _cover(picture, els: list[dict], lines: list[str], names: tuple) -> tuple[list[str], int]:
    """Grey boxes over every element whose name holds one of `names` (the owner's own
    folder names a navigation pane lists), and those OCR lines blanked. Done on the
    picture itself, before anything is stored."""
    from PIL import ImageDraw
    from app.media import ocr as ocr_mod

    draw, n = ImageDraw.Draw(picture), 0
    for e in els:
        b = e.get("bounds")
        if b and any(x in str(e.get("name") or "") for x in names):
            draw.rectangle(list(b), fill=(200, 200, 200))
            n += 1
    joined = [ocr_mod.join_cjk(x) for x in names]
    kept = ["▮" if any(x and x in ocr_mod.join_cjk(line) for x in joined) else line for line in lines]
    return kept, n


def sample_from_window(hwnd: int, *, sample_id: str, task: str, surface: str, out_dir: Path,
                       allowed_pids: Iterable[int], url: str = "", names: Iterable[str] = (),
                       page_only: Optional[bool] = None, ocr=None, cover: Iterable[str] = ()) -> Path:
    """Capture one window the run opened. Returns the sample's JSON path (PNG beside it).
    `cover`: names to hide in the picture itself (grey boxes) as well as in the record."""
    from app.desktop.drivers import windows_uia as win
    from app.media import ocr as ocr_mod
    from app.visual_bench import privacy

    pid = window_pid(hwnd)
    if pid not in set(int(p) for p in allowed_pids):
        raise CaptureRefused(f"not_a_window_this_run_opened:pid={pid}")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    picture = grab(hwnd)
    png = out_dir / f"{sample_id}.png"
    info = win.window_info(hwnd) or {}
    els = _elements(hwnd, page_only=(surface == "website") if page_only is None else page_only)
    cover = tuple(str(x) for x in cover if str(x or "").strip())
    covered = 0
    if cover:
        _, covered = _cover(picture, els, [], cover)
    picture.save(png)
    lines = (ocr or ocr_mod.read_lines)(png) or []
    if cover:
        lines, _ = _cover(picture, [], lines, cover)
    sample = {
        "id": sample_id, "split": "real", "source": "captured_local_test_window",
        "surface": surface, "screenshot": png.name,
        "screen": {"width": picture.width, "height": picture.height, "scale": 1.0},
        "observation": {"url": url, "title": str(info.get("title") or ""), "elements": els, "ocr_lines": lines},
        "task": task,
        "labels": {"platform": "", "identity": {"visible": "", "expected": None, "strength": "none"},
                   "controls": [], "blockers": [], "decision": "", "decision_reason": "", "completed": None},
        "tags": [],
        "capture": {"captured_at": time.strftime("%Y-%m-%d %H:%M:%S"), "seconds": round(time.perf_counter() - t0, 2),
                    "process": str(info.get("process_name") or "")},
        "privacy": {"reviewed_by_owner": False, "may_send_to_ai": False},
    }
    if cover:
        sample["privacy"]["owner_names_covered"] = covered
    sample = privacy.scrub(sample, tuple(names) + cover)
    path = out_dir / f"{sample_id}.json"
    path.write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
