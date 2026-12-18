"""The durable idempotency table must not grow for ever, and must not forget early.

Completed rows were never deleted. On a machine meant to run all day that is
unbounded growth, and since each row stores the full reply JSON it also retained
every answer indefinitely. Pruning too eagerly would be worse than not pruning:
a forgotten claim means a retry executes the work a second time.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlmodel import Session, select

from app.api import chat_idempotency as idem
from app.db import database
from app.db.models import ChatRequestRecord


def _add(request_id: str, age_seconds: float) -> None:
    database.init_db()
    with Session(database.get_engine()) as session:
        session.add(ChatRequestRecord(
            request_id=request_id,
            fingerprint="fp",
            conversation_id="c",
            status="completed",
            result_json="{}",
            created_at=datetime.now(timezone.utc) - timedelta(seconds=age_seconds),
        ))
        session.commit()


def _ids() -> set[str]:
    with Session(database.get_engine()) as session:
        return {row.request_id for row in session.exec(select(ChatRequestRecord)).all()}


def test_a_row_past_the_retry_window_is_dropped():
    _add("old-request", idem._DURABLE_TTL_S + 3600)
    idem._last_prune = 0.0
    assert idem._prune_durable(1000.0) >= 1
    assert "old-request" not in _ids()


def test_a_row_still_inside_the_retry_window_is_kept():
    """Dropping this one would let a retry execute the work twice — the exact
    thing the durable table exists to prevent."""
    _add("recent-request", 60)
    idem._last_prune = 0.0
    idem._prune_durable(2000.0)
    assert "recent-request" in _ids()


def test_pruning_is_rate_limited_so_it_is_not_a_query_per_request():
    _add("old-two", idem._DURABLE_TTL_S + 3600)
    idem._last_prune = 0.0
    idem._prune_durable(3000.0)
    _add("old-three", idem._DURABLE_TTL_S + 3600)
    # Immediately after, the sweep is skipped rather than repeated.
    assert idem._prune_durable(3000.0 + idem._PRUNE_EVERY_S / 2) == 0
    assert "old-three" in _ids()


def test_a_broken_database_does_not_break_a_reply(monkeypatch):
    """Housekeeping failing is a housekeeping problem; raising here is an outage."""
    def boom():
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(idem.database, "init_db", boom)
    idem._last_prune = 0.0
    assert idem._prune_durable(4000.0) == 0


def test_the_sweep_does_not_run_while_the_claim_lock_is_held():
    """Found by review. _cleanup runs under _lock, so a sweep called from there
    would block every concurrent chat and SSE turn behind a database write —
    worst on exactly the large, old installs the sweep exists for."""
    import inspect

    assert "_prune_durable" not in inspect.getsource(idem._cleanup)
    assert "_prune_durable" in inspect.getsource(idem.claim)
    # And it must be called before the lock is taken, not inside the with-block.
    body = inspect.getsource(idem.claim)
    assert body.index("_prune_durable") < body.index("with _lock:")


def test_the_sweep_deletes_in_one_statement():
    """It used to load every expired row — full reply JSON and all — into memory
    just to delete them one at a time."""
    import inspect

    source = inspect.getsource(idem._prune_durable)
    assert "delete(ChatRequestRecord)" in source
    assert "session.delete(" not in source


def test_resetting_for_tests_clears_the_rate_limit_stamp():
    """Found by review: the stamp is process-global, so a test whose predecessor
    had just claimed would silently skip pruning — the same order-dependence the
    reset exists to remove."""
    idem._last_prune = 12345.0
    idem.reset_for_tests(clear_persistent=True)
    assert idem._last_prune == 0.0
