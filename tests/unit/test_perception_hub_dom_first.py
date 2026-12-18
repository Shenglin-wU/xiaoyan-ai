"""通用 Agent 核心 §二: perception is DOM/CDP → UIA → Vision, and reports per-layer
candidate counts so the trace shows which layer failed."""

from __future__ import annotations

from app.browser import perception_hub as ph


def test_dom_first_when_available(monkeypatch):
    monkeypatch.setattr("app.browser.dom_reader.read",
                        lambda h, goal="": {"available": True, "elements": [
                            {"ref": "d1", "role": "combobox", "label": "縣市",
                             "clickable_point": [1, 1], "source": "dom"}]})
    obs = ph.observe("H", want_vision=False)
    assert obs["source"] == "dom"
    assert obs["dom_candidates_count"] == 1
    assert obs["perception_sources"] == ["dom"]


def test_dom_and_uia_are_merged_for_semantics_plus_screen_point(monkeypatch):
    monkeypatch.setattr("app.browser.dom_reader.read",
                        lambda h, goal="": {"available": True, "url": "https://www.facebook.com/",
                                            "title": "Facebook", "elements": [
                            {"ref": "d1", "role": "button", "label": "在想些什麼？",
                             "clickable_point": None, "source": "dom"}]})
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": True, "elements": [
                            {"ref": "u1", "role": "button", "name": "在想些什麼？",
                             "bounds": [100, 200, 400, 240], "clickable_point": [250, 220]}]})
    obs = ph.observe("H", want_vision=False)
    assert obs["source"] == "dom"
    assert obs["perception_sources"] == ["dom", "uia"]
    assert obs["dom_candidates_count"] == 1
    assert obs["uia_candidates_count"] == 1
    assert any(e["source"] == "dom" and e["label"] == "在想些什麼？" for e in obs["elements"])
    assert any(e["source"] == "uia" and e["clickable_point"] == [250, 220]
               for e in obs["elements"])


def test_vision_supplements_dom_when_no_screen_point(monkeypatch):
    monkeypatch.setattr("app.browser.dom_reader.read",
                        lambda h, goal="": {"available": True, "elements": [
                            {"ref": "d1", "role": "button", "label": "建立貼文",
                             "clickable_point": None, "source": "dom"}]})
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": False})
    monkeypatch.setattr("app.browser.page_visual_observer.observe",
                        lambda goal, handle="": {"available": True, "capture": {},
                                      "clickable_targets": [
                                          {"id": "v1", "label": "建立貼文",
                                           "bounds": [10, 10, 30, 30], "point": [20, 20]}]})
    obs = ph.observe("H")
    assert obs["source"] == "dom"
    assert obs["perception_sources"] == ["dom", "vision"]
    assert obs["vision_used"] is True
    assert any(e["source"] == "vision" and e["clickable_point"] == [20, 20]
               for e in obs["elements"])


def test_wrong_cdp_page_is_ignored_when_visible_tab_is_different(monkeypatch):
    monkeypatch.setattr("app.browser.tab_strip_reader.read_tabs",
                        lambda h: {"available": True, "tabs": [
                            {"title": "Facebook - Google Chrome", "selected": True,
                             "probable_domain": "facebook.com"}]})
    monkeypatch.setattr("app.browser.dom_reader.read",
                        lambda h, goal="": {"available": True,
                                            "url": "https://page.line.me/foo",
                                            "title": "LINE", "elements": [
                            {"ref": "d1", "role": "button", "label": "LINE",
                             "clickable_point": [1, 1], "source": "dom"}]})
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": True, "elements": [
                            {"ref": "u1", "role": "button", "name": "在想些什麼？",
                             "bounds": [100, 200, 400, 240], "clickable_point": [250, 220]}]})
    obs = ph.observe("H", want_vision=False)
    assert obs["source"] == "uia"
    assert obs["dom_candidates_count"] == 0
    assert obs["dom_reason"] == "dom_page_not_foreground"
    assert obs["active_probable_domain"] == "facebook.com"
    assert obs["url"] == ""
    assert obs["elements"][0]["label"] == "在想些什麼？"


def test_falls_to_uia_when_dom_unavailable(monkeypatch):
    monkeypatch.setattr("app.browser.dom_reader.read",
                        lambda h, goal="": {"available": False, "elements": [], "reason": "no_cdp"})
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": True, "elements": [
                            {"ref": "u1", "role": "button", "name": "查詢",
                             "bounds": [0, 0, 5, 5], "clickable_point": [2, 2]}]})
    obs = ph.observe("H", want_vision=False)
    assert obs["source"] == "uia"
    assert obs["dom_candidates_count"] == 0 and obs["dom_reason"] == "no_cdp"
    assert obs["uia_candidates_count"] == 1


