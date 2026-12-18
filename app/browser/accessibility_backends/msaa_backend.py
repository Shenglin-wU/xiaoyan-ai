"""MSAA / IAccessible backend (開發指令: 低資源本機瀏覽器 §五.2).

Reading delegates to msaa_reader (oleacc IAccessible walk). Used when UIA doesn't
expose the page content yet — Chrome implements classic MSAA so links are still
reachable. Real, no extension/CDP.
"""

from __future__ import annotations

from typing import Any

from app.browser import msaa_reader

source = "msaa"


def available() -> bool:
    return msaa_reader.available()


def links(handle: str) -> dict[str, Any]:
    r = msaa_reader.web_content_links(handle)
    return {"available": bool(r.get("available")), "source": source,
            "links": r.get("links", []), "reason": r.get("reason", "")}
