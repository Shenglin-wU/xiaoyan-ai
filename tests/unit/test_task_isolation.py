"""通用 Agent 核心 §三: task isolation — a new task of a different family does not inherit
the prior task's volatile state (active tab/url, media tab, pending action, draft). The
#1 real-machine bug fix (FB task reusing the prior YouTube tab)."""

from __future__ import annotations

from app.agent import task_isolation as ti


def test_cross_family_clears_volatile():
    prior = {"task_type": "play_media", "task_id": "abc", "goal": "播放音樂",
             "active_browser_url": "https://www.youtube.com/watch?v=x",
             "active_media_tab": "tab1", "media_playback_status": "playing",
             "draft_body": "", "entities": {"region": "桃園"}}
    cleaned = ti.prepare_prior(prior, "social_post")
    assert "active_browser_url" not in cleaned          # youtube url not carried into FB
    assert "active_media_tab" not in cleaned
    assert "media_playback_status" not in cleaned
    assert "task_id" not in cleaned                     # forces a fresh task id
    assert cleaned.get("entities") == {"region": "桃園"}  # non-volatile kept


def test_same_family_keeps_state():
    prior = {"task_type": "social_post", "draft_body": "端午草稿",
             "pending_after_approval_action": "fill_then_confirm_commit"}
    kept = ti.prepare_prior(prior, "social_post")
    assert kept["draft_body"] == "端午草稿"
    assert kept["pending_after_approval_action"] == "fill_then_confirm_commit"


def test_is_cross_task():
    assert ti.is_cross_task("play_media", "social_post") is True
    assert ti.is_cross_task("web_query", "real_price_query") is False   # same 'query' family
    assert ti.is_cross_task("", "social_post") is False                 # no prior


def test_pending_action_only_resumed_by_same_family():
    assert ti.can_resume_pending("social_post", "social_post") is True
    assert ti.can_resume_pending("social_post", "play_media") is False
    assert ti.can_resume_pending("", "play_media") is True
