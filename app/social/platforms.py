"""What each platform's post looks like (Phase 2: adapt the content to the platform).

The limits come from the platforms' public help pages as of 2026 and have NOT been
checked against the live sites from 小言 (owner, 2026-11-16: 「Do not claim full
compatibility unless verified」) - every profile carries `verified: False`, and the page
says so. They are used two ways: the writer is told the shape to write in, and a draft
that does not fit (too long, too many hashtags, no video for a video platform) is held
for the owner instead of being cut or published.
"""

from __future__ import annotations

import re
from typing import Any

PROFILES: dict[str, dict[str, Any]] = {
    "facebook": {
        "name": "Facebook", "max_chars": 5000, "ideal": (80, 400), "max_hashtags": 3,
        "media": "optional", "media_kinds": ("image", "video"),
        "shape": "一段到三段的貼文，開頭一句就講重點，可以用條列；結尾可以邀請留言分享經驗，但不要「留言+1」「按讚分享」這種要求。",
    },
    "instagram": {
        "name": "Instagram", "max_chars": 2200, "ideal": (60, 300), "max_hashtags": 10,
        "media": "required", "media_kinds": ("image", "video"),
        "shape": "配合照片的說明文字：第一行要能單獨看懂（會被摺疊），內文短，hashtag 放最後一行。",
    },
    "threads": {
        "name": "Threads（脆）", "max_chars": 500, "ideal": (40, 250), "max_hashtags": 1,
        "media": "optional", "media_kinds": ("image", "video"),
        "shape": "像跟朋友聊天的一則短文，口語、一個重點，最多一個 hashtag（主題標籤）。",
    },
    "youtube": {
        "name": "YouTube", "max_chars": 5000, "ideal": (80, 600), "max_hashtags": 3, "title_max": 100,
        "media": "required", "media_kinds": ("video",),
        "shape": "要有影片。寫影片標題（100 字以內，第一行）與說明：第一兩行講影片在講什麼。",
    },
    "tiktok": {
        "name": "TikTok", "max_chars": 2200, "ideal": (20, 150), "max_hashtags": 5,
        "media": "required", "media_kinds": ("video",),
        "shape": "要有直式短影片。說明一兩句，口語，hashtag 放最後。",
    },
}
UNVERIFIED_NOTE = "平台規格依公開說明整理，還沒有在真實平台上驗證過。"

# What a picture or video should be like on each platform (M5). Reference values from the
# platforms' public help as remembered on 2026-11-16 - NOT checked against the live sites
# (`verified: False` on every one; the page says so). A file outside them is not used by
# itself; the owner can still choose it.
MEDIA_SPECS: dict[str, dict[str, Any]] = {
    "facebook": {"aspect": None, "min_short_side": 400, "video_max_s": None, "prefer": ""},
    "instagram": {"aspect": (0.8, 1.91), "min_short_side": 320, "video_max_s": 180, "prefer": "portrait"},
    "threads": {"aspect": None, "min_short_side": 320, "video_max_s": 300, "prefer": ""},
    "youtube": {"aspect": None, "min_short_side": 360, "video_max_s": None, "prefer": "landscape"},
    "tiktok": {"aspect": (0.5, 0.8), "min_short_side": 360, "video_max_s": 600, "prefer": "portrait"},
}


def media_spec(platform: str) -> dict[str, Any]:
    spec = MEDIA_SPECS.get(platform) or MEDIA_SPECS["facebook"]
    return {**spec, "verified": False, "note": "參考值，依公開說明整理，未在真實平台驗證"}


def media_problems(platform: str, f: dict[str, Any]) -> list[str]:
    """Why this indexed file does not fit the platform (empty when it fits)."""
    spec, p = media_spec(platform), profile(platform)
    out: list[str] = []
    if f.get("kind") not in p["media_kinds"]:
        out.append(f"{p['name']} 要的是{'影片' if p['media_kinds'] == ('video',) else '照片或影片'}")
    w, h = int(f.get("width") or 0), int(f.get("height") or 0)
    if w and h:
        if spec["aspect"] and not (spec["aspect"][0] <= w / h <= spec["aspect"][1]):
            out.append(f"長寬比 {w}×{h} 不在 {p['name']} 建議的範圍（{spec['aspect'][0]}～{spec['aspect'][1]}，未驗證的參考值）")
        if min(w, h) < spec["min_short_side"]:
            out.append(f"解析度太低（短邊 {min(w, h)} 像素，建議至少 {spec['min_short_side']}）")
    if f.get("kind") == "video" and spec["video_max_s"] and (f.get("duration") or 0) > spec["video_max_s"]:
        out.append(f"影片 {int(f['duration'])} 秒，超過 {p['name']} 建議的 {spec['video_max_s']} 秒（未驗證的參考值）")
    return out
_HASHTAG_RE = re.compile(r"(?<![\w#])#[^\s#]+")


def profile(platform: str) -> dict[str, Any]:
    p = PROFILES.get(platform) or PROFILES["facebook"]
    return {**p, "key": platform if platform in PROFILES else "facebook", "verified": False}


def needs_media(platform: str, media_kind: str = "") -> bool:
    return profile(platform)["media"] == "required" or media_kind in ("image", "video")


def media_kinds(platform: str, media_kind: str = "") -> tuple[str, ...]:
    kinds = profile(platform)["media_kinds"]
    if media_kind in ("image", "video") and media_kind in kinds:
        return (media_kind,)
    return kinds


def problems(platform: str, text: str, *, title: str = "", media: list[str] | None = None,
             media_kind_found: str = "") -> list[str]:
    """Why this draft does not fit the platform (empty when it fits)."""
    p = profile(platform)
    out: list[str] = []
    body = text or ""
    if len(body) > p["max_chars"]:
        out.append(f"{p['name']} 一則最多約 {p['max_chars']} 字，這篇有 {len(body)} 字")
    tags = _HASHTAG_RE.findall(body)
    if len(tags) > p["max_hashtags"]:
        out.append(f"hashtag 有 {len(tags)} 個，{p['name']} 建議最多 {p['max_hashtags']} 個")
    if p.get("title_max"):
        if not title:
            out.append(f"{p['name']} 要有標題")
        elif len(title) > p["title_max"]:
            out.append(f"標題 {len(title)} 字，{p['name']} 最多 {p['title_max']} 字")
    if p["media"] == "required" and not media:
        kinds = "、".join({"image": "照片", "video": "影片"}[k] for k in p["media_kinds"])
        out.append(f"{p['name']} 一定要有{kinds}")
    if media and media_kind_found and media_kind_found not in p["media_kinds"]:
        out.append(f"{p['name']} 要的是影片，選到的是照片")
    return out
