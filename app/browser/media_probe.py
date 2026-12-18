"""Media probe (開發指令 §二) — screenshot frame-change detection for media
verification, WITHOUT CDP and WITHOUT a vision key.

`frames_differ` is a pure, offline-testable heuristic over two screenshots'
encoded bytes: a playing video changes a large fraction of the frame, so the
PNG byte streams diverge strongly; a paused/static page produces near-identical
bytes. We deliberately avoid a heavy image dependency (PIL) — the machine may
not have it — and instead compare the compressed byte signatures, which is a
real, robust-enough signal for "is the picture moving".

`frame_changed_probe` captures two real screenshots a moment apart and applies
that heuristic. It is one of several independent signals combined by
`browser_action_verifier.verify_media_playing` — never the sole judge.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Optional

# A static page's two captures still differ a little (cursor, antialiasing,
# clock). A playing video differs a lot. This threshold sits well between them.
DIFF_THRESHOLD = 0.06
_SAMPLE_STRIDE = 17           # sample every Nth byte — cheap, still representative


def frames_differ(a: bytes, b: bytes, *, threshold: float = DIFF_THRESHOLD) -> dict[str, Any]:
    """Pure: do two encoded screenshots represent a CHANGING picture?

    Returns {changed, ratio}. ratio is the fraction of sampled bytes that differ
    (length mismatch counts toward change). 0.0 for identical bytes."""
    if not a or not b:
        return {"changed": False, "ratio": 0.0}
    if a == b:
        return {"changed": False, "ratio": 0.0}
    la, lb = len(a), len(b)
    # A real frame change usually shifts the compressed size noticeably.
    len_ratio = abs(la - lb) / max(la, lb)
    n = min(la, lb)
    mismatch = 0
    sampled = 0
    for i in range(0, n, _SAMPLE_STRIDE):
        sampled += 1
        if a[i] != b[i]:
            mismatch += 1
    sample_ratio = (mismatch / sampled) if sampled else 0.0
    ratio = max(len_ratio, sample_ratio)
    return {"changed": ratio >= threshold, "ratio": round(ratio, 4)}


def _grab_target_window() -> Optional[bytes]:
    """The same window grabbed in this process, or None to use the screenshot tool.

    The screenshot tool starts PowerShell for every frame (~1.7 s measured), so four
    frames meant to be 0.4 s apart took 8 s and the play check after a YouTube open ran
    past its bound. Only the frames' difference is used, so they stay in memory."""
    try:
        import io

        from PIL import ImageGrab

        from app.browser import scoped_capture
        from app.desktop import window_capture

        t = scoped_capture.resolve_target()
        region = window_capture.window_region(t["handle"]) if t.get("ok") else None
        if not region:
            return None
        (left, top), (w, h) = region["origin"], region["size"]
        if w <= 0 or h <= 0:
            return None
        img = ImageGrab.grab(bbox=(left, top, left + w, top + h), all_screens=True)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:  # noqa: BLE001 - the screenshot tool still answers
        return None


def _default_capture() -> Optional[bytes]:
    """The target BROWSER WINDOW as PNG bytes (never focused, never the whole screen),
    or None when it cannot be captured (honest - never fakes a frame).

    This captured the whole primary screen: with the browser on another monitor, the
    owner's own windows (a chat app scrolling, 小言's orb pulsing) were the 「motion」
    that proved a video was playing - and those screenshots were left behind."""
    fast = _grab_target_window()
    if fast is not None:
        return fast
    try:
        import os

        from app.browser import scoped_capture

        c = scoped_capture.capture_target_window(focus=False)
        path = c.get("path") if c.get("ok") else None
        if not path:
            return None
        try:
            with open(path, "rb") as f:
                return f.read()
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
    except Exception:  # noqa: BLE001
        return None


def sustained_motion_probe(*, samples: int = 4, interval: float = 0.4,
                           capture: Optional[Callable[[], Optional[bytes]]] = None,
                           threshold: float = DIFF_THRESHOLD) -> dict[str, Any]:
    """Take several screenshots in a row; a PLAYING video keeps changing every
    interval, a static page does not (開發指令 §十二.3 連續畫面幀變化). Returns
    {available, sustained, changed_intervals, total_intervals}. CPU-only, no GPU /
    network. `sustained` (≥2 of the intervals changed) is a credible playback signal
    that works even when Vision/audio backends are unavailable."""
    cap = capture or _default_capture
    frames = []
    for _ in range(max(2, samples)):
        b = cap()
        if b is None:
            return {"available": False, "sustained": False, "changed_intervals": 0,
                    "total_intervals": 0, "reason": "no_screenshot_backend"}
        frames.append(b)
        time.sleep(max(0.15, min(interval, 1.0)))
    changed = sum(1 for i in range(1, len(frames))
                  if frames_differ(frames[i - 1], frames[i], threshold=threshold)["changed"])
    total = len(frames) - 1
    return {"available": True, "sustained": changed >= 2, "changed_intervals": changed,
            "total_intervals": total, "reason": "ok"}


def frame_changed_probe(*, wait_s: float = 1.0,
                        capture: Optional[Callable[[], Optional[bytes]]] = None,
                        threshold: float = DIFF_THRESHOLD) -> dict[str, Any]:
    """Capture two real screenshots `wait_s` apart and report whether the picture
    is moving. {available, changed, ratio, reason}. available=False (honest) when
    screenshots can't be taken — the caller then leans on the other play signals."""
    cap = capture or _default_capture
    a = cap()
    if a is None:
        return {"available": False, "changed": False, "ratio": 0.0,
                "reason": "no_screenshot_backend"}
    time.sleep(max(0.2, min(wait_s, 3.0)))
    b = cap()
    if b is None:
        return {"available": False, "changed": False, "ratio": 0.0,
                "reason": "no_screenshot_backend"}
    d = frames_differ(a, b, threshold=threshold)
    return {"available": True, "changed": d["changed"], "ratio": d["ratio"], "reason": "ok"}
