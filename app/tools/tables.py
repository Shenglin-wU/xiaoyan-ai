"""Table-making tool (Phase 4 general capability).

`make_table` turns structured data (rows or records) into a downloadable CSV / XLSX
artifact — the "整理資料 / 做表格" capability, which did not exist before (the
artifact kinds table/csv/xlsx were reserved but unused).

Qualified per the tool contract: schema + explicit payload mapper + real handler
(app.files.table_writer + the artifact store) + capability + the global safety
white-wall (low risk — writes only to 小言's own artifact store, never a user
folder, no external side effect) + post-execution verification (the file is read
BACK and its row count checked) + an integration test that records the manifest.
Output is an Artifact id + token URLs — never raw bytes to the model (§七).
"""

from __future__ import annotations

import re

from app.artifacts import model, store
from app.files import document_reader, table_writer
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _available() -> bool:
    return True  # the artifact store is always present; xlsx backend checked at build time


def _safe_name(title: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\n\r\t]+', "_", (title or "表格").strip()) or "表格"
    return s[:60]


def _verify(local_path: str, expected_rows: int) -> tuple[bool, list]:
    """Real post-effect check: read the file we just wrote back and confirm the row
    count. Reuses the document reader, so a write that did not land is caught."""
    op = document_reader.read_document(local_path)
    if not op.ok:
        return False, ["write_unverified"]
    got = op.data.get("row_count")
    if got == expected_rows:
        return True, [f"reread_rows={got}"]
    return False, [f"reread_rows={got}", f"expected={expected_rows}"]


def _make(payload: dict) -> ToolResult:
    rows = payload.get("rows")
    records = payload.get("records")
    headers = payload.get("headers")
    fmt = (payload.get("format") or "csv").lower()
    if not rows and not records:
        return results.fail("no_table_data", "請提供 rows（每列一個陣列）或 records（物件清單）才能做表。")
    try:
        hdrs, norm = table_writer.normalize(rows=rows, records=records, headers=headers)
    except ValueError as e:
        return results.fail("no_table_data", str(e))
    except Exception as e:  # noqa: BLE001
        return results.fail("table_build_error", str(e))
    if not norm and not hdrs:
        return results.fail("no_table_data", "沒有可建立的表格內容。")
    title = payload.get("title") or "表格"
    if fmt == "xlsx":
        try:
            data = table_writer.to_xlsx_bytes(hdrs, norm, title=title)
        except ImportError:
            return results.fail("backend_unavailable", "目前無法輸出 Excel（缺少元件）。")
        atype, mime, ext = model.XLSX, _XLSX_MIME, "xlsx"
    else:
        data = table_writer.to_csv_bytes(hdrs, norm)
        atype, mime, ext = model.CSV, "text/csv; charset=utf-8", "csv"
    name = f"{_safe_name(title)}.{ext}"
    art = store.create_from_bytes(payload.get("task_id", ""), name, data, type=atype,
                                  mime_type=mime)
    expected_rows = len(norm) + (1 if hdrs else 0)
    ok, evidence = _verify(art.local_path, expected_rows)
    out = {"artifact_id": art.artifact_id, "artifact_type": atype, "name": name,
           "format": ext, "row_count": len(norm),
           "col_count": (len(hdrs) if hdrs else (max((len(r) for r in norm), default=0))),
           "headers": hdrs, "size": art.size,
           "preview": table_writer.to_text_preview(hdrs, norm)}
    summary = f"已做好一份{'Excel' if ext == 'xlsx' else 'CSV'}表格，共 {len(norm)} 列、{out['col_count']} 欄。"
    return results.ok(summary, out, executed=True, verified=ok, verification_evidence=evidence)


def _map(args: dict) -> dict:
    return {"rows": args.get("rows"), "records": args.get("records"),
            "headers": args.get("headers"), "format": args.get("format") or "csv",
            "title": args.get("title") or "", "task_id": args.get("task_id") or ""}


_SPECS = [
    ToolSpec(
        name="make_table",
        description="把資料整理成一份可下載的表格檔（CSV 或 Excel）。"
                    "用 rows 給「每列一個陣列」的資料,或用 records 給「物件清單」(自動取欄位名);"
                    "headers 可指定欄位標題;format 選 csv 或 xlsx(預設 csv)。"
                    "產出的是檔案連結,不是把表格貼在訊息裡。",
        parameters_schema={"type": "object", "properties": {
            "rows": {"type": "array", "items": {"type": "array"},
                     "description": "表格資料,每一列是一個陣列(可含文字或數字)"},
            "records": {"type": "array", "items": {"type": "object"},
                        "description": "物件清單,例如 [{\"名稱\":\"蘋果\",\"數量\":12}];欄位自動取自鍵"},
            "headers": {"type": "array", "items": {"type": "string"},
                        "description": "欄位標題(可選;用 rows 時放在第一列)"},
            "format": {"type": "string", "enum": ["csv", "xlsx"], "description": "輸出格式,預設 csv"},
            "title": {"type": "string", "description": "表格/檔名標題(可選)"}}},
        handler=_make, capability=_available, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
]

for _spec in _SPECS:
    register(_spec)
