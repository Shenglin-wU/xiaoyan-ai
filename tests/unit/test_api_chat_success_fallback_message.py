"""本輪 §一/§八: handle_chat end-to-end (no real browser) — a YouTube task that
SUCCEEDS via the local fallback must reply with ONLY the result. The user must never
see "AI 大腦連線不穩 / 本機能力 / fallback" in the main reply (those go to the trace).
"""

from __future__ import annotations

_PLAY_OK = {"result": "success", "intent": "play_media", "search_count": 1,
            "candidate_count": 9, "click_method": "uia_invoke",
            "verification_evidence": ["window_title_changed", "sustained_frame_motion"]}

_LEAK = ("連線不穩", "連線異常", "本機能力", "fallback", "AI 大腦", "無法連線")


def test_success_reply_has_no_fallback_text(monkeypatch):
    from app.agent import router
    monkeypatch.setattr(router, "select_provider", lambda: (None, "no_api_key"))
    monkeypatch.setattr("app.browser.media_entry.play", lambda q, **k: dict(_PLAY_OK))
    monkeypatch.setattr("app.agent.skills.youtube_play.run", lambda *a, **k: None)   # the fallback's reply
    res = router.handle_chat("我想看 2026 音樂", "t_succ_msg")
    main = (res.get("display_text", "") or "") + " " + (res.get("friendly_message", "") or "")
    for bad in _LEAK:
        assert bad not in main, f"success reply leaked fallback text: {bad}\n{main}"
    assert "好" in main
    # the fallback flag is still recorded for the trace / 查看執行過程, just not shown.
    assert res["context_update"].get("fallback_used") is True


def test_partial_reply_is_honest(monkeypatch):
    from app.agent import router
    monkeypatch.setattr(router, "select_provider", lambda: (None, "no_api_key"))
    partial = dict(_PLAY_OK); partial["result"] = "partial"
    partial["verification_evidence"] = []
    monkeypatch.setattr("app.browser.media_entry.play", lambda q, **k: partial)
    # The YouTube route owns this sentence now and searched YouTube and opened a real
    # video in the test browser on the owner's screen (2026-10-29): declined here so
    # the degraded reply is what is measured.
    monkeypatch.setattr("app.agent.skills.youtube_play.run", lambda *a, **k: None)
    monkeypatch.setattr(router, "_playing_now", lambda envelope=None: False)
    res = router.handle_chat("我想看 2026 音樂", "t_part_msg")
    main = (res.get("display_text", "") or "") + " " + (res.get("friendly_message", "") or "")
    assert "好了，已經幫你播放" not in main  # never a fake success
