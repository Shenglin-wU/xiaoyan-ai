"""A provider that refused our request is not an outage.

One end-to-end run on this machine went wrong in three places at once. A tool schema
of ours was invalid for Gemini, so every turn came back HTTP 400. _run_loop_safely
called that provider_error -- the same word as a network outage -- so the post-loop
safety net handed the turn to the deterministic local fallback. The fallback picked
its play_media template because the sentence contained 影片 (it was asking how to
turn a video into a GIF), opened YouTube with an EMPTY search, and let the local
controller play a one-hour recommendation on an unattended machine. The reply said
「好了，音樂已經開始播放。」

Each layer is fixed on its own; this file pins the router's part.
"""

from __future__ import annotations

from app.agent import router


class _Http400(Exception):
    code = 400


class _HttpxStyle400(Exception):
    """httpx puts the status on .response, not on the exception."""

    class response:  # noqa: N801 - mimics httpx.HTTPStatusError.response
        status_code = 400


class _Http503(Exception):
    code = 503


def _raise(exc):
    def _fn():
        raise exc
    return _fn


def test_a_rejected_request_is_named_as_one_for_either_provider_style():
    for exc in (_Http400("INVALID_ARGUMENT"), _HttpxStyle400("400 Bad Request")):
        result = router._run_loop_safely(_raise(exc), "c-reject")
        assert result["meta"]["reason"] == "provider_rejected_request", exc


def test_an_unreachable_provider_is_still_an_outage():
    result = router._run_loop_safely(_raise(_Http503("unavailable")), "c-outage")
    # A busy provider is named as busy (2026-11-03), and is still an outage for the
    # fallback and failover rules.
    assert result["meta"]["reason"] == "overloaded"
    assert router._may_fall_back_locally(result) and router._is_provider_failure(result)


def test_a_rejection_still_counts_as_a_failure_so_failover_is_tried():
    """A shape one provider refuses, another may accept."""
    result = router._provider_failed("provider_rejected_request")
    assert router._is_provider_failure(result)


def test_only_an_unreachable_provider_may_hand_the_turn_to_local_fallback():
    assert router._may_fall_back_locally(router._provider_failed("provider_error"))
    assert router._may_fall_back_locally(router._provider_failed("rate_limited"))
    assert not router._may_fall_back_locally(
        router._provider_failed("provider_rejected_request")), (
        "a rejected request of ours must never become a keyword-guessed local action")


def test_the_user_is_told_whose_problem_it_is():
    message = router._provider_failed("provider_rejected_request")["friendly_message"]
    assert "小言這邊的問題" in message
    assert "沒有假裝完成" in message



# ── the fallback's own two faults ───────────────────────────────────────────────

def test_a_sentence_about_a_video_is_not_a_request_to_play_one():
    """影片 / 音樂 / 歌 are nouns. The play template needs a play verb."""
    from app.agent import degraded_mode

    gif = ("我有一支影片想轉成 GIF，電腦裡沒有剪輯軟體。幫我找一個免費的線上工具，"
           "告訴我用它要怎麼做。先不要上傳任何檔案。")
    assert degraded_mode.local_template_for(gif) == ""
    assert degraded_mode.local_template_for("影片太大怎麼辦") == ""
    assert degraded_mode.local_template_for("這首歌叫什麼") == ""


def test_asking_to_watch_or_listen_still_plays():
    """The conversational phrasings the fallback tests rely on are real play requests."""
    from app.agent import degraded_mode

    for text in ("我想看 YouTube 抖音音樂", "我想看 2026 音樂", "播放周杰倫", "放一首歌",
                 "幫我放音樂", "想聽輕音樂", "看一下 YouTube 直播", "play some jazz"):
        assert degraded_mode.local_template_for(text) == "play_media", text


def test_an_empty_search_is_never_played(monkeypatch):
    """It searched for nothing and played whatever the site put first."""
    import app.browser.runtime_router as rr
    from app.browser import media_entry

    touched = {"browser": False}

    def _no_browser(*a, **k):
        touched["browser"] = True
        return {"ok": False}

    monkeypatch.setattr(rr, "_ensure_normal_window", _no_browser)
    result = media_entry.play("   ", task_id="empty-query")
    assert result["result"] == "failed"
    assert result["why_stopped"] == "no_media_query"
    assert touched["browser"] is False, "it touched the browser before refusing"
