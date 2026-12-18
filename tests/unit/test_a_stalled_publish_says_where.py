"""「發布還沒完成」 was all it could say, whatever had actually happened.

external_commit_state has known how to name the stage of a publish for a while, and
CLAUDE.md records it as built-but-not-wired. So a stalled publish could only be
described in the completion gate's four coarse words — 「還沒按下發布」 covered a
platform throwing up a second confirmation, a 「下一步」 page with no publish button on
it, a button pressed twice with no effect, and a session that had quietly logged out.

They are all 「not published」. Which one it is, is the difference between a status and
an explanation — and for a publish, the owner needs to know whether to wait, to
answer something, or to go and log in.

Nothing here publishes anything. The stage is a description of signals already
collected.
"""

from __future__ import annotations

import pytest

from app.agent import loop


def _stage(**pub):
    class _Result:
        success, executed, verified = True, True, False
        error_type = pub.pop("error_type", "")
        data = pub.pop("data", {})
        verification_evidence = ()

    state = dict(pub)
    loop._classify_commit_stage(state, _Result())
    return state


def test_a_second_confirmation_is_named_as_one():
    state = _stage(content_in_editor=True, correct_editor_target=True,
                   secondary_needs_user=True)
    assert state["commit_stage"] == "secondary_confirmation"
    said = loop._publish_stall_message({"next_action": "publish"}, state)
    assert "確認視窗" in said
    assert "文章還在" in said, "the content is kept, and that is said"


def test_an_intermediate_step_is_not_a_publish_button():
    state = _stage(content_in_editor=True, correct_editor_target=True,
                   intermediate_actions=[{"text": "下一步"}])
    assert state["commit_stage"] == "intermediate_step"
    assert "下一步" in loop._publish_stall_message({"next_action": "publish"}, state)


def test_pressing_the_same_button_twice_says_so():
    state = _stage(content_in_editor=True, correct_editor_target=True,
                   commit_attempts=2)
    assert state["commit_stage"] == "switch_strategy"
    assert "兩次" in loop._publish_stall_message({"next_action": "publish"}, state)


def test_a_lost_login_is_not_a_retry():
    state = _stage(content_in_editor=True, error_type="login_required")

    class _Failed:
        success, executed, verified = False, True, False
        error_type = "login_required"
        data: dict = {}
        verification_evidence = ()

    state = {"content_in_editor": True}
    loop._classify_commit_stage(state, _Failed())
    assert state["commit_stage"] == "terminal_failure"
    assert "登入" in loop._publish_stall_message({"next_action": "publish"}, state)


def test_a_verified_publication_is_the_only_completed_stage():
    state = _stage(content_in_editor=True, publication_verified=True)
    assert state["commit_stage"] == "completed"


def test_without_a_stage_the_coarse_message_still_answers():
    said = loop._publish_stall_message({"next_action": "fill_editor"}, {})
    assert "發文框" in said
    assert loop._publish_stall_message({"next_action": "unknown"}, None)


def test_describing_the_stage_never_breaks_the_turn(monkeypatch):
    from app.browser import external_commit_state

    def boom(_signals):
        raise RuntimeError("no")

    monkeypatch.setattr(external_commit_state, "classify_stage", boom)
    state = {"content_in_editor": True}

    class _Result:
        success, executed, verified = True, True, False
        error_type = ""
        data: dict = {}
        verification_evidence = ()

    loop._classify_commit_stage(state, _Result())
    assert "commit_stage" not in state, "a description is never worth losing a turn over"
