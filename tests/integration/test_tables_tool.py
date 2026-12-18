"""make_table integration test — build a real CSV/XLSX artifact through the
registry/executor, read it back to prove the content, and record the manifest so
the tool is exposed. No mock: the artifact file is written to the store and parsed
again via the document reader.
"""

from __future__ import annotations

import openpyxl

from app.agent import executor
from app.artifacts import model, store
from app.files import document_reader
from app.tools import manifest


def _run(args):
    return executor.run_tool("make_table", args, confirmed=False)


def test_make_csv_from_rows_and_record_manifest():
    r = _run({"headers": ["名稱", "數量"], "rows": [["蘋果", 12], ["香蕉", 8]],
              "format": "csv", "title": "水果清單"})
    assert r.success and r.executed and r.verified
    assert r.data["artifact_type"] == model.CSV and r.data["row_count"] == 2
    assert r.data["name"] == "水果清單.csv"
    art = store.get(r.data["artifact_id"])
    assert art is not None and art.type == model.CSV
    # read the written file back: 3 rows (header + 2), BOM stripped
    back = document_reader.read_document(art.local_path)
    assert back.ok and back.data["row_count"] == 3
    assert back.data["rows"][0] == ["名稱", "數量"]
    assert back.data["rows"][1] == ["蘋果", "12"]

    manifest.record([{"tool_name": "make_table",
                      "test_name": "test_make_csv_from_rows_and_record_manifest",
                      "passed": True}])


def test_make_xlsx_from_records():
    r = _run({"records": [{"名稱": "蘋果", "數量": 12}, {"名稱": "香蕉", "數量": 8}],
              "format": "xlsx", "title": "庫存"})
    assert r.success and r.verified
    assert r.data["artifact_type"] == model.XLSX and r.data["headers"] == ["名稱", "數量"]
    art = store.get(r.data["artifact_id"])
    wb = openpyxl.load_workbook(art.local_path)
    ws = wb.active
    assert [c.value for c in ws[1]] == ["名稱", "數量"]
    assert [c.value for c in ws[2]] == ["蘋果", 12]
    wb.close()


def test_no_data_is_honest():
    r = _run({"format": "csv"})
    assert not r.success and r.error_type == "no_table_data"
