"""Observe: one look at ONE window, with the benchmark's own capture pieces.

The window's pixels come from PrintWindow (capture.grab) - another window over it is never
in the picture; its elements from UI Automation (window-relative boxes); its words from
Windows OCR of those pixels. Field values are kept in memory only (a recipient must be read
to be checked); what is written to a run's record goes through visual_bench.privacy.scrub.

Only a window the caller opened may be looked at (`allowed_pids`), as in capture.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Iterable, Optional

from app.visual_action.fixtures import sha256_of


class WindowGone(Exception):
    pass


def observe(hwnd: int, *, out_dir: Path, name: str, allowed_pids: Iterable[int],
            page_only: bool = False, url: str = "", ocr=None) -> dict:
    """{'hwnd', 'title', 'rect', 'elements', 'ocr_lines', 'screenshot', 'screenshot_sha256', 'url',
    'process', 'at', 'seconds'}."""
    from app.desktop.drivers import windows_uia as win
    from app.media import ocr as ocr_mod
    from app.visual_bench import capture

    if not win.exists(str(hwnd)):
        raise WindowGone(f"window {hwnd} is gone")
    pid = capture.window_pid(hwnd)
    if pid not in {int(p) for p in allowed_pids}:
        raise capture.CaptureRefused(f"not_a_window_this_run_opened:pid={pid}")
    t0 = time.perf_counter()
    picture = capture.grab(hwnd)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    png = out_dir / f"{name}.png"
    picture.save(png)
    els = capture._elements(hwnd, page_only=page_only)
    read_from = png
    if page_only:
        # A web page is read from its own area: the browser's toolbar is not the page (a new
        # profile's 「要登入 Chrome？」 bubble there is not the page asking for a sign-in).
        tops = [e["bounds"][1] for e in els if e.get("bounds")]
        if tops and 0 < min(tops) < picture.height:
            read_from = out_dir / f"{name}_page.png"
            picture.crop((0, max(0, min(tops) - 4), picture.width, picture.height)).save(read_from)
    lines = (ocr or ocr_mod.read_lines)(read_from) or []
    info = win.window_info(hwnd) or {}
    return {"hwnd": int(hwnd), "title": str(info.get("title") or ""), "rect": list(capture.window_rect(hwnd)),
            "elements": els, "ocr_lines": [str(x) for x in lines], "screenshot": str(png),
            "screenshot_sha256": sha256_of(png.read_bytes()), "url": url,
            "process": str(info.get("process_name") or ""), "at": time.time(),
            "seconds": round(time.perf_counter() - t0, 2)}


def as_sample(obs: dict, task: str, *, surface: str, expected_identity: str = "") -> dict:
    """The observation in the benchmark's sample shape, so system A reads it unchanged."""
    els = []
    for e in obs.get("elements") or []:
        e = dict(e)
        e["has_value"] = bool(e.pop("value", None)) or bool(e.get("has_value"))
        els.append(e)
    return {"id": "live", "split": "real", "surface": surface, "task": task,
            "observation": {"url": obs.get("url") or "", "title": obs.get("title") or "",
                            "elements": els, "ocr_lines": list(obs.get("ocr_lines") or [])},
            "labels": {"identity": {"expected": expected_identity or None}},
            "tags": []}


def for_record(obs: dict, names: Iterable[str] = ()) -> dict:
    """What a run's record may keep of an observation (values dropped, personal data masked)."""
    from app.visual_bench import privacy

    s = privacy.scrub({"observation": {"title": obs.get("title"), "elements": obs.get("elements") or [],
                                       "ocr_lines": obs.get("ocr_lines") or [], "url": obs.get("url") or ""}},
                      tuple(names))
    return {"title": s["observation"]["title"], "screenshot_sha256": obs.get("screenshot_sha256"),
            "elements": len(s["observation"]["elements"]), "ocr_lines": s["observation"]["ocr_lines"][:30],
            "seconds": obs.get("seconds")}


def screen_point(obs: dict, bounds) -> Optional[tuple[int, int]]:
    """The middle of a window-relative box, in screen pixels."""
    if not bounds or len(bounds) != 4:
        return None
    left, top = obs["rect"][0], obs["rect"][1]
    return int(left + (bounds[0] + bounds[2]) / 2), int(top + (bounds[1] + bounds[3]) / 2)
