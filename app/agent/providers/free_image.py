"""A picture without a paid image model: Pollinations' free text-to-image service.

A free Gemini key cannot call the image model, so every picture 小言 drew on one - a
poster, a scene of a film made from one sentence - fell back to a gradient text card,
and 「免費金鑰生成 AI 影片」 was a slideshow of cards. Pollinations (pollinations.ai)
draws from a prompt with no key and no sign-up. It is used only when Gemini cannot
draw, never for an edit of the owner's own photo (that stays with Gemini), and the
prompt is all that leaves the machine.
"""

from __future__ import annotations

import io
import random
import threading
import time
from typing import Optional
from urllib.parse import quote

_SIZES = {"1:1": (1024, 1024), "3:4": (896, 1184), "4:3": (1184, 896), "9:16": (768, 1344),
          "16:9": (1344, 768), "2:3": (832, 1248), "3:2": (1248, 832), "4:5": (896, 1120),
          "5:4": (1120, 896)}


# Without a key the service draws one picture at a time per address: four at once
# (a film draws its scenes in parallel) came back 402 three times (2026-10-19). So
# one request at a time, and a refused one waits and tries again.
# The service says how long: 「Free limit reached: 1 image every 45 seconds per IP.
# Retry after 28s」. The gap is kept before asking, and a refusal waits what it says.
_ONE_AT_A_TIME = threading.Lock()
_GAP_S = 46.0
_LAST = {"ok_at": 0.0}


def generate(prompt: str, *, aspect: str = "1:1", timeout: float = 90.0, get=None,
             sleep=time.sleep, clock=time.monotonic) -> dict:
    """{"ok": True, "png": bytes, "source": "pollinations"} or {"ok": False, "error"}."""
    with _ONE_AT_A_TIME:
        since = clock() - _LAST["ok_at"]
        if _LAST["ok_at"] and since < _GAP_S:
            sleep(_GAP_S - since)
        got = _once(prompt, aspect=aspect, timeout=timeout, get=get)
        for _ in range(3):
            if got.get("ok") or not got.get("retry_after"):
                break
            sleep(min(60.0, float(got["retry_after"]) + 1.0))
            got = _once(prompt, aspect=aspect, timeout=timeout, get=get)
        if got.get("ok"):
            _LAST["ok_at"] = clock()
        return got


def _once(prompt: str, *, aspect: str, timeout: float, get) -> dict:
    text = (prompt or "").strip()
    if not text:
        return {"ok": False, "error": "empty_prompt"}
    width, height = _SIZES.get(aspect, _SIZES["1:1"])
    url = (f"https://image.pollinations.ai/prompt/{quote(text[:1500], safe='')}"
           f"?width={width}&height={height}&nologo=true&seed={random.randint(1, 10 ** 9)}")
    try:
        if get is None:
            import httpx

            resp = httpx.get(url, timeout=timeout, follow_redirects=True)
            status, body, ctype = resp.status_code, resp.content, resp.headers.get("content-type", "")
        else:
            status, body, ctype = get(url)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"free_image_unreachable:{type(e).__name__}"}
    if status != 200 or not str(ctype).startswith("image/") or len(body) < 2000:
        import re

        wait = re.search(r"[Rr]etry after (\d+)\s*s", body.decode("utf-8", "ignore") if body else "")
        out = {"ok": False, "error": f"free_image_http_{status}"}
        if status in (402, 429):
            out["retry_after"] = int(wait.group(1)) if wait else 45
        return out
    png = _to_png(body)
    if png is None:
        return {"ok": False, "error": "free_image_unreadable"}
    return {"ok": True, "png": png, "source": "pollinations", "aspect_honoured": True}


def _to_png(data: bytes) -> Optional[bytes]:
    try:
        from PIL import Image

        out = io.BytesIO()
        Image.open(io.BytesIO(data)).convert("RGB").save(out, "PNG")
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return None
