"""Stable element references (Playwright MCP design, reimplemented).

Each snapshot assigns every element a ref (e1/e2…) bound to that page revision
and keeps the element's FULL descriptor — role, accessible name, tag, id, href,
data-* attributes, a per-snapshot stable token, and the frame index. The worker
resolves a ref to a Playwright Locator using that descriptor (never an index-based
nth-of-type selector). When the page changes, the revision bumps and old refs are
rejected immediately as stale — no 8-second timeout. Pure data structure,
unit-testable without a browser.
"""

from __future__ import annotations

from typing import Optional

# Fields kept for each element. `token` is the data-xiaoyan-ref attribute value
# the snapshot JS stamps onto the live DOM node for exact resolution.
_DESC_FIELDS = (
    "token", "role", "name", "text", "tag", "type", "id", "href", "data",
    "value", "value_redacted", "visible", "enabled", "in_viewport", "bounds",
    "is_ad_like", "is_sponsored_like", "frame_index", "frame_url",
)
# Fields exposed to the agent/LLM in the snapshot list (no internal token; `text`
# kept out of the bulk list for token economy — available via find_candidates).
# `value_redacted` flags a password/OTP field whose value was withheld (S2-3).
_AGENT_FIELDS = ("ref", "role", "name", "tag", "type", "href", "value",
                 "value_redacted", "visible", "enabled", "in_viewport",
                 "is_ad_like", "is_sponsored_like", "bounds")


class ElementRegistry:
    def __init__(self) -> None:
        self._revision = 0
        self._by_ref: dict[str, dict] = {}
        self._page_id = "page-1"

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def page_id(self) -> str:
        return self._page_id

    def new_snapshot(self, elements: list[dict], page_id: Optional[str] = None) -> list[dict]:
        """Register a fresh batch: bump revision, invalidate old refs, return the
        agent-facing element list (with refs)."""
        self._revision += 1
        if page_id:
            self._page_id = page_id
        self._by_ref = {}
        out = []
        for i, el in enumerate(elements, start=1):
            ref = f"e{i}"
            rec = {"ref": ref, "revision": self._revision}
            for f in _DESC_FIELDS:
                rec[f] = el.get(f)
            self._by_ref[ref] = rec
            out.append({k: rec.get(k) for k in _AGENT_FIELDS})
        return out

    def resolve(self, ref: str, revision: Optional[int] = None) -> Optional[dict]:
        """Return the full descriptor for a ref, or None if stale.

        None means: unknown ref, caller's revision mismatch, or the ref belongs to
        an older snapshot. The worker turns None into `stale_element_ref` at once
        (no locator attempt, no waiting)."""
        rec = self._by_ref.get(ref)
        if not rec:
            return None
        if revision is not None and revision != rec["revision"]:
            return None
        if rec["revision"] != self._revision:
            return None
        return rec

    def invalidate(self) -> None:
        self._revision += 1
        self._by_ref = {}
