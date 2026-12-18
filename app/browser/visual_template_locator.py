"""CPU visual template locator for common human-facing controls.

This is the lowest-cost "eyes" fallback before giving up when DOM/UIA do not expose
the page and no vision model target is available. It uses image shape/color cues, not
site selectors or fixed coordinates. Current template: a social composer trigger,
usually a large light-gray rounded input pill near the top-center of a feed.
"""

from __future__ import annotations

from collections import deque
from typing import Any


def locate(image_path: str, *, goal: str = "") -> dict[str, Any]:
    targets = []
    if _looks_for_social_composer(goal):
        t = _locate_social_composer(image_path)
        if t:
            targets.append(t)
    return {"available": bool(targets), "reason": "ok" if targets else "no_template_target",
            "clickable_targets": targets}


def _looks_for_social_composer(goal: str) -> bool:
    g = (goal or "").lower()
    words = ("authoring_surface", "composer", "create post", "post", "publish", "social",
             "input editor", "textbox", "contenteditable", "compose", "write",
             "發文", "貼文", "發佈", "發布", "在想", "想些什麼", "編輯器")
    return any(w in g for w in words)


def _locate_social_composer(image_path: str) -> dict[str, Any] | None:
    try:
        from PIL import Image
        img = Image.open(image_path).convert("RGB")
    except Exception:  # noqa: BLE001
        return None
    w, h = img.size
    if w < 400 or h < 300:
        return None
    pix = img.load()
    # Restrict to the top half and center-ish content area. This avoids the browser
    # address bar/search box and most feed-card close/menu controls.
    x0, x1 = int(w * 0.22), int(w * 0.78)
    y0, y1 = int(h * 0.08), int(h * 0.40)
    step = 2
    seen: set[tuple[int, int]] = set()
    best = None

    def is_pill_pixel(x: int, y: int) -> bool:
        r, g, b = pix[x, y]
        # Facebook/modern social composer pills are very light, low-saturation gray.
        return 218 <= r <= 248 and 218 <= g <= 248 and 218 <= b <= 250 and max(r, g, b) - min(r, g, b) <= 18

    for sy in range(y0, y1, step):
        for sx in range(x0, x1, step):
            key = (sx, sy)
            if key in seen or not is_pill_pixel(sx, sy):
                continue
            q = deque([key]); seen.add(key)
            minx = maxx = sx; miny = maxy = sy; count = 0
            while q:
                x, y = q.popleft(); count += 1
                minx = min(minx, x); maxx = max(maxx, x)
                miny = min(miny, y); maxy = max(maxy, y)
                for nx, ny in ((x + step, y), (x - step, y), (x, y + step), (x, y - step)):
                    nk = (nx, ny)
                    if nx < x0 or nx >= x1 or ny < y0 or ny >= y1 or nk in seen:
                        continue
                    if is_pill_pixel(nx, ny):
                        seen.add(nk); q.append(nk)
            bw, bh = maxx - minx + step, maxy - miny + step
            if bw < 220 or bh < 24 or bh > 90 or bw / max(1, bh) < 4.0:
                continue
            # The target should be near the feed's top-center, not the left sidebar.
            cx, cy = minx + bw / 2, miny + bh / 2
            if not (w * 0.30 <= cx <= w * 0.70):
                continue
            area = bw * bh
            fill = (count * step * step) / max(1, area)
            if fill < 0.35:
                continue
            score = bw * 2 - abs(cy - h * 0.16)
            cand = {"id": "template:social_composer", "label": "social composer input",
                    "role": "button", "bounds": [minx, miny, maxx + step, maxy + step],
                    "confidence": min(0.95, 0.55 + fill / 2), "is_ad": False,
                    "visible": True, "_score": score}
            if best is None or cand["_score"] > best["_score"]:
                best = cand
    if not best:
        return None
    best.pop("_score", None)
    return best
