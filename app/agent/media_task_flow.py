"""Media-task flow control (開發指令: 搜尋成功後仍重複搜尋 的底層修正).

The concrete real-machine bug: for 「打開 YouTube 播放一個熱血音樂」 the FIRST search
already succeeded (multiple video results were on screen), but because the DOM /
playback state / precise element evidence was not yet obtained, the system treated
"not yet confirmed" (UNKNOWN) as "search FAILED" and searched again, and again, then
jumped to a guessed watch URL — drifting page/focus/tab/candidate state until the
task failed.

Core principle enforced here: **UNKNOWN ≠ FAILURE**. This module is pure +
offline-testable and site-agnostic (no hard-coded YouTube selectors/coordinates).
It gives the loop:

  • a MONOTONIC task stage machine (only moves forward; rolls back ONLY on explicit
    failure evidence — never because DOM/CDP/Vision/playback/current_url is merely
    "not yet available");
  • search-success detection (results_visible from any of several evidences);
  • a search_attempt_budget that blocks a repeat / near-duplicate query unless there
    is explicit failure evidence;
  • a candidate pool + "select current candidate first" action priority;
  • a direct-watch-URL source restriction (never a model-guessed URL);
  • an outcome verdict where UNKNOWN's next_action is observe_or_verify, NOT
    retry_search.

The LLM stays the decision maker; this is injected as a guard + hint, not a fixed
PlanRunner flow.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

# Monotonic stages (index order == progress order).
STAGES = ["idle", "site_ready", "query_submitted", "results_visible",
          "candidate_selected", "media_page_open", "playing_verified", "completed"]

# The ONLY evidences that justify rolling a stage back / allowing another search.
FAILURE_EVIDENCE = {"results_empty", "page_error", "candidate_dead",
                    "navigation_failed", "playback_failed"}

# Reasons that are NOT failures (UNKNOWN) — must never trigger a re-search.
_NON_FAILURE = {"dom_unavailable", "cdp_unavailable", "vision_low_confidence",
                "playback_unconfirmed", "current_url_unavailable"}

_MEDIA_TASK_MARKERS = ("播放", "播", "放一", "放個", "放首", "聽", "音樂", "歌",
                       "影片", "video", "play", "music", "song", "mv", "youtube",
                       "podcast", "直播")


def stage_index(stage: str) -> int:
    return STAGES.index(stage) if stage in STAGES else 0


def is_media_play_task(text: str) -> bool:
    """Heuristic: is this a 'play some media' task that should use the fast path?"""
    t = (text or "").lower()
    return any(m in t for m in _MEDIA_TASK_MARKERS)


def new_state(*, max_initial_searches: int = 1, max_query_refinements: int = 1) -> dict:
    return {
        "active": True,
        "stage": "idle",
        "search_count": 0,
        "max_initial_searches": max_initial_searches,
        "max_query_refinements": max_query_refinements,
        "refinements_used": 0,
        "queries_used": [],
        "last_typed_query": "",
        "failure_evidence": [],
        "results_unusable": False,   # current results proven unusable -> refinement allowed
        "candidate_pool": [],        # [{id, href, label}]
        "rejected": [],              # rejected candidate ids
    }


# --- query helpers -------------------------------------------------------------
def norm_query(q: str) -> str:
    t = (q or "").strip().lower()
    return re.sub(r"\s+", "", re.sub(r"[^\w一-鿿]+", "", t))


def extract_query_from_url(url: str) -> str:
    """The search query carried by a results URL (search_query=/q=/search_query),
    or '' if the URL is not a search-results URL."""
    try:
        p = urlparse(url or "")
    except Exception:  # noqa: BLE001
        return ""
    qs = parse_qs(p.query or "")
    for key in ("search_query", "q", "query", "search"):
        if qs.get(key):
            return qs[key][0]
    return ""


def is_results_url(url: str) -> bool:
    u = (url or "").lower()
    return bool(extract_query_from_url(url)) or "/results" in u or "/search" in u


def is_watch_url(url: str) -> bool:
    u = (url or "").lower()
    return ("/watch" in u) or ("watch?v=" in u) or ("youtu.be/" in u) \
        or bool(re.search(r"/(video|v|embed)/", u))


# --- search submission classification -----------------------------------------
def is_search_submission(name: str, args: dict, state: dict) -> tuple[bool, str]:
    """Is this tool call a NEW search submission? Returns (is_search, query).

    A search is: navigating to a results/search URL, or pressing Enter right after
    a query was typed into the search box. Typing alone is NOT a submission (it just
    records the candidate query)."""
    args = args or {}
    if name == "browser_navigate":
        url = args.get("url", "")
        if is_results_url(url):
            return True, extract_query_from_url(url)
        return False, ""
    if name == "browser_press_key":
        key = (args.get("key") or "").lower()
        if key in ("enter", "return", "\n") and state.get("last_typed_query"):
            return True, state.get("last_typed_query", "")
        return False, ""
    return False, ""


# --- outcome verdict (UNKNOWN != FAILURE) -------------------------------------
def classify_outcome(name: str, result: Any) -> dict:
    """{result: success|failure|unknown, evidence, next_action}. UNKNOWN's default
    next_action is observe_or_verify — NEVER retry_search."""
    data = getattr(result, "data", None) or {}
    success = bool(getattr(result, "success", False))
    verified = bool(getattr(result, "verified", False))
    err = getattr(result, "error_type", "") or ""

    if err in FAILURE_EVIDENCE or err in ("navigation_failed", "source_unreachable",
                                          "source_unusable"):
        return {"result": "failure", "evidence": [err or "navigation_failed"],
                "next_action": "recover_or_pick_next"}
    if name == "browser_verify_media":
        if verified:
            return {"result": "success", "evidence": data.get("verification_evidence") or
                    ["media_playing"], "next_action": "complete"}
        # not confirmed yet — UNKNOWN, not failure
        return {"result": "unknown", "evidence": [], "next_action": "observe_or_verify"}
    if success:
        return {"result": "success", "evidence": ["executed"], "next_action": "advance"}
    # A non-failure error (DOM/CDP/Vision/url not yet available) is UNKNOWN.
    if err in _NON_FAILURE or not err:
        return {"result": "unknown", "evidence": [], "next_action": "observe_or_verify"}
    return {"result": "unknown", "evidence": [err], "next_action": "observe_or_verify"}


# --- results-visible detection -------------------------------------------------
def results_visible_evidence(name: str, result: Any) -> list[str]:
    """Any credible sign the search succeeded (§二). Multiple thumbnails, a
    video_result target, an accessibility video link, a results-page url/title, or a
    populated candidate list all count."""
    data = getattr(result, "data", None) or {}
    ev: list[str] = []
    if name == "browser_find_candidates" and int(data.get("count") or 0) > 0:
        ev.append("candidate_list_populated")
    if name == "browser_navigate" and is_results_url(data.get("url", "")):
        ev.append("results_page_url")
    groups = data.get("groups") or {}
    if isinstance(groups, dict):
        links = groups.get("result_links") or []
        if isinstance(links, list) and len(links) >= 2:
            ev.append("multiple_result_links")
    targets = data.get("clickable_targets") or []
    if isinstance(targets, list) and any(
            (t or {}).get("role") in ("video_result", "video", "link") for t in targets):
        ev.append("vision_video_results")
    title = (data.get("title") or "").lower()
    if "youtube" in title and ("search" in title or "結果" in title or "results" in title):
        ev.append("results_title")
    return ev


def _candidates_from_result(result: Any) -> list[dict]:
    data = getattr(result, "data", None) or {}
    pool = []
    for c in (data.get("ranked") or data.get("candidates") or data.get("clickable_targets") or []):
        if not isinstance(c, dict):
            continue
        cid = c.get("candidate_id") or c.get("id") or c.get("ref") or ""
        href = c.get("href") or c.get("url") or ""
        pool.append({"id": cid, "href": href, "label": c.get("label") or c.get("name") or ""})
    return [c for c in pool if c["id"] or c["href"]]


# --- state update --------------------------------------------------------------
def _advance(state: dict, target: str) -> None:
    if stage_index(target) > stage_index(state["stage"]):
        state["stage"] = target


def update_from_result(state: dict, name: str, result: Any) -> dict:
    """Advance the monotonic stage + maintain candidate pool / failure evidence from
    a tool result. Stage rolls back ONLY on explicit failure evidence."""
    if not state.get("active"):
        return state
    verdict = classify_outcome(name, result)
    data = getattr(result, "data", None) or {}
    success = bool(getattr(result, "success", False))

    # site_ready / query_submitted from a navigate
    if name == "browser_navigate" and success:
        if is_results_url(data.get("url", "")):
            _advance(state, "query_submitted")
        else:
            _advance(state, "site_ready")

    # results_visible from any credible evidence
    if results_visible_evidence(name, result):
        _advance(state, "results_visible")
        pool = _candidates_from_result(result)
        if pool:
            state["candidate_pool"] = pool
        state["results_unusable"] = False

    # candidate selected / media page open
    if name in ("browser_click", "browser_click_candidate", "browser_click_visual_target") and success:
        _advance(state, "candidate_selected")
        nxt = data.get("next_action")
        if data.get("result") in ("ok", "opened_not_yet_playing") or nxt == "press_play_or_verify":
            _advance(state, "media_page_open")

    # playback verified
    if name == "browser_verify_media" and bool(getattr(result, "verified", False)):
        _advance(state, "playing_verified")
        _advance(state, "completed")

    # Explicit results_empty: a candidate search that found ZERO usable results
    # (this IS failure evidence and allows ONE refinement) — distinct from a generic
    # "not yet confirmed" which stays UNKNOWN.
    if name == "browser_find_candidates" and int(data.get("count") or 0) == 0 \
            and stage_index(state["stage"]) >= stage_index("query_submitted"):
        state["results_unusable"] = True
        if "results_empty" not in state["failure_evidence"]:
            state["failure_evidence"].append("results_empty")

    # other explicit failure evidence -> allow recovery (NOT from UNKNOWN)
    if verdict["result"] == "failure":
        ev = verdict["evidence"][0] if verdict["evidence"] else "navigation_failed"
        state["failure_evidence"].append(ev)

    # a dead candidate -> reject it, pick next (results still usable)
    if data.get("result") == "dead_video" or data.get("next_action") == "reject_and_pick_next":
        cid = data.get("clicked_target") or data.get("candidate_id")
        if cid and cid not in state["rejected"]:
            state["rejected"].append(cid)
        if state["candidate_pool"] and all(c["id"] in state["rejected"]
                                           for c in state["candidate_pool"] if c["id"]):
            state["results_unusable"] = True  # every candidate exhausted -> refine allowed
    return state


def note_typed_text(state: dict, name: str, args: dict) -> None:
    """Record a typed query so a following Enter is recognised as a submission."""
    if name == "browser_type" and (args or {}).get("text"):
        state["last_typed_query"] = args["text"]


# --- the guard (the teeth) -----------------------------------------------------
def guard_tool_call(state: dict, name: str, args: dict) -> dict:
    """Decide whether a tool call is allowed. Blocks an illegal repeat search and a
    model-guessed watch URL. {allowed, reason, message, next_action}."""
    if not state.get("active"):
        return {"allowed": True}
    args = args or {}

    # Direct watch URL must come from a real source, never a guessed/remembered URL.
    if name == "browser_navigate" and is_watch_url(args.get("url", "")):
        if not watch_url_allowed(state, args.get("url", "")):
            return {"allowed": False, "reason": "unverified_watch_url",
                    "next_action": "select_candidate",
                    "message": "我不會用沒驗證過的影片網址。畫面上已經有搜尋結果了，"
                               "我直接從結果裡點一個正常影片就好。"}

    is_search, query = is_search_submission(name, args, state)
    if not is_search:
        return {"allowed": True}

    has_failure = bool(state.get("failure_evidence")) or state.get("results_unusable")

    # Results already visible and NO explicit failure -> selecting a candidate is the
    # only valid next step; a re-search here is the exact bug we are fixing.
    if stage_index(state["stage"]) >= stage_index("results_visible") and not has_failure:
        return {"allowed": False, "reason": "results_already_visible",
                "next_action": "select_candidate",
                "message": "搜尋結果已經出來了，我直接挑一個非廣告、非 Shorts 的正常影片點下去，"
                           "不需要再搜尋一次。"}

    # Duplicate / near-duplicate query is never allowed (re-running the same search).
    nq = norm_query(query)
    if nq and any(nq == norm_query(q) or nq in norm_query(q) or norm_query(q) in nq
                  for q in state.get("queries_used", [])):
        if not has_failure:
            return {"allowed": False, "reason": "duplicate_query",
                    "next_action": "select_candidate",
                    "message": "這個搜尋我已經做過、結果也出來了，我從現有結果挑一個來播放。"}

    # Budget: one initial search; a refinement only with explicit failure evidence.
    if state["search_count"] >= state["max_initial_searches"]:
        if not has_failure:
            return {"allowed": False, "reason": "search_budget_exhausted",
                    "next_action": "select_candidate",
                    "message": "我先用現有的搜尋結果挑一個影片，沒有明確證據顯示結果不可用前不再重搜。"}
        if state["refinements_used"] >= state["max_query_refinements"]:
            return {"allowed": False, "reason": "refinement_budget_exhausted",
                    "next_action": "report_honestly",
                    "message": "我已經換過搜尋條件，仍找不到可用的影片，我據實說明而不是一直重搜。"}
    return {"allowed": True}


def record_search(state: dict, name: str, args: dict) -> None:
    """After an ALLOWED search submission actually runs, update the budget."""
    is_search, query = is_search_submission(name, args, state)
    if not is_search:
        return
    state["search_count"] += 1
    if query and query not in state["queries_used"]:
        state["queries_used"].append(query)
    # a search submitted AFTER failure evidence is a refinement
    if state.get("failure_evidence") or state.get("results_unusable"):
        state["refinements_used"] += 1
    _advance(state, "query_submitted")


def watch_url_allowed(state: dict, url: str) -> bool:
    """A direct watch URL is allowed ONLY if it appears in the real candidate pool
    (read from the page) — not a model-guessed URL."""
    u = (url or "").strip()
    if not u:
        return False
    for c in state.get("candidate_pool", []):
        href = c.get("href") or ""
        if href and (href == u or href in u or u in href):
            return True
    return False


def next_action(state: dict) -> str:
    """Action priority for media tasks (§三): click current candidate first; search
    again / direct watch URL are late-stage only."""
    if not state.get("active"):
        return ""
    st = state["stage"]
    if stage_index(st) >= stage_index("playing_verified"):
        return "complete"
    if stage_index(st) >= stage_index("media_page_open"):
        return "verify_playback"
    if stage_index(st) >= stage_index("results_visible"):
        if state.get("results_unusable"):
            return "scroll_or_back_to_results_then_next_candidate"
        return "select_candidate"
    if stage_index(st) >= stage_index("site_ready"):
        return "search_once"
    return "open_site"


def directive(state: dict) -> str:
    """A short natural-language hint injected into the loop when results become
    visible — reinforces 'select a candidate, do not re-search'."""
    if not state.get("active"):
        return ""
    return ("頁面上的搜尋結果已經出現了。請直接從目前結果中選一個非廣告、非 Shorts、"
            "可正常播放的影片點下去並驗證播放；不要再搜尋一次，也不要改用未驗證的影片網址。"
            "若還沒確認播放，那是『尚未確認』不是『失敗』——重新觀察或驗證即可，不要重搜。"
            "只有在有明確失敗證據（結果全空、全部失效/廣告/Shorts、頁面錯誤）時，才考慮換條件重搜。")
