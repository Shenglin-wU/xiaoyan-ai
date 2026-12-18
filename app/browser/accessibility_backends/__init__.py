"""Multi-backend accessibility (開發指令: 低資源本機瀏覽器 §五).

Canonical, ordered accessibility backends for reading the normal browser's WEB
CONTENT (links/buttons) without extension / CDP / Chrome-for-Testing:

    UIA  →  MSAA / IAccessible  →  IAccessible2 (best-effort)

Each backend exposes `available()` and `links(handle) -> {available, source, links}`
where every link carries role / name / bounds / clickable_point / visible. The UIA
backend additionally exposes `invoke()` (Accessibility Invoke / SetFocus+Enter) so a
candidate can be activated WITHOUT a coordinate click. Honest available=False on
failure so the caller falls through to the next backend (then keyboard focus, then
the lightweight CPU visual locator) — never a stop, never a fabricated link.
"""

from __future__ import annotations

from typing import Any


def ordered_backends():
    from app.browser.accessibility_backends import ia2_backend, msaa_backend, uia_backend

    return [uia_backend, msaa_backend, ia2_backend]


def read_links(handle: str) -> dict[str, Any]:
    """First backend that yields links wins; reports which backend produced them."""
    for be in ordered_backends():
        try:
            if not be.available():
                continue
            r = be.links(handle)
        except Exception:  # noqa: BLE001
            continue
        if r.get("available") and r.get("links"):
            return r
    return {"available": False, "source": "", "links": [],
            "reason": "no_accessibility_backend_links"}
