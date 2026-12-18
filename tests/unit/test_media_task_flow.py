"""Tests for the media-task flow fix (開發指令: 搜尋成功後仍重複搜尋).

Core principle under test: UNKNOWN != FAILURE. A successful first search must lead
to selecting a candidate, never another search, unless there is explicit failure
evidence.
"""

from __future__ import annotations

from app.agent import media_task_flow as mf
from app.tools.results import ToolResult


def _ok(name_data, **kw):
    return ToolResult(success=True, summary="", data=name_data, **kw)


# --- task detection + budget ---------------------------------------------------
def test_is_media_play_task():
    assert mf.is_media_play_task("幫我打開 YouTube 播放一個熱血音樂")
    assert mf.is_media_play_task("放首歌")
    assert not mf.is_media_play_task("幫我查台北房價")


def test_new_state_default_budget():
    s = mf.new_state()
    assert s["max_initial_searches"] == 1 and s["max_query_refinements"] == 1
    assert s["search_count"] == 0 and s["queries_used"] == []


# --- search-success detection --------------------------------------------------
def test_results_visible_from_candidates():
    s = mf.new_state()
    r = _ok({"count": 5, "ranked": [{"id": "c1", "href": "https://youtube.com/watch?v=a"}]})
    mf.update_from_result(s, "browser_find_candidates", r)
    assert s["stage"] == "results_visible"
    assert s["candidate_pool"] and s["candidate_pool"][0]["id"] == "c1"


def test_results_visible_from_result_links():
    s = mf.new_state()
    r = _ok({"groups": {"result_links": [{"ref": "e1"}, {"ref": "e2"}, {"ref": "e3"}]}})
    mf.update_from_result(s, "browser_snapshot", r)
    assert s["stage"] == "results_visible"


# --- the core bug: UNKNOWN must not allow a re-search --------------------------
def test_repeat_search_blocked_after_results_visible():
    s = mf.new_state()
    mf.update_from_result(s, "browser_find_candidates", _ok({"count": 5}))
    # model tries to navigate to a results URL again -> blocked
    g = mf.guard_tool_call(s, "browser_navigate",
                           {"url": "https://www.youtube.com/results?search_query=熱血搖滾"})
    assert g["allowed"] is False and g["reason"] == "results_already_visible"
    assert g["next_action"] == "select_candidate"


def test_press_enter_research_blocked_after_results():
    s = mf.new_state()
    mf.update_from_result(s, "browser_find_candidates", _ok({"count": 5}))
    mf.note_typed_text(s, "browser_type", {"text": "熱血搖滾音樂"})
    g = mf.guard_tool_call(s, "browser_press_key", {"key": "Enter"})
    assert g["allowed"] is False


def test_duplicate_query_blocked():
    s = mf.new_state()
    # first search runs
    mf.record_search(s, "browser_navigate", {"url": "https://yt/results?search_query=熱血搖滾音樂"})
    # not yet results_visible but same query again -> duplicate block
    g = mf.guard_tool_call(s, "browser_navigate",
                           {"url": "https://yt/results?search_query=熱血搖滾音樂"})
    assert g["allowed"] is False and g["reason"] in ("duplicate_query", "search_budget_exhausted")


def test_unknown_outcome_is_not_failure():
    s = mf.new_state()
    # verify_media not confirmed -> unknown, observe_or_verify, NOT retry_search
    v = mf.classify_outcome("browser_verify_media",
                            ToolResult(success=False, summary="", verified=False,
                                       error_type="media_not_playing"))
    assert v["result"] == "unknown" and v["next_action"] == "observe_or_verify"
    # a DOM-unavailable error is unknown too
    v2 = mf.classify_outcome("browser_snapshot",
                             ToolResult(success=False, summary="", error_type="dom_unavailable"))
    assert v2["result"] == "unknown"


def test_unknown_does_not_roll_back_stage_or_allow_search():
    s = mf.new_state()
    mf.update_from_result(s, "browser_find_candidates", _ok({"count": 5}))
    assert s["stage"] == "results_visible"
    # an UNKNOWN verify result must NOT roll the stage back nor allow a re-search
    mf.update_from_result(s, "browser_verify_media",
                          ToolResult(success=False, summary="", verified=False,
                                     error_type="media_not_playing"))
    assert mf.stage_index(s["stage"]) >= mf.stage_index("results_visible")
    assert not s["failure_evidence"]
    g = mf.guard_tool_call(s, "browser_navigate", {"url": "https://yt/results?search_query=x"})
    assert g["allowed"] is False


