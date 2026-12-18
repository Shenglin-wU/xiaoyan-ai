"""Generic editable-field detector — from a classified candidate pool, decide WHERE
text should go. Handles the single-field case (a post composer, a chat box) and the
multi-field case (an email form: 收件者 / 主旨 / 內文) via the profile's field order.

Site-agnostic: it reasons over the generic EDITABLE_AREA semantic type + a profile's
ordered field labels. No selectors, no coordinates, no per-site flow.
"""

from __future__ import annotations

from typing import Any, Optional

from app.browser import candidate_classifier as cc
from app.browser.site_profiles import GENERIC, SiteProfile


def detect(classified: list[dict], *, profile: Optional[SiteProfile] = None) -> dict[str, Any]:
    """Return {found, primary, fields, multi_field}.

    - primary: the single editable target to type the main content into.
    - fields: ordered [{label, candidate}] when the profile defines a multi-field form
      (e.g. Gmail). Empty for a single-field site.
    - multi_field: True when >1 ordered field was matched.
    """
    p = profile or GENERIC
    editables = [c for c in (classified or []) if c["semantic_type"] == cc.EDITABLE_AREA]
    if not editables:
        return {"found": False, "primary": None, "fields": [], "multi_field": False}

    fields: list[dict] = []
    if p.editable_field_order:
        for fname in p.editable_field_order:
            match = next((e for e in editables
                          if _label_matches(e.get("label", ""), fname)), None)
            if match is not None:
                fields.append({"label": fname, "candidate": match})

    multi = len(fields) > 1
    if multi:
        # The primary content target is the last/body field (内文/body), else the last.
        primary = fields[-1]["candidate"]
    else:
        # Single field: prefer a contenteditable/textbox without a search label.
        primary = editables[0]
    return {"found": True, "primary": primary, "fields": fields, "multi_field": multi}


def _label_matches(label: str, field_name: str) -> bool:
    low = (label or "").lower()
    fn = (field_name or "").lower()
    return bool(fn) and (fn in (label or "") or fn in low)
