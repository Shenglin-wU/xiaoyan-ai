"""Action half of the local loop (開發指令: 低資源本機瀏覽器 §四.4-7, §十二).

choose_candidate() → act() → verify() → retry_next_candidate(). The click priority
(§十二) is: Accessibility Invoke → SetFocus+Enter → UIA/bounds coordinate click →
(visual bounds click). No LLM in this path.
"""

from __future__ import annotations

from typing import Any, Optional


def choose_candidate(candidates: list[dict], rejected: set) -> Optional[dict]:
    """First eligible candidate in ranked order: not rejected, not ad/Shorts,
    clickable (has a name to Invoke or a point to click)."""
    for c in candidates:
        cid = c.get("candidate_id")
        if cid in rejected or c.get("rejected"):
            continue
        if c.get("is_ad") or c.get("is_shorts"):
            continue
        if not (c.get("clickable_point") or (c.get("name") or c.get("label"))):
            continue
        return c
    return None


def act(handle: str, cand: dict) -> dict[str, Any]:
    """Activate a candidate by the §十二 priority. Returns {clicked, method}."""
    from app.browser.accessibility_backends import uia_backend
    from app.desktop import input_controller

    name = (cand.get("name") or cand.get("label") or "").strip()
    # A control that publishes, sends, likes or deletes on a platform with accounts is never
    # pressed from here: this loop has nobody to ask and no authorization to check (P0b S4).
    try:
        from app.browser import runtime_router

        if runtime_router.outward_label_refusal(handle, name, str(cand.get("role") or "")):
            return {"clicked": False, "method": "refused", "reason": "outward_control_needs_authorization"}
    except Exception:  # noqa: BLE001 - not knowing is not pressing
        return {"clicked": False, "method": "refused", "reason": "outward_check_unavailable"}
    # 1+2) Accessibility Invoke / SetFocus+Enter (no coordinates) for a11y candidates
    accessible = cand.get("source") in ("uia", "msaa", "ia2", "focus")
    if name and accessible and uia_backend.available():
        r = uia_backend.invoke(handle, name=name, bounds=cand.get("bounds"))
        if r.get("success"):
            return {"clicked": True, "method": r.get("method", "uia_invoke")}
        if r.get("reason") in ("page_element_not_found", "ambiguous_page_element", "page_element_changed",
                               "page_element_not_identifiable", "page_count_incomplete"):
            # Not the one link of that name any more (gone, or several): never clicked at
            # the read's point instead (UIA identity fix, 2026-11-28).
            return {"clicked": False, "method": "not_confirmed", "reason": r.get("reason")}
    # 3) UIA bounding-rectangle / coordinate click (DPI-mapped) — incl. visual regions
    pt = cand.get("clickable_point")
    if pt:
        from app.browser import existing_browser_executor as uia_exec

        if accessible:
            # A control read by accessibility is clicked at its point only while it is still
            # what lies there; a picture region (vision) is a point by design.
            from app.browser import point_check

            if not point_check.still_there(handle, cand).get("ok"):
                return {"clicked": False, "method": "not_confirmed", "reason": "target_not_confirmed"}
        uia_exec.focus(handle)
        input_controller.click_screen(int(pt[0]), int(pt[1]), expect_window=handle)
        return {"clicked": True, "method": "bounds_click"}
    return {"clicked": False, "method": "none"}


def verify(handle: str, before_title: str) -> dict[str, Any]:
    """Verify playback (multi-signal) and page change. {verified, evidence, changed}."""
    from app.browser import action_verifier

    play = action_verifier.verify_playback()
    page = action_verifier.verify_page_changed(handle, before_title)
    evidence = list(play.get("evidence", [])) + page.get("evidence", [])
    return {"verified": bool(play.get("verified")), "evidence": evidence,
            "changed": page.get("changed", False), "after_title": page.get("after", "")}
