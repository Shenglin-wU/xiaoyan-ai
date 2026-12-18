"""spreadsheet_edit through the real executor, in a temporary workspace: a cell is
changed in the SAME file, numbers stay numbers, and 「復原」 puts it back.

Nothing could edit a spreadsheet: 「把 精準.xlsx 的 B3 改成 150」 had only
create_spreadsheet to reach for, which writes a second file.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from app.agent import executor
from app.db import database
from app.files import undo_journal
from app.tools import manifest


@pytest.fixture(autouse=True)
def _own_journal(tmp_path, monkeypatch):
    monkeypatch.setattr(undo_journal, "_root", lambda: tmp_path / "undo")


def test_a_cell_is_changed_in_the_same_file_and_can_be_undone(tmp_path):
    out = tmp_path / "output"
    out.mkdir()
    database.init_db()
    database.add_workspace("test-xlsx-edit", str(out), "output")
    roots = [str(out)]
    made = out / "精準.xlsx"
    r = executor.run_tool("create_spreadsheet", {"title": "精準", "path": str(made),
                                                 "headers": ["日期", "金額"],
                                                 "rows": [["2026/9/1", "0"], ["2026/9/2", "0"]]},
                          allowed_roots=roots)
    assert r.success and made.exists(), (r.error_type, r.data)

    edit = executor.run_tool("spreadsheet_edit", {"path": str(made),
                                                  "cells": [{"cell": "B3", "value": "150"}],
                                                  "append_rows": [["2026/9/3", "20"]]},
                             allowed_roots=roots)
    assert not edit.needs_confirmation, "its own fresh file is edited without a question"
    assert edit.success and edit.verified, (edit.error_type, edit.summary)
    ws = load_workbook(made).active
    assert ws["B3"].value == 150 and ws["B2"].value == 0 and ws["B4"].value == 20
    assert sorted(p.name for p in out.iterdir()) == ["精準.xlsx"], "no second copy"

    undo = executor.run_tool("file_undo_last", {}, allowed_roots=roots)
    assert undo.success, (undo.error_type, undo.summary)
    ws = load_workbook(made).active
    assert ws["B3"].value == 0 and ws.max_row == 3

    manifest.record([{"tool_name": "spreadsheet_edit",
                      "test_name": "test_a_cell_is_changed_in_the_same_file_and_can_be_undone",
                      "passed": True}])


def test_the_users_own_spreadsheet_asks_first_and_a_bad_reference_is_refused(tmp_path):
    out = tmp_path / "output2"
    out.mkdir()
    database.init_db()
    database.add_workspace("test-xlsx-edit-2", str(out), "output")
    roots = [str(out)]
    mine = out / "我的表.xlsx"
    wb = Workbook()
    wb.active.append(["a", 1])
    wb.save(mine)
    before = mine.read_bytes()

    pending = executor.run_tool("spreadsheet_edit", {"path": str(mine), "cells": [{"cell": "B1", "value": "2"}]},
                                allowed_roots=roots)
    assert not pending.success and pending.needs_confirmation
    assert mine.read_bytes() == before

    bad = executor.run_tool("spreadsheet_edit", {"path": str(mine), "cells": [{"cell": "第三格", "value": "2"}]},
                            confirmed=True, allowed_roots=roots)
    assert not bad.success and bad.error_type == "bad_cell_reference"
    assert Path(mine).read_bytes() == before


def test_an_edited_cell_keeps_text_as_text(tmp_path):
    """spreadsheet_edit wrote cells directly, so 「=== 小計 ===」 became a formula
    and a phone number lost its leading zero while create_spreadsheet kept both."""
    out = tmp_path / "output"
    out.mkdir()
    database.init_db()
    database.add_workspace("test-xlsx-edit-text", str(out), "output")
    roots = [str(out)]
    made = out / "名冊.xlsx"
    r = executor.run_tool("create_spreadsheet", {"title": "名冊", "path": str(made),
                                                 "headers": ["姓名", "電話"],
                                                 "rows": [["王小明", "0912345678"]]},
                          allowed_roots=roots)
    assert r.success

    edit = executor.run_tool("spreadsheet_edit", {
        "path": str(made),
        "cells": [{"cell": "A3", "value": "=== 小計 ==="}, {"cell": "B3", "value": "0987654321"}],
        "append_rows": [["陳大華", "0911222333"]]}, allowed_roots=roots)
    assert edit.success and edit.verified, (edit.error_type, edit.summary)

    ws = load_workbook(str(made)).active
    assert ws["A3"].value == "=== 小計 ===" and ws["A3"].data_type == "s"
    assert ws["B3"].value == "0987654321"
    assert ws["B4"].value == "0911222333"
