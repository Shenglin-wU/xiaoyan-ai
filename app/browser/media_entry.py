"""Full user-entry media flow (賈維斯化 §三/§四) — the COMPLETE path for a
"play some media" task, not just operating an already-open results page:

  plan → open the site + SEARCH ONCE → results_visible → Local Controller
  (observe → select candidate → click → verify → next-on-dead) → TaskContext.

This is the deterministic executor used by the degraded (AI-offline) fallback and by
the full-entry integration test, so search_count == 1 (a real search), tabs_created
∈ {0,1}, llm_rounds == 0. Site-agnostic mechanics (UIA/MSAA/visual via Local
Controller); the only site-specific bit is building YouTube's search-results URL,
which IS a single search (not a guessed watch URL, not hard-coded coordinates).
No Chrome-for-Testing, no extension, no CDP.
"""

from __future__ import annotations

import time
from urllib.parse import quote
from typing import Any, Optional

_SEARCH_URL = {"youtube": "https://www.youtube.com/results?search_query={q}"}


def play(query: str, *, site: str = "youtube", handle: Optional[str] = None,
         task_id: str = "media_entry", results_wait_s: float = 3.0) -> dict[str, Any]:
    """Open the site, search ONCE, then let the Local Controller pick+play+verify.
    Returns a TaskContext dict (賈維斯化 §三)."""
    from app.agent import task_context as tcmod
    from app.browser import existing_browser_executor as uia
    from app.browser import local_controller
    from app.browser import runtime_router as rr

    tc = tcmod.from_text(task_id, f"播放 {query}", risk_level="low", intent="play_media")
    if not str(query or "").strip():
        # An empty query searches for nothing and then plays whatever the site puts
        # first -- a one-hour recommendation, on the user's own browser, with nobody
        # asking for it. Refuse before touching the browser.
        tc.result = "failed"
        tc.why_stopped = "no_media_query"
        return tc.to_dict()
    tc.planner_used = True
    tc.planner_status = "deterministic"
    tc.active_backend = "existing_uia"
    tc.stage = "site_ready"

    if handle is None:
        win = rr._ensure_normal_window()  # noqa: SLF001
        if not win.get("ok"):
            tc.result = "failed"
            tc.why_stopped = "normal_browser_unavailable"
            return tc.to_dict()
        handle = win["handle"]

    # --- SEARCH ONCE (open site + run a single search), REUSING an existing tab ---
    # 通用 Web Agent §七: scan tabs and reuse a safe matching tab instead of opening a
    # new one on every play / 換歌 / search. Site-agnostic (tab_manager).
    url = _SEARCH_URL.get(site, _SEARCH_URL["youtube"]).format(q=quote(query))
    from app.browser import tab_manager
    tabrec = tab_manager.open_or_reuse(target_url=url, platform=site, task_type="media",
                                       handle=handle, task_id=task_id)
    tc.search_count = 1
    tc.stage = "query_submitted"
    tc.tabs_created = 0 if tabrec.get("reused_existing_tab") else (
        1 if tabrec.get("created_new_tab") else 0)
    if not tabrec.get("success"):
        tc.result = "failed"
        tc.why_stopped = "navigation_failed"
        d = tc.to_dict(); d["tab_reuse"] = tabrec; return d
    tc.stage = "results_visible"
    time.sleep(max(1.0, min(results_wait_s, 6.0)))

    # --- LOCAL CONTROLLER takes over (no LLM per step) ---
    out = local_controller.run(handle=handle, query=query, task_id=task_id)
    rec = out.get("record", {})
    tc.candidate_count = rec.get("candidate_count", 0)
    tc.local_action_count = rec.get("local_action_count", 0)
    tc.click_method = out.get("click_method", "") or ""
    tc.selected_candidate = out.get("candidate_id")
    tc.verification_evidence = rec.get("verification_evidence", []) or []
    tc.active_backend = rec.get("perception_backend") or tc.active_backend
    tc.stage = out.get("stage", tc.stage)
    if out.get("success"):
        tc.result = "success"
    else:
        tc.result = "partial"
        tc.why_stopped = out.get("reason", "")
    d = tc.to_dict(); d["tab_reuse"] = tabrec; return d
