"""What part of a social page a screenshot may show to an AI model (owner, 2026-12-03).

The owner chose option B: on Facebook / Instagram / Threads a picture sent to a model
shows only the page's identity (its name, who will post), the composer and the controls
that belong to it - never the feed, never other people's posts. Everything else in the
picture is painted black before it leaves the computer. Black, not cropped: the picture
keeps its size, so a target the model names is still where it is on the screen.

Where those parts are comes from accessibility (the numbered marks `vision_observer.observe`
already receives, in screenshot pixels). When none of them can be found, nothing is sent:
the look is refused with `picture_scope_unverified`, and widening it is the owner's call,
never automatic.

Applies when the first Page workflow runs (composer_workflow.current()) and, for a real
look, whenever the window 小言 works in shows a social platform.
"""

from __future__ import annotations

import io
import re
from typing import Any, Optional

# The words that name the composer and its parts (recognize.PLATFORMS is the data).
_ENTRY_RE = re.compile(r"在想些什麼|撰寫貼文|寫點什麼|建立貼文|建立公開貼文|建立新貼文|新貼文|新串文|有什麼新鮮事|"
                       r"what's on your mind|write something|create post|start a thread|new post", re.I)
# Controls of the composer itself: allowed only next to the composer (a feed has a
# 「分享」 and a 「相片」 under every post).
_PART_RE = re.compile(r"^\s*(?:發佈|發布|post|分享|share|下一步|next|相片／影片|相片/影片|相片|照片|photo/video|photo|"
                      r"新增至你的貼文|add to your post|說明文字|caption|附加媒體|attach media)\s*$", re.I)
_IDENTITY_RES = (re.compile(r"^\s*以\s*\S.{0,40}?\s*身[分份]"), re.compile(r"目前身[分份][:：]"),
                 re.compile(r"[Pp]osting as\b"))
_AVATAR_RE = re.compile(r"^(.{1,40}?)(?:的大頭貼照|的個人檔案相片|'s profile picture)$")
PAD = 6
MAX_SHARE = 0.45            # one region larger than this share of the picture is a page, not a composer
REFUSED = "picture_scope_unverified"
REFUSED_MESSAGE = ("社群頁面我只把粉專名稱、發文身分和發文框那一塊給 AI 看，不送動態牆上別人的貼文；"
                   "現在畫面上還找不到那一塊，所以這次沒有截圖。要看整個畫面需要你另外允許。")


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def _box(m: dict) -> Optional[tuple[float, float, float, float]]:
    b = m.get("bounds") if isinstance(m, dict) else None
    try:
        x1, y1, x2, y2 = (float(v) for v in b)
    except (TypeError, ValueError):
        return None
    return (x1, y1, x2, y2) if x2 > x1 and y2 > y1 else None


def _names_identity(name: str, page: str) -> bool:
    if not name:
        return False
    if page and _norm(name) == _norm(page):
        return True
    av = _AVATAR_RE.match(name.strip())
    if page and av and _norm(av.group(1)) == _norm(page):
        return True
    return any(r.search(name) for r in _IDENTITY_RES)


def _near(anchor, box) -> bool:
    """A composer part lies in the composer: under or beside its box, not far down the feed."""
    ax1, ay1, ax2, ay2 = anchor
    w = ax2 - ax1
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return (ax1 - max(60.0, 0.25 * w) <= cx <= ax2 + max(60.0, 0.25 * w)
            and ay1 - 260 <= cy <= ay2 + 420)


def regions(marks: list[dict], size: tuple[int, int], page_name: str = "") -> list[tuple[int, int, int, int]]:
    """The boxes (screenshot pixels) a picture may show. Pure."""
    iw, ih = size
    area = float(max(1, iw * ih))
    anchors, keep = [], []
    for m in marks or []:
        b = _box(m)
        if not b:
            continue
        name = str(m.get("name") or "")
        if _ENTRY_RE.search(name):
            anchors.append(b)
            keep.append(b)
        elif _names_identity(name, page_name):
            keep.append(b)
    parts = []
    for m in marks or []:
        b = _box(m)
        if b and _PART_RE.match(str(m.get("name") or "")) and any(_near(a, b) for a in anchors):
            parts.append(b)
            keep.append(b)
    if anchors and parts:
        # The composer's own body between its box and its buttons (the identity line and
        # the words being written are drawn there, unlabelled).
        group = anchors + parts
        keep.append((min(g[0] for g in group), min(g[1] for g in group),
                     max(g[2] for g in group), max(g[3] for g in group)))
    out = []
    for x1, y1, x2, y2 in keep:
        x1, y1 = max(0, int(x1) - PAD), max(0, int(y1) - PAD)
        x2, y2 = min(iw, int(x2) + PAD), min(ih, int(y2) + PAD)
        if x2 - x1 < 4 or y2 - y1 < 4 or (x2 - x1) * (y2 - y1) > MAX_SHARE * area:
            continue
        if (x1, y1, x2, y2) not in out:
            out.append((x1, y1, x2, y2))
    return out


def _inside_any(m: dict, boxes) -> bool:
    b = _box(m)
    if not b:
        return False
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return any(x1 <= cx <= x2 and y1 <= cy <= y2 for x1, y1, x2, y2 in boxes)


def mask(data: bytes, boxes) -> bytes:
    """The picture with everything outside `boxes` painted black, as PNG."""
    from PIL import Image

    src = Image.open(io.BytesIO(data)).convert("RGB")
    out = Image.new("RGB", src.size, (0, 0, 0))
    for box in boxes:
        out.paste(src.crop(box), box[:2])
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def _on_a_social_page() -> bool:
    try:
        from urllib.parse import urlparse

        from app.browser import runtime_router
        from app.social import recognize

        host = (urlparse(runtime_router.current_address() or "").hostname or "").lower()
        return any(host == h or host.endswith("." + h) for hs in recognize.HOSTS.values() for h in hs)
    except Exception:  # noqa: BLE001 - an unreadable address is not a social page
        return False


def applies(*, real_call: bool) -> bool:
    from app.social import composer_workflow

    if composer_workflow.current():
        return True
    return bool(real_call) and _on_a_social_page()


def limit(data: bytes, marks: list[dict] | None, *, real_call: bool) -> Optional[dict[str, Any]]:
    """None when no limit applies; else {ok, data, marks, boxes} or a refusal {ok: False,
    reason, message}."""
    if not applies(real_call=real_call):
        return None
    from app.social import composer_workflow

    try:
        from PIL import Image

        size = Image.open(io.BytesIO(data)).size
    except Exception:  # noqa: BLE001 - a picture that cannot be read is not sent
        return {"ok": False, "reason": REFUSED, "message": REFUSED_MESSAGE}
    page = (composer_workflow.current() or {}).get("page_name", "")
    boxes = regions(list(marks or []), size, page)
    if not boxes:
        return {"ok": False, "reason": REFUSED, "message": REFUSED_MESSAGE}
    try:
        masked = mask(data, boxes)
    except Exception:  # noqa: BLE001 - never send the unmasked picture instead
        return {"ok": False, "reason": REFUSED, "message": REFUSED_MESSAGE}
    return {"ok": True, "data": masked, "boxes": boxes,
            "marks": [m for m in marks or [] if _inside_any(m, boxes)]}
