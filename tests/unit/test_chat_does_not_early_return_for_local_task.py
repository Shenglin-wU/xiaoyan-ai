"""賈維斯化前端接線 §三: /api/chat must NOT early-return 'AI unavailable' for a
low-risk LOCAL task; it routes to deterministic local fallback. High-risk stops."""

from __future__ import annotations


def test_degraded_handle_play_media_is_local_fallback(monkeypatch):
    from app.agent import router

    monkeypatch.setattr("app.browser.media_entry.play",
                        lambda q, **k: {"result": "success", "search_count": 1,
                                        "candidate_count": 9, "click_method": "uia_invoke",
                                        "verification_evidence": ["window_title_changed"]})
    env = router._degraded_handle("幫我播放 YouTube 抖音音樂", "c1", brain_reason="provider_error")
    assert env is not None
    assert env["meta"]["reason"] == "ai_offline_local_fallback"
    assert env["status"] == "已完成"
    assert env["context_update"]["fallback_used"] is True
    assert "無法連線" not in env["friendly_message"]
    assert "你可以自己" not in env["friendly_message"]


def test_degraded_handle_high_risk_stops():
    from app.agent import router
    env = router._degraded_handle("幫我刪除這個資料夾", "c1", brain_reason="provider_error")
    assert env is not None and env["meta"]["reason"] == "ai_offline_stop_confirm"
    assert env["status"] in ("等待確認", "部分完成")
    # external publish too
    env2 = router._degraded_handle("幫我在 FB 發布這篇", "c1", brain_reason="provider_error")
    assert env2["meta"]["reason"] == "ai_offline_stop_confirm"


def test_degraded_handle_semantic_returns_none_or_stops():
    from app.agent import router
    # a semantic task with no local template -> stop_confirm (honest), never play
    env = router._degraded_handle("幫我分析這份合約的法律風險", "c1", brain_reason="provider_error")
    assert env is None or env["meta"]["reason"] == "ai_offline_stop_confirm"


def test_is_provider_failure_detects_provider_error():
    from app.agent import router
    assert router._is_provider_failure({"meta": {"reason": "provider_error"}}) is True
    assert router._is_provider_failure({"meta": {"reason": "no_api_key"}}) is True
    assert router._is_provider_failure({"meta": {"reason": "contextual_resolution"}}) is False
    assert router._is_provider_failure({"status": "已完成", "meta": {}}) is False
