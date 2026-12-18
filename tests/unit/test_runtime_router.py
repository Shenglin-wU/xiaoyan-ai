"""Browser Runtime Router tests (開發指令: 通用 Agent 瀏覽器底層路由).

Every browser_* tool goes through the router; auto -> existing_uia; isolated only
when explicit; UIA never falls back to the bundled browser; DOM ops without CDP
stop honestly."""

from app.browser import runtime_router as rr


def _set_mode(monkeypatch, mode):
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", mode)


def test_default_mode_is_auto_existing_uia(monkeypatch):
    monkeypatch.delenv("XIAOYAN_BROWSER_RUNTIME", raising=False)
    # no env + (test DB default) -> auto, backend existing_uia
    monkeypatch.setattr(rr, "runtime_mode", lambda: "auto")
    assert rr._backend("auto") == rr.EXISTING_UIA


def test_runtime_router_blocks_close_page_actions(monkeypatch):
    monkeypatch.setattr(rr.worker_service, "execute",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("worker used")))
    r = rr.execute("close_tab", {})
    assert r["success"] is False
    assert r["error_type"] == "close_page_operation_forbidden"


def test_isolated_routes_to_bundled_worker(monkeypatch):
    _set_mode(monkeypatch, "isolated")
    seen = {}
    monkeypatch.setattr(rr.worker_service, "execute",
                        lambda a, p=None, t=30.0: seen.update(action=a) or {"success": True})
    r = rr.execute("snapshot", {})
    assert r["success"] and seen["action"] == "snapshot"


def test_existing_uia_direct_action_uses_executor_not_bundled(monkeypatch):
    _set_mode(monkeypatch, "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    monkeypatch.setattr(rr.uia, "open_url",
                        lambda h, u, **k: {"success": True, "window_title": "YouTube", "foreground": True})
    # must NOT touch the bundled worker
    monkeypatch.setattr(rr.worker_service, "execute",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("bundled used!")))
    r = rr.execute("open_url", {"url": "https://www.youtube.com"})
    assert r["success"] is True and r["action"] == "open_url"


