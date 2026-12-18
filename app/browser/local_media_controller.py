"""Local media controller (開發指令: 低資源本機瀏覽器 §六/§七/§八).

A LOCAL, provider-free perception-action loop for "play a result". Once the search
results are on screen, this selects a candidate, clicks it by its real screen
bounds, verifies playback, and on a dead/no-effect candidate rejects it and picks
the next — WITHOUT asking the remote LLM for each local step, and WITHOUT requiring
the remote AI at all (so it keeps working if the AI is temporarily offline).

It is site-agnostic: candidates and their clickable points come from the live
accessibility tree (web_candidates), never hard-coded coordinates. The remote LLM
still decides the high-level task (what to search); this controller owns the tight
observe→select→click→verify inner loop.
"""

from __future__ import annotations

from typing import Any, Optional


def play_from_current_results(handle: Optional[str] = None, *, query: str = "",
                              max_candidates: int = 5) -> dict[str, Any]:
    """Thin façade kept for the browser_play_media tool: delegates to the canonical
    local_controller (the full Perception–Action state machine). No second loop."""
    from app.browser import local_controller

    r = local_controller.run(handle=handle, query=query, task_id="media",
                             budget={"max_candidate_attempts": max_candidates})
    rec = r.get("record", {})
    return {"success": r.get("success", False), "stage": r.get("stage"),
            "reason": r.get("reason"), "candidate_id": r.get("candidate_id"),
            "name": r.get("name"), "evidence": rec.get("verification_evidence", []),
            "candidates_tried": rec.get("local_action_count", 0),
            "searches": 0, "tabs_created": 0, "source": rec.get("candidate_source", ""),
            "record": rec}
