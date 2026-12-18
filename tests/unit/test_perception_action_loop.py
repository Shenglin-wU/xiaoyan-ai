"""§4/§12/§16: perception + action halves of the local loop."""

from __future__ import annotations

from app.browser import action_loop, perception_loop


def test_classify_page_state(monkeypatch):
    assert perception_loop.classify_page_state(
        {"available": True, "count": 3}) == "results_visible"
    assert perception_loop.classify_page_state(
        {"available": False, "count": 0, "page_state": "query_submitted"}) == "query_submitted"


def test_choose_candidate_skips_ads_shorts_rejected():
    cands = [
        {"candidate_id": "a", "name": "廣告", "is_ad": True, "clickable_point": [1, 1]},
        {"candidate_id": "b", "name": "Shorts", "is_shorts": True, "clickable_point": [2, 2]},
        {"candidate_id": "c", "name": "已試過", "clickable_point": [3, 3]},
        {"candidate_id": "d", "name": "好影片", "clickable_point": [4, 4]},
    ]
    chosen = action_loop.choose_candidate(cands, rejected={"c"})
    assert chosen["candidate_id"] == "d"


def test_act_prefers_accessibility_invoke(monkeypatch):
    from app.browser.accessibility_backends import uia_backend

    monkeypatch.setattr(uia_backend, "available", lambda: True)
    monkeypatch.setattr(uia_backend, "invoke",
                        lambda h, *, name, bounds=None: {"success": True, "method": "uia_invoke"})
    out = action_loop.act("123", {"candidate_id": "d", "name": "好影片", "source": "uia",
                                  "clickable_point": [4, 4]})
    assert out["clicked"] is True and out["method"] == "uia_invoke"


def test_act_falls_back_to_bounds_click(monkeypatch):
    from app.browser import existing_browser_executor as exec_uia
    from app.browser.accessibility_backends import uia_backend
    from app.desktop import input_controller

    monkeypatch.setattr(uia_backend, "available", lambda: True)
    monkeypatch.setattr(uia_backend, "invoke",
                        lambda h, *, name, bounds=None: {"success": False, "reason": "x"})
    monkeypatch.setattr(exec_uia, "focus", lambda h, **k: {"foreground": True})
    clicked = {}
    monkeypatch.setattr(input_controller, "click_screen",
                        lambda x, y, **k: clicked.update(x=x, y=y) or {"success": True})
    out = action_loop.act("123", {"candidate_id": "v1", "name": "畫面候選", "source": "visual",
                                  "clickable_point": [50, 60]})
    assert out["method"] == "bounds_click" and clicked == {"x": 50, "y": 60}


def test_verify_combines_play_and_page(monkeypatch):
    from app.browser import action_verifier

    monkeypatch.setattr(action_verifier, "verify_playback",
                        lambda: {"verified": True, "evidence": ["audio_session_active", "frame_changed"]})
    monkeypatch.setattr(action_verifier, "verify_page_changed",
                        lambda h, b: {"changed": True, "after": "watch", "evidence": ["window_title_changed"]})
    v = action_loop.verify("123", "before")
    assert v["verified"] is True and "window_title_changed" in v["evidence"]