def test_existing_uia_raw_type_requires_browser_foreground(monkeypatch):
    _set_mode(monkeypatch, "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    monkeypatch.setattr(rr.uia, "focus", lambda handle: {"foreground": False})
    monkeypatch.setattr(
        rr.uia, "type_text",
        lambda text: (_ for _ in ()).throw(AssertionError("must not type without focus")))

    result = rr.execute("type", {"text": "lofi music"})

    assert result["success"] is False
    assert result["error_type"] == "browser_not_foreground"


def test_existing_uia_fill_is_bound_to_snapshot_field(monkeypatch):
    _set_mode(monkeypatch, "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    monkeypatch.setattr(rr.uia, "focus", lambda handle: {"foreground": True})
    monkeypatch.setattr(rr.uia, "verify_foreground", lambda handle: {"foreground": True})
    rr._OBS.clear()
    rr._OBS.update({
        "revision": 12,
        "fused_elements": [{
            "ref": "page:0:8", "source": "uia", "role": "edit",
            "label": "搜尋", "bounds": [280, 90, 850, 135],
        }],
    })
    calls = []
    monkeypatch.setattr(
        "app.browser.windows_uia_bridge.set_page_element_value",
        lambda handle, target, text: calls.append((handle, target["ref"], text)) or {
            "success": True, "verified": True, "actual_value": text,
        })

    result = rr.execute("act_by_ref", {
        "act": "fill", "target_ref": "page:0:8", "revision": 12, "text": "lofi music",
    })

    assert result["success"] is True
    assert result["verified"] is True
    assert calls == [("7", "page:0:8", "lofi music")]


def test_existing_uia_fill_never_types_when_target_is_missing(monkeypatch):
    _set_mode(monkeypatch, "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    rr._OBS.clear()
    rr._OBS.update({"revision": 4, "fused_elements": []})
    monkeypatch.setattr(
        rr.uia, "type_text",
        lambda text: (_ for _ in ()).throw(AssertionError("ambient typing is forbidden")))

    result = rr.execute("act_by_ref", {
        "act": "fill", "target_ref": "missing", "revision": 4, "text": "lofi music",
    })

    assert result["success"] is False
    assert result["error_type"] == "editable_target_not_found"


def _patch_no_uia_no_vision(monkeypatch):
    """UIA accessibility + Vision both unavailable (so we can test CDP / honest)."""
    import app.browser.browser_accessibility_reader as acc
    import app.browser.page_visual_observer as pvo
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    monkeypatch.setattr(acc, "read_page", lambda h: {"available": False, "reason": "x"})
    monkeypatch.setattr(pvo, "observe", lambda goal="", handle="": {"available": False, "reason": "no_api_key",
                                                         "clickable_targets": []})


def test_existing_uia_dom_action_without_cdp_stops_honestly(monkeypatch):
    # A generic DOM op with no UIA, no Vision, no CDP, extension off -> honest stop,
    # never bundled, never "load extension / you click it".
    _set_mode(monkeypatch, "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_cdp_available", lambda: False)
    monkeypatch.setattr(rr, "_use_extension", lambda: False)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    monkeypatch.setattr(rr.worker_service, "execute",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("bundled used!")))
    r = rr.execute("inspect_form", {})
    assert r["success"] is False and r["error_type"] == "needs_richer_page_access"
    assert "擴充套件" not in r["error_message"] and "自己點" not in r["error_message"]


def test_existing_uia_snapshot_uses_uia_then_vision(monkeypatch):
    _set_mode(monkeypatch, "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_cdp_available", lambda: False)
    monkeypatch.setattr(rr, "_active_task_id", lambda: "t1")
    _patch_no_uia_no_vision(monkeypatch)
    # now make Vision available -> snapshot uses Vision (not bundled)
    import app.browser.page_visual_observer as pvo
    monkeypatch.setattr(pvo, "observe", lambda goal="", handle="": {"available": True, "page_type": "youtube_search_results",
                        "clickable_targets": [{"id": "v1"}], "player_state": {}, "capture": {}})
    monkeypatch.setattr(rr.worker_service, "execute",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("bundled used!")))
    r = rr.execute("snapshot", {"goal": "play"})
    assert r["success"] is True and r["source"] == "vision" and r["clickable_targets"][0]["id"] == "v1"


def test_existing_uia_uses_uia_accessibility_first(monkeypatch):
    _set_mode(monkeypatch, "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_active_task_id", lambda: "t1")
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    import app.browser.browser_accessibility_reader as acc
    monkeypatch.setattr(acc, "read_page", lambda h: {"available": True, "revision": 5,
                        "groups": {"forms": [{"ref": "uia:0"}]}, "relevant_elements_count": 1})
    r = rr.execute("snapshot", {})
    assert r["success"] and r["source"] == "uia" and r["groups"]["forms"][0]["ref"] == "uia:0"


def test_snapshot_uses_single_perception_hub(monkeypatch):
    _set_mode(monkeypatch, "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    calls = []
    monkeypatch.setattr("app.browser.perception_hub.observe",
                        lambda handle, **kwargs: calls.append((handle, kwargs)) or {
                            "available": True, "preferred_action_source": "uia",
                            "perception_sources": ["uia"], "perception_confidence": 0.91,
                            "perception_decision": "ready", "goal_coverage": 1.0,
                            "perception_conflicts": [], "needs_fallback": False,
                            "dom_candidates_count": 0, "uia_candidates_count": 1,
                            "vision_candidates_count": 0,
                            "_layers": {"uia": {"available": True, "revision": 11,
                                "groups": {"forms": [{"ref": "uia:1"}]},
                                "elements": [], "relevant_elements_count": 1},
                                "vision": {"available": False}}})

    result = rr.execute("snapshot", {"goal": "填寫表單"})

    assert len(calls) == 1
    assert calls[0] == ("7", {"goal": "填寫表單", "include_internal": True, "want_vision": True})
    assert result["source"] == "uia" and result["perception_confidence"] == 0.91


def test_sparse_uia_browser_chrome_falls_through_to_vision(monkeypatch):
    _set_mode(monkeypatch, "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_active_task_id", lambda: "t_sparse")
    monkeypatch.setattr(rr, "_cdp_available", lambda: False)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    import app.browser.browser_accessibility_reader as acc
    import app.browser.page_visual_observer as pvo
    monkeypatch.setattr(acc, "read_page", lambda h: {"available": True, "revision": 8,
                        "groups": {"primary_actions": [
                            {"ref": "x", "role": "button", "name": "關閉"},
                            {"ref": "y", "role": "button", "name": "更多"}]},
                        "elements": [], "relevant_elements_count": 2})
    monkeypatch.setattr(pvo, "observe", lambda goal="", handle="": {"available": True,
                        "page_type": "facebook_feed",
                        "clickable_targets": [{"id": "v-compose", "label": "在想些什麼？",
                                               "role": "button", "confidence": 0.9,
                                               "bounds": [100, 100, 400, 160]}],
                        "player_state": {}, "capture": {}})

    r = rr.execute("snapshot", {"goal": "open composer"})

    assert r["success"] is True
    assert r["source"] == "vision"
    assert r["clickable_targets"][0]["id"] == "v-compose"


def test_existing_uia_dom_action_uses_cdp_when_available(monkeypatch):
    _set_mode(monkeypatch, "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_cdp_available", lambda: True)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    monkeypatch.setattr(rr.worker_service, "execute", lambda a, p=None, t=30.0: {"success": True, "via": "cdp"})
    # inspect_form has no accessibility path of its own (get_options does, since 2026-10-21)
    r = rr.execute("inspect_form", {})
    assert r["success"] and r.get("via") == "cdp"


def test_existing_uia_no_normal_browser_does_not_fall_back_to_bundled(monkeypatch):
    _set_mode(monkeypatch, "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": False, "reason": "none"})
    monkeypatch.setattr(rr.worker_service, "execute",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("bundled used!")))
    r = rr.execute("open_url", {"url": "https://x"})
    assert r["success"] is False
    assert r["error_type"] == "normal_browser_takeover_unavailable"


