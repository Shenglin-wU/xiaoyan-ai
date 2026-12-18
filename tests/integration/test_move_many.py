"""Many files moved in ONE call, through the real executor, in a temporary workspace:
more than ten asks first, nothing moves before the yes, and one undo puts all back.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.agent import executor
from app.db import database
from app.files import undo_journal
from app.tools import manifest


@pytest.fixture(autouse=True)
def _own_journal(tmp_path, monkeypatch):
    monkeypatch.setattr(undo_journal, "_root", lambda: tmp_path / "undo")


def test_sorting_twelve_files_by_type_asks_first_then_moves_and_undoes_as_one(tmp_path):
    folder = tmp_path / "organize"
    folder.mkdir()
    database.init_db()
    database.add_workspace("test-move-many", str(folder), "organize")
    roots = [str(folder)]
    names = [f"{kind}{i}.{kind}" for kind in ("jpg", "pdf", "txt") for i in range(4)]
    for name in names:
        (folder / name).write_bytes(b"x")
    moves = [{"src": str(folder / n), "dst": str(folder / Path(n).suffix[1:] / n)} for n in names]

    pending = executor.run_tool("file_move_many", {"moves": moves}, allowed_roots=roots)
    assert not pending.success and pending.needs_confirmation, "twelve files ask before moving"
    assert sorted(p.name for p in folder.iterdir()) == sorted(names), "nothing moved yet"

    done = executor.run_tool("file_move_many", {"moves": moves}, confirmed=True, allowed_roots=roots)
    assert done.success and done.verified, (done.error_type, done.summary)
    assert sorted(p.name for p in folder.iterdir()) == ["jpg", "pdf", "txt"]
    assert len(list((folder / "pdf").iterdir())) == 4

    undo = executor.run_tool("file_undo_last", {}, allowed_roots=roots)
    assert undo.success and undo.verified, (undo.error_type, undo.summary)
    assert sorted(p.name for p in folder.iterdir()) == sorted(names), "all back, type folders gone"

    manifest.record([{"tool_name": "file_move_many",
                      "test_name": "test_sorting_twelve_files_by_type_asks_first_then_moves_and_undoes_as_one",
                      "passed": True}])


def test_a_file_outside_the_workspace_is_not_moved(tmp_path):
    folder = tmp_path / "organize2"
    outside = tmp_path / "elsewhere"
    folder.mkdir()
    outside.mkdir()
    database.init_db()
    database.add_workspace("test-move-many-2", str(folder), "organize")
    (folder / "a.txt").write_bytes(b"a")
    (outside / "b.txt").write_bytes(b"b")
    r = executor.run_tool("file_move_many", {"moves": [
        {"src": str(folder / "a.txt"), "dst": str(folder / "sub" / "a.txt")},
        {"src": str(outside / "b.txt"), "dst": str(folder / "sub" / "b.txt")}]},
        allowed_roots=[str(folder)])
    # Since 2026-11-03 safety reads every pair before anything moves, so the batch is judged
    # as a whole (here refused: the outside folder lies in 小言's own test data tree; an
    # everyday folder would be asked about instead) and nothing is moved.
    assert not r.success and not r.executed and r.data["reason"] == "outside_workspace"
    assert (outside / "b.txt").exists() and (folder / "a.txt").exists()
