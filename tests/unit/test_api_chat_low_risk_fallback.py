"""賈維斯化前端接線 §三/§四: handle_chat end-to-end (no real browser): provider
failure on a low-risk task -> local fallback completes; high-risk -> stop; the loop
raising a provider error -> post-loop fallback (not a dead-end).

Note: an explicit 「播 X」command now routes to the youtube_play skill (URL-based,
before the brain gate), so these degraded-fallback tests deliberately use a
CONVERSATIONAL play phrasing (「我想看 YouTube…」). youtube_play claims that phrasing too
since its 2026-10 widening, so these tests decline it explicitly - keeping the degraded
fallback mechanism under test - and test_no_key_youtube_route_plays_without_the_network
covers the route that really answers it now."""

from __future__ import annotations

_PLAY = {"result": "success", "search_count": 1, "candidate_count": 11,
         "click_method": "uia_invoke", "active_backend": "msaa",
         "verification_evidence": ["window_title_changed", "sustained_frame_motion"]}


def test_no_provider_low_risk_falls_back(monkeypatch):
    from app.agent import router
    monkeypatch.setattr(router, "select_provider", lambda: (None, "no_api_key"))
    # The YouTube route now owns this phrasing (and searched YouTube for real from a unit
    # test); declined here so the degraded fallback is what is measured.
    monkeypatch.setattr("app.agent.skills.youtube_play.run", lambda *a, **k: None)
    monkeypatch.setattr("app.browser.media_entry.play", lambda q, **k: dict(_PLAY))
    res = router.handle_chat("我想看 YouTube 抖音音樂", "t_low1")
    blob = (res.get("display_text", "") or "") + (res.get("friendly_message", "") or "")
    assert "無法連線" not in blob and "你可以自己" not in blob
    assert res["context_update"].get("fallback_used") is True
    tc = res["context_update"].get("task_context") or {}
    assert tc.get("search_count") == 1 and tc.get("candidate_count", 0) > 0


def test_no_provider_high_risk_stops(monkeypatch):
    from app.agent import router
    monkeypatch.setattr(router, "select_provider", lambda: (None, "no_api_key"))
    called = {"play": False}
    monkeypatch.setattr("app.browser.media_entry.play",
                        lambda q, **k: called.__setitem__("play", True) or dict(_PLAY))
    res = router.handle_chat("幫我刪除這個資料夾的所有檔案", "t_high1")
    assert called["play"] is False                       # never runs a media action
    assert res["meta"].get("reason") == "ai_offline_stop_confirm"


def test_loop_provider_error_post_loop_fallback(monkeypatch):
    from app.agent import router

    class _P:
        name = "claude"
        def build_initial_messages(self, *a, **k): return []
    monkeypatch.setattr(router, "select_provider", lambda: (_P(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)

    def _boom(*a, **k):
        raise RuntimeError("TLS boom in loop")
    monkeypatch.setattr(router.loop, "run_tool_loop", _boom)
    # The YouTube route now owns this phrasing (and searched YouTube for real from a unit
    # test); declined here so the degraded fallback is what is measured.
    monkeypatch.setattr("app.agent.skills.youtube_play.run", lambda *a, **k: None)
    monkeypatch.setattr("app.browser.media_entry.play", lambda q, **k: dict(_PLAY))
    res = router.handle_chat("我想看 YouTube 抖音音樂", "t_post1")
    blob = (res.get("display_text", "") or "") + (res.get("friendly_message", "") or "")
    assert "無法連線" not in blob
    assert res["context_update"].get("fallback_used") is True


def test_no_key_youtube_route_plays_without_the_network(monkeypatch):
    """With no AI key, 「我想看 YouTube 抖音音樂」 is played by the YouTube route itself (no
    brain needed): one search, the chosen video opened, an honest short reply."""
    from app.agent import router
    from app.browser import youtube_search
    from app.tools.results import ToolResult

    monkeypatch.setattr(router, "select_provider", lambda: (None, "no_api_key"))
    searched, opened = [], []
    monkeypatch.setattr(youtube_search, "fetch_results", lambda q, **k: searched.append(q) or [
        {"video_id": "abc123def45", "title": "抖音熱門音樂 2026", "channel": "music", "views": 900000}])
    monkeypatch.setattr(youtube_search, "pick_best", lambda cands, **k: "abc123def45")

    def _nav(name, args, **k):
        opened.append(args.get("url"))
        return ToolResult(success=True, executed=True, verified=True, summary="opened",
                          verification_evidence=["url_changed"])
    monkeypatch.setattr("app.agent.executor.run_tool", _nav)
    # The reply's 「is it playing?」 look reads the browser's tab strip; tests use the
    # bundled browser, which opened on the owner's screen (2026-10-29).
    monkeypatch.setattr("app.agent.media_control.tab_playing_titled", lambda title, **k: True)
    res = router.handle_chat("我想看 YouTube 抖音音樂", "t_low_yt")
    blob = (res.get("display_text", "") or "") + (res.get("friendly_message", "") or "")
    assert searched and opened and "abc123def45" in opened[0]
    assert "無法連線" not in blob and "你可以自己" not in blob
    tc = res["context_update"].get("task_context") or {}
    assert tc.get("search_count") == 1 and tc.get("candidate_count") == 1
