"""Local Controller (開發指令: 低資源本機瀏覽器 §四/§八/§十/§十一/§十三/§十四).

The provider-free Perception–Action Loop. Given a one-shot high-level plan
({goal, site, query, selection_policy, verify}), it runs:

    observe → classify_page_state → extract_candidates → choose_candidate →
    act → verify → retry_next_candidate → complete

entirely on the local machine, WITHOUT calling the remote LLM for each step — so a
simple media task completes even if the remote AI is temporarily offline (§八/§十).
It NEVER searches (search is one step upstream; here results are already visible),
never opens a new tab, never guesses a watch URL. Bounded by the §十三 budgets and
returns a §十四 execution record. It keeps ONE task state (§十一) — it does not
rebuild media_task_flow each round.
"""

from __future__ import annotations

import time
from typing import Any, Optional

# §十三 stop conditions.
BUDGET = {"max_observations_same_revision": 2, "max_focus_steps": 30,
          "max_candidate_attempts": 5, "max_local_replans": 3, "max_searches": 1}


def _new_record(task_id: str, query: str) -> dict[str, Any]:
    return {  # §十四 execution record (also feeds the "查看執行過程" panel)
        "task_id": task_id, "current_stage": "idle", "perception_backend": "",
        "page_content_tree_found": False, "candidate_count": 0, "candidate_source": "",
        "selected_candidate_id": None, "search_count": 0, "focus_steps": 0,
        "local_action_count": 0, "llm_rounds": 0, "duplicate_observations": 0,
        "tabs_created": 0, "verification_evidence": [], "query": query}


def run(*, handle: Optional[str] = None, query: str = "", plan: Optional[dict] = None,
        task_id: str = "local", budget: Optional[dict] = None) -> dict[str, Any]:
    """Run the local loop on the CURRENT results page. Returns
    {success, stage, candidate_id, record, reason}. No LLM calls anywhere here."""
    from app.browser import action_loop, perception_loop
    from app.browser import action_verifier as av

    b = {**BUDGET, **(budget or {})}
    plan = plan or {}
    query = query or plan.get("query", "")
    rec = _new_record(task_id, query)

    if handle is None:
        from app.browser import runtime_router as rr
        win = rr._ensure_normal_window()  # noqa: SLF001
        if not win.get("ok"):
            rec["current_stage"] = "site_ready"
            return {"success": False, "stage": "site_ready",
                    "reason": "normal_browser_unavailable", "record": rec}
        handle = win["handle"]

    # ---- perception (with bounded re-observe on an empty/unchanged view) ----
    pool = perception_loop.observe(handle, query=query)
    rec["perception_backend"] = pool.get("source", "")
    rec["page_content_tree_found"] = bool(pool.get("available"))
    last_rev = pool.get("revision")
    reobs = 0
    while not (pool.get("available") and pool.get("count", 0) > 0):
        if reobs >= b["max_observations_same_revision"]:
            rec["current_stage"] = "query_submitted"
            return {"success": False, "stage": "query_submitted",
                    "reason": pool.get("reason", "no_candidates"), "record": rec}
        reobs += 1
        rec["duplicate_observations"] += 1
        time.sleep(0.6)
        pool = perception_loop.observe(handle, query=query)
        if pool.get("revision") == last_rev:
            rec["duplicate_observations"] += 0
        last_rev = pool.get("revision")
        rec["perception_backend"] = pool.get("source", rec["perception_backend"])

    rec["current_stage"] = "results_visible"
    rec["candidate_count"] = pool.get("count", 0)
    rec["candidate_source"] = pool.get("source", "")
    candidates = perception_loop.extract_candidates(pool)

    # ---- action: choose → act → verify → retry next ----
    rejected: set = set()
    attempts = 0
    while attempts < b["max_candidate_attempts"]:
        cand = action_loop.choose_candidate(candidates, rejected)
        if cand is None:
            break
        attempts += 1
        rec["local_action_count"] += 1
        rec["selected_candidate_id"] = cand.get("candidate_id")
        rec["current_stage"] = "candidate_selected"
        before = av.window_title(handle)
        outcome = action_loop.act(handle, cand)
        if not outcome.get("clicked"):
            rejected.add(cand.get("candidate_id"))
            continue
        rec["current_stage"] = "media_page_open"
        time.sleep(1.0)
        v = action_loop.verify(handle, before)
        if v.get("verified"):
            rec["current_stage"] = "playing_verified"
            rec["verification_evidence"] = v.get("evidence", [])
            return {"success": True, "stage": "completed",
                    "candidate_id": cand.get("candidate_id"), "name": cand.get("name"),
                    "click_method": outcome.get("method"), "record": rec,
                    "reason": "ok"}
        # not playing -> reject this candidate; if the click navigated away (to a
        # watch page), go BACK to the results page before picking the next candidate
        # (§十二.4) — never re-search, never a new tab.
        rejected.add(cand.get("candidate_id"))
        cand["rejected"] = True
        if v.get("changed"):
            try:
                from app.browser import existing_browser_executor as uia_exec
                uia_exec.focus(handle)
                uia_exec.press("Alt+Left")           # browser Back -> results page
                time.sleep(0.8)
            except Exception:  # noqa: BLE001
                pass
        pool = perception_loop.observe(handle, query=query)
        if pool.get("available"):
            candidates = perception_loop.extract_candidates(pool)
            rec["candidate_count"] = pool.get("count", rec["candidate_count"])

    rec["current_stage"] = "candidate_selected"
    return {"success": False, "stage": "candidate_selected",
            "reason": "no_playable_candidate", "candidates_tried": attempts,
            "record": rec}