# --- refinement only with explicit failure evidence ----------------------------
def test_refinement_allowed_after_results_empty():
    s = mf.new_state()
    # first search produced zero candidates -> results_empty (explicit failure)
    mf.record_search(s, "browser_navigate", {"url": "https://yt/results?search_query=abc"})
    mf.update_from_result(s, "browser_find_candidates", ToolResult(
        success=False, summary="", error_type="find_candidates_failed", data={"count": 0}))
    assert s["results_unusable"] is True
    # a DIFFERENT refined query is now allowed
    g = mf.guard_tool_call(s, "browser_navigate", {"url": "https://yt/results?search_query=different"})
    assert g["allowed"] is True


# --- watch URL source restriction ----------------------------------------------
def test_guessed_watch_url_blocked():
    s = mf.new_state()
    mf.update_from_result(s, "browser_find_candidates",
                          _ok({"count": 3, "ranked": [{"id": "c1", "href": "https://www.youtube.com/watch?v=REAL"}]}))
    # a guessed watch URL not in the candidate pool -> blocked
    g = mf.guard_tool_call(s, "browser_navigate", {"url": "https://www.youtube.com/watch?v=GUESSED"})
    assert g["allowed"] is False and g["reason"] == "unverified_watch_url"
    # the real candidate href IS allowed
    g2 = mf.guard_tool_call(s, "browser_navigate", {"url": "https://www.youtube.com/watch?v=REAL"})
    assert g2["allowed"] is True


# --- dead candidate -> pick next, not re-search --------------------------------
def test_dead_candidate_rejected_not_research():
    s = mf.new_state()
    mf.update_from_result(s, "browser_find_candidates",
                          _ok({"count": 2, "ranked": [{"id": "c1"}, {"id": "c2"}]}))
    mf.update_from_result(s, "browser_click_visual_target",
                          _ok({"result": "dead_video", "clicked_target": "c1",
                               "next_action": "reject_and_pick_next"}))
    assert "c1" in s["rejected"] and not s["results_unusable"]
    # still must select next candidate, not search again
    g = mf.guard_tool_call(s, "browser_navigate", {"url": "https://yt/results?search_query=x"})
    assert g["allowed"] is False


def test_next_action_priority():
    s = mf.new_state()
    assert mf.next_action(s) == "open_site"
    mf.update_from_result(s, "browser_navigate", _ok({"url": "https://www.youtube.com/"}))
    assert mf.next_action(s) == "search_once"
    mf.update_from_result(s, "browser_find_candidates", _ok({"count": 3}))
    assert mf.next_action(s) == "select_candidate"


def test_first_search_allowed():
    s = mf.new_state()
    g = mf.guard_tool_call(s, "browser_navigate", {"url": "https://yt/results?search_query=jazz"})
    assert g["allowed"] is True


# --- end-to-end through the real loop (executor mocked, no real browser) --------
def test_loop_blocks_research_after_results_then_clicks_candidate(monkeypatch):
    from app.agent import loop
    from app.agent.providers.base import ProviderResponse, ToolCall
    from app.agent.providers.scripted import ScriptedProvider

    ran = []

    def fake_run_tool(name, args, **kw):
        ran.append(name)
        if name == "browser_find_candidates":
            return ToolResult(success=True, summary="找到結果", verified=True,
                              data={"count": 5, "ranked": [{"id": "c1", "href": "https://youtube.com/watch?v=a"}]})
        if name == "browser_click_candidate":
            return ToolResult(success=True, summary="已點擊", verified=True,
                              data={"result": "ok"})
        return ToolResult(success=True, summary="", data={})

    monkeypatch.setattr(loop.executor, "run_tool", fake_run_tool)

    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("browser_find_candidates",
                                              {"intent": "play_media", "query": "熱血搖滾"}, "c1")]),
        # illegal: re-search after results are already visible -> must be blocked
        ProviderResponse(tool_calls=[ToolCall("browser_navigate",
                                              {"url": "https://www.youtube.com/results?search_query=熱血搖滾"}, "c2")]),
        ProviderResponse(tool_calls=[ToolCall("browser_click_candidate", {
            "candidate_id": "c1", "revision": 1}, "c3")]),
        ProviderResponse(text="好了，正在播放。"),
    ])
    res = loop.run_tool_loop(provider, "幫我打開 YouTube 播放一個熱血音樂")

    # the re-search navigate was BLOCKED (never executed) and recorded as such
    assert "browser_navigate" not in ran
    assert "browser_find_candidates" in ran and "browser_click_candidate" in ran
    blocked = [s for s in res["steps"] if str(s.get("error_type")).startswith("media_flow_blocked")]
    assert blocked and blocked[0]["tool"] == "browser_navigate"
