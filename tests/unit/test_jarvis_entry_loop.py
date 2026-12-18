"""賈維斯化 §三/§四: full media entry produces search_count=1 and a TaskContext;
deterministic planner contract; router degraded gate routes a low-risk media task to
the local fallback and stops high-risk ones."""

from __future__ import annotations


def test_deterministic_plan_for_media():
    from app.agent import planner_contract as pc
    p = pc.deterministic_plan("幫我打開 YouTube 播放一首搖滾樂")
    assert p is not None and p.goal == "play_any_media" and p.site == "youtube"
    assert p.query and p.verify == "media_playing"
    assert pc.extract_media_query("播放一首搖滾樂") == "搖滾樂"


def test_media_entry_search_count_is_one(monkeypatch):
    from app.browser import local_controller, media_entry, tab_manager
    from app.browser import runtime_router as rr

    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "123"})
    opened = {"n": 0}
    # media now opens/reuses via tab_manager (gateway-routed); count the single search.
    monkeypatch.setattr(tab_manager, "open_or_reuse",
                        lambda **k: (opened.__setitem__("n", opened["n"] + 1) or
                                     {"success": True, "created_new_tab": True,
                                      "reused_existing_tab": False}))
    monkeypatch.setattr(local_controller, "run",
                        lambda **k: {"success": True, "stage": "completed", "candidate_id": "wc1",
                                     "click_method": "uia_invoke",
                                     "record": {"candidate_count": 12, "local_action_count": 1,
                                                "perception_backend": "msaa",
                                                "verification_evidence": ["window_title_changed",
                                                                          "sustained_frame_motion"]}})
    monkeypatch.setattr(media_entry.time, "sleep", lambda *_: None)
    tc = media_entry.play("搖滾樂")
    assert tc["search_count"] == 1          # exactly ONE search (full entry, not pre-staged)
    assert tc["tabs_created"] == 1
    assert tc["candidate_count"] == 12
    assert tc["click_method"] == "uia_invoke"
    assert tc["result"] == "success"
    assert "window_title_changed" in tc["verification_evidence"]
    assert opened["n"] == 1                  # searched once


def test_router_degraded_gate_low_risk(monkeypatch):
    from app.agent import router
    from app.browser import media_entry

    monkeypatch.setattr(media_entry, "play",
                        lambda q, **k: {"result": "success", "search_count": 1, "candidate_count": 9,
                                        "click_method": "uia_invoke", "verification_evidence": ["x"]})
    env = router._degraded_handle("幫我打開 YouTube 播放一首搖滾樂", "c1")
    assert env is not None and env["meta"]["reason"] == "ai_offline_local_fallback"
    assert env["context_update"]["fallback_used"] is True


def test_router_degraded_gate_high_risk_stops():
    from app.agent import router
    env = router._degraded_handle("幫我在 FB 發布這篇", "c1")
    assert env is not None and env["meta"]["reason"] == "ai_offline_stop_confirm"
    assert env["status"] in ("等待確認", "部分完成")
