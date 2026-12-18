from pathlib import Path
from types import SimpleNamespace

import scripts.release_identity_gate as gate


def _completed(stdout: str):
    return SimpleNamespace(stdout=stdout)


def test_release_identity_requires_clean_head_and_matching_session(monkeypatch):
    calls = iter([_completed("abc123\n"), _completed("")])
    monkeypatch.setattr(gate.subprocess, "run", lambda *args, **kwargs: next(calls))
    monkeypatch.setattr(
        "app.runtime.quality_session.current",
        lambda create=False: {
            "quality_session_id": "session-1",
            "git_commit": "ABC123",
            "release_version": "0.1.16",
        },
    )
    monkeypatch.setattr("app.RELEASE_VERSION", "0.1.16")

    result = gate.verify(Path("."))

    assert result == {
        "ok": True,
        "release_version": "0.1.16",
        "git_commit": "abc123",
        "quality_session_id": "session-1",
        "reasons": [],
    }


def test_release_identity_rejects_dirty_or_stale_evidence(monkeypatch):
    calls = iter([_completed("new-head\n"), _completed(" M app/file.py\n")])
    monkeypatch.setattr(gate.subprocess, "run", lambda *args, **kwargs: next(calls))
    monkeypatch.setattr(
        "app.runtime.quality_session.current",
        lambda create=False: {
            "quality_session_id": "old-session",
            "git_commit": "old-head",
            "release_version": "0.1.15",
        },
    )
    monkeypatch.setattr("app.RELEASE_VERSION", "0.1.16")

    result = gate.verify(Path("."))

    assert result["ok"] is False
    assert result["reasons"] == [
        "dirty_worktree",
        "quality_session_commit_mismatch",
        "quality_session_version_mismatch",
    ]
