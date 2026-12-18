"""A paused 小言 starts no new task, and 停 still works while it is paused."""
from __future__ import annotations

from app.agent import router
from app.runtime import lifecycle


def test_a_new_task_is_refused_while_paused():
    lifecycle.pause()
    try:
        env = router.handle_chat("幫我整理桌面的檔案", "paused-conv")
        assert env["meta"]["reason"] == "paused"
        assert "暫停" in env["friendly_message"]
    finally:
        lifecycle.resume()


def test_stop_is_never_gated_by_a_pause():
    lifecycle.pause()
    try:
        env = router.handle_chat("停", "paused-conv-stop")
        assert env["meta"].get("reason") != "paused"
    finally:
        lifecycle.resume()


def test_resuming_lets_work_start_again():
    lifecycle.pause()
    lifecycle.resume()
    assert lifecycle.accepts_new_task() is True