def test_accessibility_click_is_blocked_when_candidate_confidence_is_low(monkeypatch):
    clicks = []
    rr._CANDIDATES.update(by_id={"wc1": {}}, confidence=0.31,
                          needs_clarification=True, query="play music", source="uia")
    monkeypatch.setattr("app.desktop.input_controller.click_screen",
                        lambda x, y, expect_window=None: clicks.append((x, y)) or {"success": True})

    result = rr._click_accessibility_candidate(
        "7", {"candidate_id": "wc1", "score": 0.31, "clickable_point": [10, 20]},
        {"goal": "play music"})

    assert result["success"] is False
    assert result["error_type"] == "perception_gate_blocked"
    assert result["needs_new_snapshot"] is True
    assert clicks == []


def test_accessibility_click_runs_after_confidence_gate(monkeypatch):
    titles = iter(["Before", "After"])
    clicks = []
    rr._CANDIDATES.update(by_id={"wc1": {}}, confidence=0.9,
                          needs_clarification=False, query="play music", source="uia")
    monkeypatch.setattr(rr.time, "sleep", lambda _: None)
    monkeypatch.setattr(rr.uia, "focus", lambda handle: {"success": True})
    monkeypatch.setattr(rr.uia, "verify_foreground",
                        lambda handle: {"window_title": next(titles)})
    monkeypatch.setattr("app.desktop.input_controller.click_screen",
                        lambda x, y, expect_window=None: clicks.append((x, y)) or {"success": True})
    monkeypatch.setattr("app.browser.windows_uia_bridge.what_is_on_top", lambda *a, **k: {"state": "clear"})

    result = rr._click_accessibility_candidate(
        "7", {"candidate_id": "wc1", "score": 0.9, "clickable_point": [10, 20],
              "name": "播放", "bounds": [0, 10, 20, 30]},
        {"goal": "play music"})

    assert result["success"] is True
    # The title changed, but nothing named what success looks like: a changed screen is not a
    # verified success (G7, 2026-11-30).
    assert result["page_changed"] is True and result["verified"] is False
    assert clicks == [(10, 20)]


