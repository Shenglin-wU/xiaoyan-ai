"""A window belongs to the installation that owns the data root.

Checking the release gate from the dev tree, pointed at the installed copy's data
root, reported the collection window as inactive and appended a supersede entry
nobody had caused. The samples were never lost — the record survives and the
install still reads it — but the gate said BLOCKED, which would have told someone
their field evidence was not going to count.

Provenance alone could not tell the two apart: a dev tree carries a stale
build_info.json from an earlier build, so both sides looked packaged. The install
root is unambiguous.
"""

from __future__ import annotations

import json

from app.runtime import quality_session


def _write(root, payload):
    path = root / "logs" / "quality_session.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_a_foreign_process_does_not_end_the_window(tmp_path, monkeypatch):
    from app import paths

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path / "logs")
    monkeypatch.setattr(quality_session, "_cached_commit", "", raising=False)
    monkeypatch.setattr(quality_session, "git_commit", lambda: "b" * 40)
    monkeypatch.setattr(quality_session, "release_version", lambda: "0.1.19")

    _write(tmp_path, {
        "schema_version": 1, "quality_session_id": "sess-1",
        "release_version": "0.1.19", "git_commit": "a" * 40,
        "owner_root": "c:/somewhere/else/installed",
        "started_at": "2026-08-19T09:24:39+00:00"})

    session = quality_session.current(create=False)
    assert session is not None, "a different installation must not end this window"
    assert session["quality_session_id"] == "sess-1"


def test_the_owning_install_still_ends_its_own_window_on_a_new_commit(tmp_path, monkeypatch):
    """The rule the window exists for is unchanged: its own build moving on ends it."""
    from app import paths

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path / "logs")
    monkeypatch.setattr(quality_session, "_cached_commit", "", raising=False)
    monkeypatch.setattr(quality_session, "git_commit", lambda: "b" * 40)
    monkeypatch.setattr(quality_session, "release_version", lambda: "0.1.19")

    _write(tmp_path, {
        "schema_version": 1, "quality_session_id": "sess-2",
        "release_version": "0.1.19", "git_commit": "a" * 40,
        "owner_root": quality_session.owner_root(),
        "started_at": "2026-08-19T09:24:39+00:00"})

    assert quality_session.current(create=False) is None


def test_a_new_window_records_its_owner(tmp_path, monkeypatch):
    from app import paths

    monkeypatch.setattr(paths, "LOGS_PATH", tmp_path / "logs")
    monkeypatch.setattr(quality_session, "git_commit", lambda: "c" * 40)
    started = quality_session.start(checkpoint_commit="c" * 40)
    assert started["owner_root"] == quality_session.owner_root()
