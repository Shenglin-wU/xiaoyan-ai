"""#3: publish authorization is decided LOCALLY (external_action_policy → loop ctx),
NEVER by an LLM-supplied `authorization_id` string. The previous code granted low risk
to ANY non-empty authorization_id, so the model could publish by inventing a string.
"""

from __future__ import annotations

from app.agent import progress, safety
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider


def test_fabricated_authorization_id_does_not_bypass_confirmation():
    # the bypass: a made-up authorization_id must NOT downgrade risk
    v = safety.evaluate("browser_commit_action", {"authorization_id": "i-made-this-up"})
    assert v["allow"] is True
    assert v["requires_confirmation"] is True
    assert v["risk"] == "high"
    assert v["reason"] == "publish_requires_authorization"


def test_no_authorization_requires_confirmation():
    v = safety.evaluate("browser_commit_action", {})
    assert v["requires_confirmation"] is True and v["risk"] == "high"


def test_local_authorization_allows_commit_without_reconfirm():
    # only a real LOCAL authorization (loop ctx) downgrades risk — preserves the Slice-4
    # "don't re-ask at the final step when explicitly authorized" behaviour.
    v = safety.evaluate("browser_commit_action", {}, publish_authorized=True)
    assert v["allow"] is True
    assert v["requires_confirmation"] is False
    assert v["risk"] == "low"
    assert v["reason"] == "publish_locally_authorized"


def test_approved_pending_commit_is_authorization_on_resume():
    # §3: on the resume path (no task_profile), a user-approved confirmation whose pending
    # calls include a commit IS the authorization for that commit.
    from app.agent import confirmation, loop

    p_commit = confirmation.Pending(
        token_hash="t", conversation_id="c", provider_name="x", model="m", messages=[],
        pending_calls=[{"id": "1", "name": "browser_commit_action", "arguments": {}}])
    p_other = confirmation.Pending(
        token_hash="t2", conversation_id="c", provider_name="x", model="m", messages=[],
        pending_calls=[{"id": "1", "name": "file_write", "arguments": {}}])
    assert loop._pending_has_commit(p_commit) is True
    assert loop._pending_has_commit(p_other) is False


def test_loop_pauses_unauthorized_publish_instead_of_publishing():
    # end-to-end: the model calls browser_commit_action with a fabricated id and NO local
    # authorization (no task_profile) → the loop must PAUSE for confirmation, never publish.
    prov = ScriptedProvider([ProviderResponse(tool_calls=[
        ToolCall("browser_commit_action",
                 {"authorization_id": "faked", "target_ref": "r1"}, "c1")])])
    from app.agent import loop

    res = loop.run_tool_loop(prov, "幫我發文", conversation_id="convUnauthPub")
    assert res["status"] == progress.WAITING_CONFIRMATION
    assert res["confirmation"]["token"]
