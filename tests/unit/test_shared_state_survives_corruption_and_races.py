"""Shared on-disk state under corruption and concurrency.

* A corrupted artifact index.json loaded as {} and the next write replaced the
  whole index, orphaning every artifact.
* Two threads writing the same NEW setting raised IntegrityError.
* Two first quality samples at the same moment each opened their own evidence
  window, and the file kept only one of them.
"""
from __future__ import annotations

import threading

import pytest

from app.artifacts import store as art_store
from app.db import database


@pytest.fixture()
def artifact_index(tmp_path, monkeypatch):
    monkeypatch.setattr(art_store, "_STORE_DIR", tmp_path / "store")
    monkeypatch.setattr(art_store, "_INDEX", tmp_path / "index.json")
    return tmp_path


def test_a_corrupt_artifact_index_is_moved_aside_and_rebuilt(artifact_index):
    first = art_store.create_from_bytes("t1", "a.txt", b"one")
    second = art_store.create_from_bytes("t1", "b.pdf", b"two")
    (artifact_index / "index.json").write_text('{"art_x": {"trunc', encoding="utf-8")

    third = art_store.create_from_bytes("t2", "c.txt", b"three")   # a write after the damage

    assert list(artifact_index.glob("index.json.corrupt-*")), "the bad file is kept aside"
    for art in (first, second, third):
        got = art_store.get(art.artifact_id)
        assert got is not None, "no artifact was orphaned by the next write"
        assert got.local_path == art.local_path
    assert art_store.get(second.artifact_id).mime_type == "application/pdf"


def test_concurrent_artifact_writes_keep_every_entry(artifact_index):
    ids, barrier = [], threading.Barrier(20)

    def make(i):
        barrier.wait(5)
        ids.append(art_store.create_from_bytes("t", f"f{i}.txt", b"x").artifact_id)

    threads = [threading.Thread(target=make, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert len(ids) == 20
    assert all(art_store.get(i) is not None for i in ids)
    assert not list(artifact_index.glob("*.tmp"))


def test_two_threads_writing_the_same_new_setting_both_succeed():
    database.init_db()
    for round_no in range(10):
        key = f"race_key_{round_no}_{threading.get_ident()}"
        n = 8
        barrier, errors = threading.Barrier(n), []

        def write(value):
            try:
                barrier.wait(5)
                database.set_setting(key, {"v": value})
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=write, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        assert errors == [], errors[:1]
        assert database.get_setting(key)["v"] in range(n)
        database.set_setting(key, None)


def test_set_setting_updates_an_existing_value():
    database.init_db()
    database.set_setting("upsert_probe", 1)
    database.set_setting("upsert_probe", {"a": 2})
    assert database.get_setting("upsert_probe") == {"a": 2}


def test_simultaneous_first_samples_share_one_evidence_window(monkeypatch, tmp_path):
    from app.runtime import quality_session

    monkeypatch.setattr(quality_session, "_path", lambda: tmp_path / "quality_session.json")
    monkeypatch.setattr(quality_session, "git_commit", lambda: "a" * 40)
    real_start = quality_session.start
    started = []

    def slow_start(**kw):
        started.append(1)
        import time

        time.sleep(0.05)            # widen the window between 「none found」 and 「written」
        return real_start(**kw)

    monkeypatch.setattr(quality_session, "start", slow_start)
    n = 6
    barrier, ids = threading.Barrier(n), []

    def sample():
        barrier.wait(5)
        ids.append(quality_session.event_identity(create=True)["quality_session_id"])

    threads = [threading.Thread(target=sample) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(started) == 1, "only one window was opened"
    assert len(set(ids)) == 1 and ids[0]