def test_visual_click_is_blocked_before_coordinate_execution(monkeypatch):
    clicked = []
    rr._OBS.clear()
    rr._OBS.update({
        "available": True, "targets": [{"id": "v1", "label": "Send",
                                           "bounds": [0, 0, 20, 20]}],
        "fused_elements": [{"ref": "v1", "source": "vision", "label": "Send",
                             "bounds": [0, 0, 20, 20], "perception_confidence": 0.4,
                             "goal_match": 0.9}],
        "perception_confidence": 0.4, "perception_decision": "retry",
        "perception_conflicts": [], "preferred_action_source": "vision",
        "source_scores": {"vision": 0.4}, "observation_goal": "Send",
    })
    monkeypatch.setattr("app.browser.visual_action_executor.click_target",
                        lambda *a, **k: clicked.append(True) or {"success": True})

    result = rr._click_target("7", {"target_id": "v1", "goal": "Send"})

    assert result["success"] is False
    assert result["error_type"] == "perception_gate_blocked"
    assert clicked == []


def test_candidate_click_rejects_missing_or_stale_revision(monkeypatch):
    rr._CANDIDATES.update(revision=12, by_id={"wc1": {
        "candidate_id": "wc1", "score": 0.9, "clickable_point": [10, 20]}},
        ranked=[], confidence=0.9, needs_clarification=False, query="play music",
        source="uia")

    missing = rr._click_target("7", {"candidate_id": "wc1", "goal": "play music"})
    stale = rr._click_target(
        "7", {"candidate_id": "wc1", "goal": "play music", "revision": 11})

    assert missing["error_type"] == "missing_candidate_revision"
    assert stale["error_type"] == "stale_candidate_revision"
    assert missing["needs_new_snapshot"] is True
    assert stale["needs_new_snapshot"] is True


def test_a_control_named_from_the_read_is_not_held_to_the_pages_overall_score():
    """Installed log, 2026-11-15 14:11: Facebook's 「建立粉絲專頁」 form - three clicks on
    named controls of the page read refused 「not reliable enough」, a fresh read between."""
    from app.browser import action_confidence_gate as gate

    page = {"available": True, "perception_confidence": 0.55, "perception_decision": "cautious",
            "perception_conflicts": [], "preferred_action_source": "uia"}
    button = {"ref": "page:0:12", "name": "下一步", "perception_confidence": 0.84, "goal_match": 0.0}
    assert not gate.evaluate(page, button, goal="建立粉絲專頁")["allowed"]
    assert gate.evaluate(page, button, goal="建立粉絲專頁", chosen_from_read=True)["allowed"]
    assert not gate.evaluate(page, dict(button, visible=False), chosen_from_read=True)["allowed"]
    conflict = dict(page, perception_conflicts=[{"refs": ["page:0:12", "v3"]}])
    assert not gate.evaluate(conflict, button, chosen_from_read=True)["allowed"]


def test_of_several_tabs_the_one_in_front_or_the_one_xiaoyan_opened_is_meant(monkeypatch):
    from app.browser import existing_browser_executor as ebx

    tabs = [{"title": "Facebook"}, {"title": "建立粉絲專頁 | Facebook", "selected": True}, {"title": "(3) Facebook"}]
    assert rr._the_tab_meant(tabs)["title"] == "建立粉絲專頁 | Facebook"
    monkeypatch.setattr(ebx, "_OPENED_BY_US", {"facebook.com": (0.0, "(3) Facebook")})
    assert rr._the_tab_meant([dict(t, selected=False) for t in tabs])["title"] == "(3) Facebook"
    monkeypatch.setattr(ebx, "_OPENED_BY_US", {})
    assert rr._the_tab_meant([dict(t, selected=False) for t in tabs]) is None
