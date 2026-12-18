"""本輪 §一: the final user reply is RESULT-first. A successful local task says ONLY
the result — never "AI 大腦連線不穩" / fallback_used / provider_error. Those belong in
the trace ("查看執行過程"), not the main reply.
"""

from __future__ import annotations

from app.agent import response_composer as rc

_FALLBACK_PHRASES = ("連線不穩", "連線異常", "本機能力", "fallback", "provider_error",
                     "planner_error", "AI 大腦")


def test_play_media_success_says_only_result():
    tc = {"result": "success", "intent": "play_media", "fallback_used": True,
          "planner_error": "tool_use_pairing"}
    msg = rc.compose_final_user_message(tc, query="2026 音樂")
    assert "2026 音樂" in msg
    assert "好" in msg
    for bad in _FALLBACK_PHRASES:
        assert bad not in msg, f"success reply leaked: {bad}"


def test_partial_play_media_is_honest_not_fake():
    tc = {"result": "partial", "intent": "play_media", "fallback_used": True}
    msg = rc.compose_final_user_message(tc, query="周杰倫")
    assert "還沒" in msg or "沒能" in msg  # never claims done
    assert "好了，已經幫你播放" not in msg


def test_result_decision_order_beats_fallback_flag():
    # fallback_used=True must NOT turn a success into an error message.
    tc = {"result": "success", "intent": "play_media", "fallback_used": True}
    assert rc.compose_final_user_message(tc, query="爵士樂").startswith("好了")


def test_fill_composer_success_filled_not_committed():
    tc = {"result": "success", "intent": "form_fill", "platform": "facebook",
          "commit_action_label": "發布"}
    msg = rc.compose_final_user_message(tc)
    assert "Facebook" in msg
    assert "編輯器" in msg
    assert "還沒" in msg and "發布" in msg  # explicitly NOT committed yet
    assert "已發布" not in msg and "已發佈" not in msg
    assert "你可以自己" not in msg and "你自己" not in msg


def test_fill_composer_not_found_is_honest():
    tc = {"result": "partial", "intent": "form_fill", "platform": "facebook",
          "why_stopped": "editor_not_found"}
    msg = rc.compose_final_user_message(tc)
    assert "沒有亂填" in msg or "沒能確定" in msg
    assert "成功" not in msg
    assert "你可以自己點" not in msg


def test_blocked_by_risk_and_failed():
    assert "風險" in rc.compose_final_user_message({"result": "blocked_by_risk"})
    failed = rc.compose_final_user_message({"result": "failed", "why_stopped": ""})
    assert "沒能完成" in failed and "假裝" in failed
