"""work_journal through the executor, on real files: a job is recorded in its lane with
the file it made, listed by period, a lane is set and read back, filing asks first, moves
the file into <lane>/<month>, and 復原 puts it back where it was made."""

from __future__ import annotations

import datetime as dt

from app.agent import executor, safety
from app.agent import work_journal as journal
from app.tools import manifest


def test_work_is_recorded_listed_laned_and_filed(tmp_path, monkeypatch):
    monkeypatch.setattr(journal, "archive_root", lambda: tmp_path / "歸檔")
    made = tmp_path / "made" / "報價單_王先生.xlsx"
    made.parent.mkdir()
    made.write_bytes(b"xlsx")
    journal._write_json(journal._journal_path(), [])
    journal._write_json(journal._lanes_path(), [])
    entry = journal.record("幫我做一份給客戶的報價單 Excel", outcome="done", files=[str(made)],
                           tools=["create_spreadsheet"])
    assert entry and entry["lane"] == "客戶接案"

    listed = executor.run_tool("work_journal", {"action": "list", "period": "today"})
    assert listed.success and "客戶接案 1 件" in listed.summary and "報價單_王先生.xlsx" in listed.summary

    lane = executor.run_tool("work_journal", {"action": "set_lane", "name": "社區活動",
                                              "words": ["烤肉", "中秋", "社區"], "how": "做好先給我看"})
    assert lane.success and lane.verified
    assert journal.lane_for("幫我做中秋烤肉報名表") == "社區活動"
    assert "做好先給我看" in journal.how_note("幫我做中秋烤肉報名表")

    verdict = safety.evaluate("work_journal", {"action": "file", "period": "today"})
    assert verdict["requires_confirmation"] and "1 個檔案" in verdict["summary"]
    assert not safety.evaluate("work_journal", {"action": "list"})["requires_confirmation"]

    filed = executor.run_tool("work_journal", {"action": "file", "period": "today"}, confirmed=True,
                              allowed_roots=[str(tmp_path)])
    month = dt.datetime.now().strftime("%Y-%m")
    target = tmp_path / "歸檔" / "客戶接案" / month / made.name
    assert filed.success and filed.verified, filed.summary
    assert target.is_file() and not made.exists()
    assert journal._load()[-1]["files"] == [str(target)]

    undone = executor.run_tool("file_undo_last", {}, confirmed=True, allowed_roots=[str(tmp_path)])
    assert undone.success and made.is_file() and not target.exists(), undone.summary

    manifest.record([{"tool_name": "work_journal", "test_name": "test_work_is_recorded_listed_laned_and_filed",
                      "passed": True}])
