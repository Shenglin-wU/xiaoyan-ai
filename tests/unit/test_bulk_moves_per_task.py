"""Many single-file moves in one task pause once to ask; a yes covers the rest.

The bulk rule only counted the paths inside ONE call, so moving files one call at a
time never asked, however many of the user's files it touched.
"""

from __future__ import annotations

import pytest

from app.agent import executor, safety
from app.files import undo_journal
from app.tools import registry, results


@pytest.fixture(autouse=True)
def _fake_moves(monkeypatch, tmp_path):
    monkeypatch.setattr(undo_journal, "_root", lambda: tmp_path / "undo")
    monkeypatch.setattr(executor, "_MOVES_BY_TASK", {})
    monkeypatch.setattr(executor, "_BULK_APPROVED", set())
    monkeypatch.setattr(safety, "evaluate", lambda *a, **k: {
        "allow": True, "risk": "low", "requires_confirmation": False, "reason": "low_risk"})
    calls = []

    def dispatch(name, args):
        calls.append(args["src"])
        return results.ok("moved", {"src": args["src"], "dst": args["dst"]}, verified=True)

    monkeypatch.setattr(registry, "dispatch", dispatch)
    return calls


def _move(i, task="t1", confirmed=False):
    return executor.run_tool("file_move", {"src": f"C:/x/{i}.jpg", "dst": f"C:/x/p/{i}.jpg"},
                             confirmed=confirmed, task_id=task, step_id=f"s{i}")


def test_the_eleventh_move_of_one_task_asks_and_a_yes_covers_the_rest(_fake_moves):
    for i in range(safety.BULK_THRESHOLD):
        assert _move(i).success
    paused = _move(10)
    assert paused.needs_confirmation and "10 個檔案" in paused.summary
    assert len(_fake_moves) == safety.BULK_THRESHOLD, "nothing moved while asking"

    assert _move(10, confirmed=True).success
    for i in range(11, 15):
        assert _move(i).success and not _move(i + 100).needs_confirmation


def test_moves_of_different_tasks_are_counted_apart(_fake_moves):
    for i in range(safety.BULK_THRESHOLD):
        assert _move(i, task="a").success
    assert _move(50, task="b").success
    assert _move(51, task="a").needs_confirmation


def test_a_stop_at_the_step_limit_says_what_was_already_done():
    from app.agent import loop

    steps = [{"tool": "file_list", "success": True, "verified": True, "summary": "已列出資料夾內容，共 12 個項目。"}]
    steps += [{"tool": "file_create_directory", "success": True, "verified": True}] * 3
    steps += [{"tool": "file_move", "success": True, "verified": True}] * 12
    text = loop._stopped_at_step_limit(steps)
    assert "移動了 12 個檔案" in text and "建立了 3 個資料夾" in text


def test_one_task_undoes_together_even_after_a_long_pause(tmp_path, monkeypatch):
    import time as _time

    monkeypatch.setattr(undo_journal, "_root", lambda: tmp_path / "undo2")
    clock = [1000.0]
    monkeypatch.setattr(undo_journal.time, "time", lambda: clock[0])
    folder = tmp_path / "f"
    (folder / "p").mkdir(parents=True)
    for i in range(3):
        (folder / "p" / f"{i}.jpg").write_bytes(b"x")
        undo_journal.record("move", moves=[(folder / f"{i}.jpg", folder / "p" / f"{i}.jpg")], group="t9")
        clock[0] += 600   # the user took ten minutes to answer a pause
    assert undo_journal.undo_last()["restored"] == 3
    assert _time  # keep the import for clarity of intent
