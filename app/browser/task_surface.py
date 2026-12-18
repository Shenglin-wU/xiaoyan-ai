"""Task-surface alignment for human-operation web tasks.

A matching domain is not enough. For example, a social posting task on a
facebook.com/reel/... viewer is on the right site but the wrong task surface. This
module keeps that distinction generic: compose/publish tasks need an authoring
surface, not an immersive content/detail viewer.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse


CONTENT_VIEWER_PATH_MARKERS = (
    "/reel", "/reels", "/watch", "/video", "/videos", "/photo", "/photos",
    "/story", "/stories", "/posts/", "/permalink/", "/status/", "/p/",
    "/tv/", "/shorts/", "/commerce/listing", "/marketplace/item",
)


def classify(url: str, *, task_type: str = "", platform: str = "") -> dict[str, Any]:
    """Return whether the visible page is suitable for the requested task.

    Site-specific selectors are deliberately avoided. The rule is about task shape:
    a compose/publish task should not operate inside an immersive content viewer or
    detail permalink, even when the domain matches.
    """
    parsed = urlparse(url or "")
    path = (parsed.path or "/").lower()
    host = (parsed.hostname or "").lower().removeprefix("www.")
    compose_task = (task_type or "").lower() in {
        "social_post", "content_task", "compose_email", "send_message",
    }
    if not compose_task:
        return {"ok": True, "reason": "", "surface": "any", "host": host, "path": path}
    if any(path == m or path.startswith(m + "/") for m in CONTENT_VIEWER_PATH_MARKERS):
        return {"ok": False, "reason": "content_viewer_surface",
                "surface": "content_viewer", "host": host, "path": path,
                "platform": platform}
    return {"ok": True, "reason": "", "surface": "authoring_or_unknown",
            "host": host, "path": path, "platform": platform}
