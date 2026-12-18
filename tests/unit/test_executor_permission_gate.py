"""The executor's task-type matrix gate blocks obvious cross-task drift before dispatch."""

from __future__ import annotations

from app.agent import executor


def test_media_tool_blocked_for_social_post():
    r = executor.run_tool("media_entry_play", {}, task_type="social_post")
    assert "tool_not_allowed_for_task" in (r.error_type or "")


def test_publish_capability_blocked_for_media_play():
    r = executor.run_tool("browser_publish_xyz", {}, task_type="media_play")
    assert "tool_not_allowed_for_task" in (r.error_type or "")


def test_allowed_tool_passes_gate_then_hits_normal_path():
    # an allowed (but unknown) tool passes the matrix and fails at registry lookup.
    r = executor.run_tool("browser_navigate_xyz", {}, task_type="web_query")
    assert "tool_not_allowed_for_task" not in (r.error_type or "")


def test_no_task_type_does_not_gate():
    r = executor.run_tool("media_entry_play", {})   # no task_type -> matrix not applied
    assert "tool_not_allowed_for_task" not in (r.error_type or "")
