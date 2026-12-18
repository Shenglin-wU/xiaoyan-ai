"""Table writer — turn structured data into a CSV / XLSX file and a text preview.

Backs the `make_table` tool. Pure functions (stdlib `csv` for CSV, `openpyxl` for
XLSX — already a project dependency); no I/O of its own beyond producing bytes, so
it is trivially unit-testable. The tool handler does the artifact-store write and
the read-back verification.

Accepts either `rows` (a list of lists) or `records` (a list of dicts, headers
derived from the union of keys in first-seen order). CSV is written UTF-8 *with*
a BOM so Excel opens Chinese correctly; the document reader strips the BOM on the
way back in.
"""

from __future__ import annotations

import csv as _csv
import io
from typing import Any, Optional


def normalize(*, rows: Optional[list] = None, records: Optional[list] = None,
              headers: Optional[list] = None) -> tuple[list[str], list[list]]:
    """Return (headers, rows) from either a rows grid or a list of records.

    Raises ValueError when neither rows nor records carries any data, so the tool
    fails honestly instead of writing an empty table.
    """
    if records:
        keys: list[str] = [str(h) for h in headers] if headers else []
        if not keys:
            for rec in records:
                if isinstance(rec, dict):
                    for k in rec.keys():
                        if str(k) not in keys:
                            keys.append(str(k))
        out_rows = [[_cell(rec.get(k, "") if isinstance(rec, dict) else "")
                     for k in keys] for rec in records]
        return keys, out_rows
    if rows:
        norm = [[_cell(c) for c in row] for row in rows]
        hdrs = [str(h) for h in headers] if headers else []
        return hdrs, norm
    raise ValueError("no table data: provide rows or records")


def _cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (int, float, str, bool)):
        return value
    return str(value)


def to_csv_bytes(headers: list[str], rows: list[list]) -> bytes:
    buf = io.StringIO()
    writer = _csv.writer(buf)
    if headers:
        writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    # utf-8-sig: a BOM so Excel reads Chinese as UTF-8 rather than mojibake.
    return buf.getvalue().encode("utf-8-sig")


def to_xlsx_bytes(headers: list[str], rows: list[list], *, title: str = "Sheet1") -> bytes:
    import openpyxl  # raises ImportError -> the tool reports backend_unavailable

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = (title or "Sheet1")[:31] or "Sheet1"
    if headers:
        ws.append(list(headers))
    for row in rows:
        ws.append(list(row))
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def to_text_preview(headers: list[str], rows: list[list], *, max_rows: int = 20) -> str:
    """A plain-text (not markdown) preview so the response formatter never strips
    it. One line per row, cells joined by ' | '."""
    lines = []
    if headers:
        lines.append(" | ".join(str(h) for h in headers))
    for row in rows[:max_rows]:
        lines.append(" | ".join("" if c is None else str(c) for c in row))
    if len(rows) > max_rows:
        lines.append(f"…（共 {len(rows)} 列，僅顯示前 {max_rows} 列）")
    return "\n".join(lines)
