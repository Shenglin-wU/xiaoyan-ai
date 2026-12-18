"""通用 Agent 核心 §三 (整合層, #1 bug): after a YouTube media task, a Facebook draft task
must NOT inherit the media task's tab/url or play music. Task isolation clears the prior
task's volatile state, and the tool matrix forbids media for a social_post task.
"""

from __future__ import annotations

from app.agent import executor, task_isolation, tool_permission_matrix as tpm
from app.db import database


def test_fb_turn_clears_prior_media_state():
    # simulate the task_state left by a YouTube media task.
    prior = {"task_type": "play_media", "task_id": "yt1", "goal": "播放2026音樂",
             "active_browser_url": "https://www.youtube.com/watch?v=abc",
             "active_media_tab": "ytTab", "media_playback_status": "playing"}
    cleaned = task_isolation.prepare_prior(prior, "social_post")
    assert "active_browser_url" not in cleaned          # no youtube url carried over
    assert "active_media_tab" not in cleaned            # no media tab reused


def test_social_post_task_cannot_play_media():
    # the executor blocks any media tool when the task is a social post.
    r = executor.run_tool("media_entry_play", {"query": "音樂"}, task_type="social_post")
    assert r.executed is False
    assert "tool_not_allowed_for_task" in (r.error_type or "")


def test_media_task_cannot_publish():
    assert tpm.is_allowed("media_play", "browser_commit_action") is False
    r = executor.run_tool("browser_commit_action", {}, task_type="media_play")
    assert r.executed is False
