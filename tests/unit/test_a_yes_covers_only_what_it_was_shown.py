"""Approving one confirmation is not approving a publish nobody asked about.

Found in review: resume_with_confirmation authorized publishing whenever the task
was a publish task, so saying yes to an image upload or a file write let
browser_commit_action run later with no question at all.
"""
from __future__ import annotations

import pytest

from app.agent import confirmation, loop, progress
from app.agent.providers.scripted import ScriptedProvider
from app.db import database
from app.tools import results


@pytest.fixture(autouse=True)
def _db():
    database.init_db()
    yield


def _pending(calls):
    return confirmation.Pending(
        token_hash="t", conversation_id="conv-publish-scope", provider_name="scripted",
        model="scripted", messages=[], pending_calls=calls)


def _run(monkeypatch, calls, task_profile):
    seen = {"run_tool": [], "drive_ctx": None}

    def fake_run_tool(name, arguments, **kwargs):
        seen["run_tool"].append((name, kwargs.get("publish_authorized")))
        return results.ok("done", verified=True)

    def fake_drive(*args, **kwargs):
        seen["drive_ctx"] = args[8]
        return {"status": progress.DONE}

    monkeypatch.setattr(loop.executor, "run_tool", fake_run_tool)
    monkeypatch.setattr(loop, "_drive", fake_drive)
    loop.resume_with_confirmation(_pending(calls), ScriptedProvider([]), approved=True,
                                  task_profile=task_profile)
    return seen


def test_approving_a_file_write_in_a_publish_task_does_not_authorize_publishing(monkeypatch):
    profile = {"requested_actions": ["compose", "publish"], "task_type": "publish_content"}
    seen = _run(monkeypatch, [{"id": "c1", "name": "file_write", "arguments": {}}], profile)

    assert seen["run_tool"] == [("file_write", False)]
    assert (seen["drive_ctx"].get("publish") or {}).get("publish_authorized") is False


def test_approving_the_commit_itself_authorizes_that_commit_only(monkeypatch):
    seen = _run(monkeypatch,
                [{"id": "c1", "name": "browser_commit_action", "arguments": {}}], {})

    assert seen["run_tool"] == [("browser_commit_action", True)]
    # the approval covered that call; a second commit later in the run asks again
    assert (seen["drive_ctx"].get("publish") or {}).get("publish_authorized") is False


def test_an_explicit_whole_task_authorization_still_holds(monkeypatch):
    seen = _run(monkeypatch, [{"id": "c1", "name": "browser_commit_action", "arguments": {}}],
                {"publish_authorized": True})

    assert (seen["drive_ctx"].get("publish") or {}).get("publish_authorized") is True
