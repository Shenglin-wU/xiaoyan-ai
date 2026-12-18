"""One test in three full runs failed, always the same way, never on demand.

test_voice_utterance_id_is_the_durable_chat_request_id sends the same utterance
twice and expects the first to reach the handler and the second to be deduped. It
failed with len(calls) == 0 — the FIRST call was already a replay.

The data root was named after the process id alone. Windows reuses process ids, and
nothing ever deleted these directories: 179 of them had piled up, most holding a
completed `voice-utterance-durable-1` row. A run that inherited an earlier run's pid
opened that run's database and read its durable records.

Any test that writes a durable record was exposed to the same thing. This one just
asserted hard enough to notice, and an intermittent red light is worse than a steady
one, because it teaches people to ignore the suite.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path


def test_the_data_root_is_unique_per_run_not_just_per_pid():
    root = Path(os.environ["XIAOYAN_DATA_ROOT"]).name
    assert root.startswith("xiaoyan_test_data_")
    assert re.fullmatch(r"xiaoyan_test_data_\d+_[0-9a-f]{8}", root), (
        f"{root}: a pid alone is reused by Windows and these directories persist")


def test_old_runs_are_swept_rather_than_accumulating():
    """179 had accumulated. They are throwaway state, and a stale one is not
    clutter — it is a database a later run can pick up."""
    leftovers = [p for p in Path(tempfile.gettempdir()).glob("xiaoyan_test_data_*")
                 if p.is_dir()]
    assert len(leftovers) <= 40, f"{len(leftovers)} data roots left behind"


def test_this_run_starts_with_no_durable_chat_records():
    """The concrete symptom: a request id that a previous run had completed."""
    from sqlmodel import Session, select

    from app.db import database
    from app.db.models import ChatRequestRecord

    database.init_db()
    with Session(database.get_engine()) as session:
        rows = session.exec(
            select(ChatRequestRecord).where(
                ChatRequestRecord.request_id == "voice-utterance-durable-1")).all()
    assert rows == [], "a previous run's record is visible to this one"
