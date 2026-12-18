"""Confirmation DB persistence + pause/resume (offline, scripted provider)."""

import pytest

from app.agent import cancellation, confirmation, loop, progress
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.db import database
from app.tools import results


@pytest.fixture(autouse=True)
def _db():
    database.init_db()
    yield


def test_save_find_use_cycle():
    token = confirmation.save("convA", "scripted", "scripted", [{"role": "user", "content": "x"}],
                              [{"id": "c1", "name": "file_write", "arguments": {"path": "p"}}],
                              [], "寫入檔案", "medium")
    assert token
    pending = confirmation.by_conversation("convA")
    assert pending is not None and pending.pending_calls[0]["name"] == "file_write"
    assert confirmation.claim(pending.token_hash) is True
    assert confirmation.by_conversation("convA") is None  # single-use


def test_claim_is_single_use_no_double_execute():
    # §4 race: two duplicate 「OK」 arriving together must not run the side effects twice.
    token = confirmation.save("convClaim", "scripted", "scripted", [],
                              [{"id": "c1", "name": "browser_commit_action", "arguments": {}}],
                              [], "發布", "high")
    th = confirmation._hash(token)
    assert confirmation.claim(th) is True       # winner executes
    assert confirmation.claim(th) is False      # concurrent duplicate loses → never twice
    assert confirmation.by_conversation("convClaim") is None  # consumed (single-use)


def test_claim_false_when_cancelled_or_missing():
    token = confirmation.save("convClaim2", "scripted", "scripted", [],
                              [{"id": "c1", "name": "file_write", "arguments": {}}], [], "x", "medium")
    th = confirmation._hash(token)
    confirmation.cancel(th)
    assert confirmation.claim(th) is False          # already cancelled → cannot execute
    assert confirmation.claim("no-such-token") is False


def test_expired_is_not_returned():
    from datetime import datetime, timedelta, timezone

    from app.db.models import PendingConfirmation

    token = confirmation.save("convB", "scripted", "scripted", [], [], [], "x", "medium")
    th = __import__("hashlib").sha256(token.encode()).hexdigest()
    with database.get_session() as s:
        row = s.get(PendingConfirmation, th)
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        s.add(row)
        s.commit()
    assert confirmation.by_conversation("convB") is None  # expired


def test_pause_then_resume_persists_across_lookup():
    # A medium-risk action (overwriting an existing file) triggers confirmation;
    # the loop pauses and persists the pending turn. (A plain new-file write is
    # low-risk under the safety white-wall and would NOT pause.)
    prov = ScriptedProvider([
        ProviderResponse(tool_calls=[
            ToolCall("file_write", {"path": "p", "content": "c", "overwrite": True}, "c1")]),
    ])
    res = loop.run_tool_loop(prov, "幫我寫檔", conversation_id="convC")
    assert res["status"] == progress.WAITING_CONFIRMATION
    assert res["confirmation"]["token"]

    # Simulate a later request (even a fresh process): the pending is in the DB.
    pending = confirmation.by_conversation("convC")
    assert pending is not None

    prov2 = ScriptedProvider([ProviderResponse(text="已完成寫入。")])
    res2 = loop.resume_with_confirmation(pending, prov2, approved=True)
    assert confirmation.claim(pending.token_hash) is True
    assert res2["status"] in (progress.DONE, progress.PARTIAL)
    assert confirmation.by_conversation("convC") is None


def test_confirmed_resume_passes_live_cancel_token(monkeypatch):
    seen = {}
    pending = confirmation.Pending(
        token_hash="resume-token",
        conversation_id="conv-resume-cancel",
        provider_name="scripted",
        model="scripted",
        messages=[],
        pending_calls=[{
            "id": "c1",
            "name": "browser_get_url",
            "arguments": {},
        }],
    )

    def fake_run_tool(name, arguments, **kwargs):
        token = kwargs.get("cancel_token")
        seen["task_id"] = token.task_id if token else None
        seen["active"] = cancellation.active()
        return results.ok("done", verified=True)

    def fake_drive(*args, **kwargs):
        cancellation.finish(pending.conversation_id)
        return {"status": progress.DONE}

    monkeypatch.setattr(loop.executor, "run_tool", fake_run_tool)
    monkeypatch.setattr(loop, "_drive", fake_drive)

    result = loop.resume_with_confirmation(
        pending,
        ScriptedProvider([]),
        approved=True,
    )

    assert result["status"] == progress.DONE
    assert seen == {
        "task_id": pending.conversation_id,
        "active": pending.conversation_id,
    }
    assert cancellation.active() is None
