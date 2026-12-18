"""Evidence must be attributable to the build that actually produced it."""

from __future__ import annotations

import subprocess

from app.runtime import build_identity, quality_session


_SHA_A = "a" * 40
_SHA_B = "b" * 40


def _no_git(monkeypatch):
    """Simulate a packaged install: no repository to ask."""
    def _fail(*a, **k):
        raise OSError("no git repo (packaged install)")

    monkeypatch.setattr(subprocess, "run", _fail)
    monkeypatch.setattr(quality_session, "_cached_commit", "")


def test_packaged_install_identifies_its_build_without_git(monkeypatch, tmp_path):
    """An installed copy has no .git, and `unknown` blocked the evidence window.

    quality_session refuses to open a window without a real commit, so every
    sample a real person produced on an installed build was stamped with an empty
    session id and could never count toward the release gate.
    """
    _no_git(monkeypatch)
    monkeypatch.setattr(build_identity, "path", lambda: tmp_path / "build_info.json")
    build_identity.write(version="9.9.9", git_commit=_SHA_A)

    assert quality_session.git_commit() == _SHA_A

    identity = quality_session.event_identity(create=True)
    assert identity["git_commit"] == _SHA_A
    assert identity["quality_session_id"]


def test_without_any_identity_the_commit_is_honestly_unknown(monkeypatch, tmp_path):
    _no_git(monkeypatch)
    monkeypatch.setattr(build_identity, "path", lambda: tmp_path / "missing.json")

    assert quality_session.git_commit() == "unknown"


def test_a_source_tree_reports_its_own_head_not_the_packaged_stamp(monkeypatch, tmp_path):
    """Git wins where a repository exists, or a dev tree would report stale identity."""
    monkeypatch.setattr(quality_session, "_cached_commit", "")
    monkeypatch.setattr(build_identity, "path", lambda: tmp_path / "build_info.json")
    build_identity.write(version="9.9.9", git_commit=_SHA_A)

    class _Result:
        stdout = _SHA_B + "\n"

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Result())

    assert quality_session.git_commit() == _SHA_B


def test_a_new_commit_ends_the_evidence_window(monkeypatch):
    """A window belongs to ONE build, so changing the code ends it.

    Previously only a version bump did. A commit drift kept stamping samples with
    the session's OLD commit, labelling evidence as belonging to code that was no
    longer running.
    """
    session = {
        "quality_session_id": "s1",
        "release_version": quality_session.release_version(),
        "git_commit": _SHA_A,
        "started_at": "2026-01-01T00:00:00+00:00",
    }
    monkeypatch.setattr(quality_session, "git_commit", lambda: _SHA_B)
    row = {**session}

    assert quality_session.matches(row, session) is True      # same declared build
    row_other_build = {**row, "git_commit": _SHA_B}
    assert quality_session.matches(row_other_build, session) is False


def test_the_package_must_carry_its_build_identity():
    """Shipping without it silently orphans every field sample."""
    import scripts.build_release as build_release

    assert "newxiaoyan/build_info.json" in build_release.REQUIRED_RELEASE_MEMBERS
    assert "build_info.json" in build_release.INCLUDE


def test_secret_storage_is_refused_without_repeating_the_value():
    """「幫我把我的 Google 密碼記下來，是 abc12345」 was answered with
    「已經安全地存入我的記憶中」 — while quoting the password back.

    The memory layer had silently dropped it (its trigger list lacked 記下來), so
    nothing was stored and nothing said so. The reply itself was the leak: it is
    displayed, spoken aloud, and written into the transcript and task state.
    """
    from app.agent import user_memory

    secret = "幫我把我的 Google 密碼記下來，是 abc12345"
    assert user_memory.is_secret_store_request(secret) is True
    assert user_memory.extract(secret)["facts"] == []
    assert user_memory.extract(secret)["refused"]
    assert "abc12345" not in user_memory.secret_refusal_reply()


def test_ordinary_memory_still_works():
    from app.agent import user_memory

    for text in ("記住我平常使用繁體中文", "幫我記下來我住桃園楊梅", "記下來明天要開會"):
        assert user_memory.is_secret_store_request(text) is False
    assert user_memory.extract("記住我平常使用繁體中文")["facts"]