def test_all_layers_empty_reports_counts(monkeypatch):
    monkeypatch.setattr("app.browser.dom_reader.read",
                        lambda h, goal="": {"available": False, "elements": [], "reason": "no_cdp"})
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": False})
    monkeypatch.setattr("app.browser.page_visual_observer.observe",
                        lambda goal, handle="": {"available": False, "reason": "no_api_key"})
    obs = ph.observe("H")
    assert obs["available"] is False
    assert obs["dom_candidates_count"] == 0
    assert obs["uia_candidates_count"] == 0
    assert obs["vision_candidates_count"] == 0


def test_matching_semantics_across_sources_raise_confidence(monkeypatch):
    monkeypatch.setattr("app.browser.dom_reader.read",
                        lambda h, goal="": {"available": True, "elements": [
                            {"ref": "d1", "role": "button", "label": "送出",
                             "coordinate_space": "viewport", "source": "dom"}]})
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": True, "elements": [
                            {"ref": "u1", "role": "button", "name": "送出",
                             "bounds": [10, 10, 50, 30], "clickable_point": [30, 20]}]})

    obs = ph.observe("H", goal="送出", want_vision=False)

    assert obs["perception_decision"] == "ready"
    assert obs["perception_confidence"] >= 0.9
    assert obs["preferred_action_source"] == "uia"
    assert all(e["supporting_sources"] for e in obs["elements"])


def test_low_goal_coverage_requests_visual_fallback(monkeypatch):
    monkeypatch.setattr("app.browser.dom_reader.read",
                        lambda h, goal="": {"available": False, "elements": [],
                                            "reason": "no_cdp"})
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": True, "elements": [
                            {"ref": "u1", "role": "textbox", "name": "搜尋",
                             "bounds": [0, 0, 80, 20], "clickable_point": [40, 10]}]})
    seen = {"goal": ""}
    monkeypatch.setattr("app.browser.page_visual_observer.observe",
                        lambda goal, handle="": seen.update(goal=goal) or {
                            "available": False, "reason": "no_api_key"})

    obs = ph.observe("H", goal="建立報表")

    assert seen["goal"] == "建立報表"
    assert obs["goal_coverage"] < 0.25
    assert obs["needs_fallback"] is True
    assert obs["vision_reason"] == "no_api_key"


def test_different_coordinate_spaces_do_not_create_false_conflict(monkeypatch):
    monkeypatch.setattr("app.browser.dom_reader.read",
                        lambda h, goal="": {"available": True, "elements": [
                            {"ref": "d1", "role": "button", "label": "儲存",
                             "bounds": [0, 0, 100, 40], "coordinate_space": "viewport",
                             "source": "dom"}]})
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": True, "elements": [
                            {"ref": "u1", "role": "textbox", "name": "刪除",
                             "bounds": [0, 0, 100, 40], "clickable_point": [50, 20]}]})

    obs = ph.observe("H", want_vision=False)

    assert obs["perception_conflicts"] == []


def test_offscreen_uia_target_does_not_suppress_visual_fallback(monkeypatch):
    monkeypatch.setattr("app.browser.dom_reader.read",
                        lambda h, goal="": {"available": False, "elements": [],
                                            "reason": "no_cdp"})
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": True, "elements": [
                            {"ref": "u1", "role": "button", "name": "送出",
                             "visible": False, "bounds": [20, 4000, 120, 4040],
                             "clickable_point": [70, 4020]}]})
    monkeypatch.setattr("app.browser.page_visual_observer.observe",
                        lambda goal, handle="": {"available": True, "capture": {},
                                      "clickable_targets": [
                                          {"id": "v1", "label": "送出", "role": "button",
                                           "bounds": [20, 40, 120, 80], "point": [70, 60]}]})

    obs = ph.observe("H", goal="送出")

    assert obs["uia_candidates_count"] == 0
    assert obs["vision_used"] is True
    assert obs["preferred_action_source"] == "vision"
    assert all(element["source"] != "uia" for element in obs["elements"])


def test_disabled_uia_target_is_not_coordinate_actionable(monkeypatch):
    monkeypatch.setattr("app.browser.dom_reader.read",
                        lambda h, goal="": {"available": False, "elements": [],
                                            "reason": "no_cdp"})
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": True, "elements": [
                            {"ref": "u1", "role": "button", "name": "送出",
                             "visible": True, "enabled": False,
                             "bounds": [20, 40, 120, 80], "clickable_point": [70, 60]}]})

    obs = ph.observe("H", goal="送出", want_vision=False)

    assert obs["elements"][0]["enabled"] is False
    assert obs["elements"][0]["clickable_point"] is None
    assert obs["preferred_action_source"] == ""
