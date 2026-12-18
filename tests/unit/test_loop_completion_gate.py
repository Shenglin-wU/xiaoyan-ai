"""Loop completion-gate + honest-stop tests (work-package G/F, §13, §14, §15).

The core regression: a publish task must NOT end with an early 'done' or a
future-tense 「我會繼續處理」 while publication is unverified; and the loop must
never tell the user to 「換個說法」.
"""

from app.agent import cancellation, loop
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider

PUBLISH_PROFILE = {
    "requested_actions": ["fill_editor", "publish", "verify_publication"],
    "content_task_level": "publish_content",
    "publish_authorized": True,
}


def test_publish_task_cannot_finish_unverified_and_is_honest():
    # Model lies that it published, but no commit_action ever ran/verified.
    provider = ScriptedProvider([ProviderResponse(text="好了，我已經幫你發布出去了！")])
    res = loop.run_tool_loop(provider, "把剛才那篇發出去", conversation_id="pub-1",
                             task_profile=PUBLISH_PROFILE)
    assert res["status"] == "部分完成"          # not 已完成
    msg = res["friendly_message"]
    assert "我會繼續處理" not in msg              # no future-tense pretence (§13)
    assert "換個說法" not in msg                  # never blame the user (§15)
    # It honestly says it has not published / kept the content.
    assert ("還沒" in msg) or ("沒有假裝" in msg) or ("保留" in msg)


def test_non_publish_plain_reply_still_completes():
    provider = ScriptedProvider([ProviderResponse(text="你好。")])
    res = loop.run_tool_loop(provider, "嗨", conversation_id="np-1")
    assert res["status"] == "已完成"


def test_publish_gate_satisfied_when_evidence_present():
    # Directly exercise the gate helper with full evidence.
    ctx = {"publish": {"content_in_editor": True, "correct_editor_target": True,
                       "publish_action_executed": True, "publication_verified": True,
                       "publication_evidence": ["post_url"]}}
    gate = loop._publish_gate(ctx, PUBLISH_PROFILE)
    assert gate["goal_completed"] is True


def test_publish_gate_blocks_without_commit():
    ctx = {"publish": {"content_in_editor": True, "correct_editor_target": True}}
    gate = loop._publish_gate(ctx, PUBLISH_PROFILE)
    assert gate["goal_completed"] is False
    assert gate["next_action"] in ("publish", "verify_or_recover")


def test_cancelled_task_stops_cleanly():
    cid = "cancel-loop-1"

    def step1(_messages):
        # A cancel request arrives mid-task (as a separate /api/tasks/cancel call).
        cancellation.request_cancel(cid)
        return ProviderResponse(tool_calls=[ToolCall("no_such_tool", {}, "c1")])

    provider = ScriptedProvider([step1, ProviderResponse(text="不該被看到")])
    res = loop.run_tool_loop(provider, "做點事", conversation_id=cid)
    assert res["status"] == "已取消"
    assert "停下來" in res["friendly_message"]
