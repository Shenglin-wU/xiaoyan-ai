"""Vision text reader (C2 path 3) — read the user's own post TEXT from a screenshot.

The bug this fixes: screenshots were captured but NEVER sent to the LLM, so when a
DOM/UIA read of a hostile page (e.g. Facebook) failed, 小言 was blind and stuck.
This sends the just-captured screenshot to a vision-capable model and reads the
visible post text, so style learning can proceed from the picture.

Scope + privacy: this is for reading the USER'S OWN, locally-logged-in page (their
own data, normal authorization). Only the extracted TEXT is returned to the loop —
the raw image bytes go to the vision MODEL only (same as vision_observer), never
into the tool-result/conversation, so the "no image bytes to the loop" design
holds. Honest: available()=False / posts=[] when no vision provider — never a
fabricated post.

Reuses vision_observer's provider availability + one-shot vision call. The JSON
parsing is pure + unit-tested; the vision_call is injectable for tests.
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any, Callable, Optional

from app.browser import vision_observer
from app.browser.vision.prompts import POST_PROMPT as _POST_PROMPT  # noqa: F401 re-export
from app.logging_setup import get_logger

logger = get_logger("app.browser.vision_text_reader")

# S2 pure move: _POST_PROMPT lives in vision.prompts; re-imported above unchanged.

# Generic UI-affordance words (cross-site interface text, NOT post content). Used to
# DROP interface-only items so button/menu text never enters the post corpus or the
# frequent-word stats. This is noise filtering — truncation is detected from the
# model's truncated flag / typography, not from this list.
_UI_NOISE = (
    "查看更多", "看更多", "顯示更多", "展開全文", "展開", "更多", "see more", "read more",
    "讚", "like", "留言", "comment", "分享", "share", "追蹤", "follow", "more",
    "回覆", "reply", "贊助", "sponsored", "···", "...", "…",
)


def available() -> dict[str, Any]:
    """Honest vision readiness (delegates to vision_observer)."""
    return vision_observer.available()


def _strip_trailing_affordance(text: str) -> str:
    """Remove a trailing UI affordance the model may have appended to the body
    (e.g. a 'See more' that leaked onto the end). Generic; case-insensitive."""
    t = (text or "").strip()
    low = t.lower()
    for w in _UI_NOISE:
        if low.endswith(w.lower()) and len(t) > len(w):
            t = t[: len(t) - len(w)].rstrip(" 　.,，、…·")
            low = t.lower()
    return t.strip()


def _is_ui_noise(text: str) -> bool:
    """True for interface-only text (a button/menu word, or near-empty)."""
    t = " ".join((text or "").split())
    if len(t) <= 1:
        return True
    low = t.lower()
    return any(low == w.lower() or (len(t) <= 6 and w.lower() in low) for w in _UI_NOISE)


def parse_posts_response(text: str) -> list[dict[str, Any]]:
    """Extract structured posts from the model's JSON. Pure.

    Each item -> {text, truncated, expand}. Back-compatible: a plain-string item is
    treated as a non-truncated post. UI-only items are dropped and a trailing
    affordance is stripped from the body so interface text never enters the corpus."""
    raw = text or ""
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return []
    posts = data.get("posts")
    if not isinstance(posts, list):
        return []
    out: list[dict[str, Any]] = []
    for p in posts:
        if isinstance(p, str):
            body, truncated, expand, authored = p, False, None, True
        elif isinstance(p, dict):
            body = str(p.get("text", "")).strip()
            truncated = bool(p.get("truncated", False))
            expand = p.get("expand") if isinstance(p.get("expand"), (list, tuple)) else None
            authored = bool(p.get("authored_by_user", True))  # default: treat as own
        else:
            continue
        body = _strip_trailing_affordance(body)
        if not body or _is_ui_noise(body):
            continue
        out.append({"text": body, "truncated": truncated,
                    "expand": list(expand) if expand else None,
                    "authored_by_user": authored})
    return out


def _prompt_with_guidance(guidance: Optional[str]) -> str:
    """Base post-reading prompt plus the user's OWN judging rules (if any) as guidance.
    The rules only ADD guidance for the model; absent/blank -> the base prompt unchanged."""
    if guidance is None:
        from app.agent import user_rules
        guidance = user_rules.get_style_rules()
    guidance = (guidance or "").strip()
    if not guidance:
        return _POST_PROMPT
    return (_POST_PROMPT + "\n\n【使用者自訂判斷規則】請『優先』依照下面這位使用者自己寫的規則，"
            "判斷哪些貼文是『使用者本人原創』(authored_by_user=true)、以及何時該點『查看更多』"
            "展開全文：\n" + guidance)


_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_MAX_IMAGE_BYTES = 20 * 1024 * 1024


def _image_refused(path: str) -> str:
    """Why this path must not be read and sent to the vision model, or "".

    learn_style_from_screen takes an image_path from the model, and this opened any
    file at all. The same boundary as read_image: never a system / sensitive location
    (the read blacklist), and only an image type."""
    from pathlib import Path

    from app.agent import safety

    if Path(str(path)).suffix.lower() not in _IMAGE_SUFFIXES:
        return "not_an_image"
    # 小言's own screenshots live under the data root, which a packaged install keeps
    # in AppData - a folder the read blacklist blocks as a whole.
    if not safety.is_own_output(str(path)) and safety.is_read_blocked(str(path)):
        return "image_path_blocked"
    return ""


def _looks_like_image(data: bytes) -> bool:
    head = data[:16]
    return (head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff")
            or head[:6] in (b"GIF87a", b"GIF89a") or head.startswith(b"BM")
            or (head.startswith(b"RIFF") and data[8:12] == b"WEBP"))


def read_posts(screenshot_path: str, *, max_posts: int = 10,
               vision_call: Optional[Callable[[str, str, str], Optional[str]]] = None,
               guidance: Optional[str] = None) -> dict[str, Any]:
    """Read the user's own post text from a screenshot via vision.

    `guidance` is the user's natural-language judging rules injected into the prompt;
    None -> load from user_rules (per-machine), "" -> none. Returns {available, posts,
    reason}. Honest available=False when no vision provider (unless a vision_call is
    injected for tests)."""
    from app.browser import vision_trace

    av = available()
    caller = vision_call or vision_observer._vision_call
    if vision_call is None and not av["available"]:
        vision_trace.record("read_posts", screenshot=screenshot_path,
                            decision="unavailable", result={"reason": av["reason"]})
        return {"available": False, "posts": [], "reason": av["reason"]}
    refused = _image_refused(screenshot_path)
    if refused:
        vision_trace.record("read_posts", screenshot=screenshot_path,
                            decision="refused", result={"reason": refused})
        return {"available": False, "posts": [], "reason": refused}
    try:
        with open(screenshot_path, "rb") as f:
            data = f.read(_MAX_IMAGE_BYTES + 1)
    except Exception as e:  # noqa: BLE001
        return {"available": False, "posts": [], "reason": f"no_screenshot:{type(e).__name__}"}
    if len(data) > _MAX_IMAGE_BYTES:
        return {"available": False, "posts": [], "reason": "image_too_large"}
    if not _looks_like_image(data):
        # The bytes go to an external vision model: a key or a document renamed .png
        # must not be sent just because of its name.
        return {"available": False, "posts": [], "reason": "not_an_image"}
    b64 = base64.b64encode(data).decode("ascii")
    mime = "image/png" if screenshot_path.lower().endswith(".png") else "image/jpeg"
    # Inject the user's own judging rules (local, per-machine) as guidance for vision.
    text = caller(b64, mime, _prompt_with_guidance(guidance))
    if not text:
        # Surface the SPECIFIC reason from the real vision call (insufficient_balance /
        # invalid_key / quota / vision_sdk_or_transport_error), not a generic failure.
        le = vision_observer.last_error() if vision_call is None else {}
        reason = le.get("reason") or "vision_sdk_or_transport_error"
        vision_trace.record("read_posts", screenshot=screenshot_path,
                            decision="vision_call_failed", result={"reason": reason})
        return {"available": False, "posts": [],
                "reason": reason, "detail": le.get("message", "")}
    posts = parse_posts_response(text)[:max_posts]
    size = vision_observer.image_size(data)
    for p in posts:                         # the prompt asks for 0-1000; clicks need pixels
        if size and p.get("expand") and len(p["expand"]) == 2:
            p["expand"] = vision_observer.to_pixels(p["expand"], size)
    # Observability: record exactly what vision read + judged per post (text /
    # authored_by_user / truncated / expand point), so a human can see if it misread.
    vision_trace.record(
        "read_posts", screenshot=screenshot_path, meta={"max_posts": max_posts},
        result={"reason": "ok" if posts else "no_posts_found",
                "posts": [{"text": (p.get("text") or "")[:200],
                           "authored_by_user": p.get("authored_by_user"),
                           "truncated": p.get("truncated"), "expand": p.get("expand")}
                          for p in posts]})
    return {"available": True, "posts": posts, "reason": "ok" if posts else "no_posts_found"}
