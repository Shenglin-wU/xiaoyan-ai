"""通用 Agent 核心 §一/§五: the Perception Hub unifies seeing — UIA first, Vision fallback,
one normalised candidate pool with a perception_sources trace."""

from __future__ import annotations

import pytest

from app.browser import perception_hub as ph


@pytest.fixture(autouse=True)
def _no_dom(monkeypatch):
    # these tests exercise the UIA/Vision layers; force DOM unavailable so a debug
    # Chrome that happens to be running doesn't change the result.
    monkeypatch.setattr("app.browser.dom_reader.read",
                        lambda h, goal="": {"available": False, "elements": [], "reason": "no_cdp"})


def test_uia_first(monkeypatch):
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": True, "elements": [
                            {"ref": "u1", "role": "button", "name": "在想什麼？",
                             "bounds": [0, 0, 10, 10], "clickable_point": [5, 5]}]})
    obs = ph.observe("H")
    assert obs["available"] and obs["source"] == "uia"
    assert obs["perception_sources"] == ["uia"]
    assert obs["elements"][0]["label"] == "在想什麼？"


def test_vision_fallback_when_uia_empty(monkeypatch):
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": False})
    monkeypatch.setattr("app.browser.page_visual_observer.observe",
                        lambda goal, handle="": {"available": True, "capture": {},
                                      "clickable_targets": [
                                          {"id": "v1", "label": "建立貼文",
                                           "bounds": [10, 10, 30, 30], "point": [20, 20]}]})
    obs = ph.observe("H", goal="建立貼文")
    assert obs["available"] and obs["source"] == "vision"
    assert obs["vision_used"] is True
    assert obs["elements"][0]["source"] == "vision"


def test_sparse_uia_falls_through_to_vision(monkeypatch):
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": True, "elements": [
                            {"ref": "u1", "role": "button", "name": "關閉",
                             "bounds": [0, 0, 10, 10], "clickable_point": [5, 5]},
                            {"ref": "u2", "role": "button", "name": "更多",
                             "bounds": [20, 0, 30, 10], "clickable_point": [25, 5]},
                        ]})
    monkeypatch.setattr("app.browser.page_visual_observer.observe",
                        lambda goal, handle="": {"available": True, "capture": {},
                                      "clickable_targets": [
                                          {"id": "v1", "label": "在想些什麼？",
                                           "role": "button",
                                           "bounds": [10, 10, 30, 30],
                                           "point": [20, 20]}]})
    obs = ph.observe("H", goal="open composer")
    assert obs["available"] and obs["source"] == "vision"
    assert "uia" not in obs["perception_sources"]
    assert obs["elements"][0]["source"] == "vision"


def test_nothing_seen_is_honest(monkeypatch):
    monkeypatch.setattr("app.browser.browser_accessibility_reader.read_page",
                        lambda h: {"available": False})
    monkeypatch.setattr("app.browser.page_visual_observer.observe",
                        lambda goal, handle="": {"available": False, "reason": "no_api_key"})
    obs = ph.observe("H")
    assert obs["available"] is False
    assert obs["vision_reason"] in ("no_api_key", "uia_missing_task_target")
