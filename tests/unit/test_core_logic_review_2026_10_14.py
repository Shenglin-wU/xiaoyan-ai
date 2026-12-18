"""The owner asked 「檢查底層邏輯是否有錯誤或是BUG、打結」 (2026-10-14). Each test is one
verified finding from that review."""

from __future__ import annotations

from app.agent import cancellation, executor, loop, operation_visibility_controller as ovc
from app.tools.results import ToolResult


def test_a_verified_publication_proves_the_steps_before_it():
    ctx = {"publish": {"publish_action_executed": True, "publication_evidence": ["post_url"]}}
    gate = loop._publish_gate(ctx, {"requested_actions": ["compose", "schedule", "verify_publication"],
                                    "publish_authorized": True})
    assert gate["goal_completed"], gate


def test_a_platforms_second_question_is_not_the_owner_saying_stop():
    cancellation.register("conv-2nd") if hasattr(cancellation, "register") else None
    ctx: dict = {}
    r = ToolResult(success=False, summary="", error_type="secondary_confirmation_needs_user")
    loop._track_publish(ctx, "conv-2nd", "browser_commit_action", r)
    assert not cancellation.is_cancelled("conv-2nd")
    gate = loop._publish_gate(ctx, {"requested_actions": ["publish"], "publish_authorized": True})
    assert gate["next_action"] == "request_confirmation", gate


def test_a_failure_the_turn_got_past_is_not_a_failed_turn():
    steps = [{"tool": "web_fetch", "success": False, "error_type": "source_unreachable"},
             {"tool": "web_fetch", "success": True},
             {"tool": "browser_click", "success": False, "error_type": "ambiguous_element"}]
    assert not loop._unrecovered_failure(steps)
    assert loop._unrecovered_failure([{"tool": "file_write", "success": False, "error_type": "denied"}])


def test_what_one_request_decided_does_not_decide_the_next(monkeypatch):
    executor._BULK_APPROVED.add("task-1")
    executor._MOVES_BY_TASK["task-1"] = 9
    monkeypatch.setattr("app.runtime.lifecycle.current_task", lambda: "conv-1")
    ovc.should_bring("conv-1", "chrome")
    loop._fresh_request_state("conv-1", {"task_id": "task-1"})
    assert "task-1" not in executor._BULK_APPROVED and "task-1" not in executor._MOVES_BY_TASK
    assert ovc.should_bring("conv-1", "chrome")["bring"]


def test_the_remembered_list_is_forgotten():
    import time

    from app.agent import router_state

    r = router_state._Recent(0.05)
    r["c"] = [{"title": "x"}]
    assert r.get("c")
    time.sleep(0.1)
    assert r.get("c") is None and "c" not in r


def test_a_bare_post_is_not_a_file_upload():
    from app.agent import publish_intent

    assert not publish_intent.asks_to_upload("幫我寫一篇咖啡店貼文直接發到 Facebook")
    assert publish_intent.asks_to_upload("把剛剛那支影片上傳到 YouTube")
    assert publish_intent.asks_to_upload("把這張照片發到IG")


def test_a_short_yes_widens_and_a_sentence_does_not():
    from app.agent import time_scope

    assert time_scope.is_widen_yes("好") and time_scope.is_widen_yes("找近期的")
    assert not time_scope.is_widen_yes("好想睡覺喔")
    assert not time_scope.is_widen_yes("幫我寫一封信給老師說我明天要請假")


def test_watching_news_on_youtube_is_not_a_social_post():
    """Owner, 2026-10-15: 「幫我打開 youtube 我要看最新房地產新聞」 was typed social_post
    (research words + a platform), whose wall forbids media - the playback check was
    refused and the turn wandered into other videos and another tab."""
    from app.agent import target_resolver

    assert target_resolver.resolve("幫我打開 youtube 我要看最新房地產新聞")["task_type"] == "play_media"
    assert target_resolver.resolve("幫我寫一篇臉書貼文")["task_type"] == "social_post"


def test_a_visible_player_is_not_evidence_of_playing():
    from app.browser import browser_action_verifier as bav

    # A paused player on screen + the owner's music in another tab.
    assert not bav.verify_media_playing({"player_visible": True, "audio_session_active": True})["playing"]
    assert bav.verify_media_playing({"audio_session_active": True, "frame_changed": True})["playing"]


def test_the_orb_tells_not_ready_from_no_history(monkeypatch):
    """Owner, 2026-10-15: 「為甚麼對話都不見了?」 - after a restart the orb asked for its
    history once, before the brain was up; the refusal read as 「no conversation」 and the
    panel stayed empty although the history was all there."""
    import urllib.request

    from app.orb import app as orb_app

    def down(*a, **k):
        raise OSError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", down)
    assert orb_app._get_history("orb") is None          # not ready: ask again later
