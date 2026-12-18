"""Read a spreadsheet the owner already has and say what is in it, by group.

「這份帳單整理成每月花費圖」: the rows are read here (dates stay dates - the general
reader turns them into strings and the number parser reads 「2026-09-01」 as 2026),
the columns are found by name or guessed from what they hold, and the values are
summed / averaged / counted per month or per category. Everything is computed in
Python; the model is told what was used and what was skipped, never asked to add up
a column itself.
"""

from __future__ import annotations

import csv as _csv
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

MAX_ROWS = 50_000
PERIODS = ("day", "week", "month", "quarter", "year")
HOWS = ("sum", "mean", "count", "max", "min")
_PERIOD_ZH = {"day": "每日", "week": "每週", "month": "每月", "quarter": "每季", "year": "每年"}
_HOW_ZH = {"sum": "合計", "mean": "平均", "count": "筆數", "max": "最大", "min": "最小"}

# Column names that usually hold the amount people mean.
_AMOUNT_WORDS = ("金額", "總額", "總計", "小計", "價", "費", "元", "支出", "收入", "營收", "業績", "銷售",
                 "花費", "amount", "price", "total", "cost", "revenue", "sales", "數量", "qty")
_DATE_WORDS = ("日期", "時間", "年月", "月份", "date", "time", "day", "month")
_DATE_RE = re.compile(r"^\s*(\d{2,4})[/\-.年](\d{1,2})(?:[/\-.月](\d{1,2})日?)?\s*(?:\d{1,2}:\d{2}(?::\d{2})?)?\s*$")


class SheetError(ValueError):
    """A sheet that cannot be analysed as asked; the message is said to the owner."""


@dataclass
class Table:
    headers: list[str]
    rows: list[list[Any]]
    sheet: str = ""
    truncated: bool = False
    header_row: int = 1                 # 1-based row the headers were on
    notes: list[str] = field(default_factory=list)


# ── reading ─────────────────────────────────────────────────────────────────

def read_table(path: Path, sheet: str = "") -> Table:
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        grid, name, truncated = _xlsx_grid(p, sheet)
    elif suffix in (".csv", ".tsv", ".txt"):
        grid, name, truncated = _csv_grid(p), p.stem, False
    else:
        raise SheetError(f"「{p.name}」不是 Excel 或 CSV 檔，我只會分析 .xlsx 和 .csv。")
    grid = [r for r in grid if any(_filled(c) for c in r)]
    if not grid:
        raise SheetError(f"「{p.name}」是空的，沒有資料可以分析。")
    at = _header_index(grid)
    width = max(len(r) for r in grid)
    headers = [str(c).strip() if _filled(c) else f"第{i + 1}欄" for i, c in
               enumerate(list(grid[at]) + [None] * (width - len(grid[at])))]
    rows = [list(r) + [None] * (width - len(r)) for r in grid[at + 1:]]
    return Table(headers=headers, rows=rows, sheet=name, truncated=truncated, header_row=at + 1)


def _filled(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def _xlsx_grid(p: Path, sheet: str) -> tuple[list[list[Any]], str, bool]:
    import openpyxl

    wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
    try:
        if sheet:
            names = [n for n in wb.sheetnames if n == sheet] or [n for n in wb.sheetnames if sheet in n]
            if not names:
                raise SheetError(f"「{p.name}」裡沒有叫「{sheet}」的工作表（有：{'、'.join(wb.sheetnames)}）。")
            ws = wb[names[0]]
        else:
            ws = wb.active or wb[wb.sheetnames[0]]
        grid, truncated = [], False
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i >= MAX_ROWS:
                truncated = True
                break
            grid.append(list(row))
        return grid, ws.title, truncated
    finally:
        wb.close()


def _csv_grid(p: Path) -> list[list[Any]]:
    from app.files.service import detect_text_encoding

    with p.open("rb") as fb:
        sample = fb.read(1 << 20)
    encoding, _certain = detect_text_encoding(sample, complete=len(sample) < (1 << 20))
    with p.open("r", encoding=encoding, errors="replace", newline="") as f:
        text = f.read()
    dialect = "excel-tab" if p.suffix.lower() == ".tsv" or text.count("\t") > text.count(",") else "excel"
    return [row for i, row in enumerate(_csv.reader(text.splitlines(), dialect=dialect)) if i < MAX_ROWS]


def _header_index(grid: list[list[Any]]) -> int:
    """The first row that reads like column names: mostly text, most cells filled.
    A title row above the table (「2026 年家庭帳本」 in A1 only) is skipped."""
    for i, row in enumerate(grid[:15]):
        filled = [c for c in row if _filled(c)]
        width = max(len(r) for r in grid[:15])
        texts = [c for c in filled if isinstance(c, str) and not _as_number(c) and not _as_date(c)]
        if len(filled) >= max(2, width // 2) and len(texts) >= max(1, len(filled) * 0.6):
            return i
    return 0


# ── values ──────────────────────────────────────────────────────────────────

def _as_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, (datetime, date)) or value is None:
        return None
    text = str(value).strip()
    if not text or _DATE_RE.match(text):
        return None
    from app.agent import data_analysis

    return data_analysis.parse_number(text)


def _as_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None:
        return None
    m = _DATE_RE.match(str(value))
    if not m:
        return None
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3) or 1)
    if year < 1000:
        year += 1911                     # 民國 113/05/01
    try:
        return date(year, month, day)
    except ValueError:
        return None


def column_kinds(table: Table) -> list[str]:
    """date / number / text for each column, by what most of its filled cells are."""
    out = []
    for j in range(len(table.headers)):
        cells = [r[j] for r in table.rows[:500] if _filled(r[j])]
        if not cells:
            out.append("empty")
            continue
        dates = sum(1 for c in cells if _as_date(c) is not None)
        numbers = sum(1 for c in cells if _as_number(c) is not None)
        out.append("date" if dates >= len(cells) * 0.7 else "number" if numbers >= len(cells) * 0.7 else "text")
    return out


def find_column(table: Table, wanted: str) -> int:
    """A column by its header (exact, then contained), its letter (B) or number (2)."""
    want = (wanted or "").strip()
    names = [h.strip() for h in table.headers]
    if want in names:
        return names.index(want)
    for i, h in enumerate(names):
        if want and (want in h or h in want) and h:
            return i
    if re.fullmatch(r"[A-Za-z]{1,2}", want):
        from openpyxl.utils import column_index_from_string

        i = column_index_from_string(want.upper()) - 1
        if 0 <= i < len(names):
            return i
    if want.isdigit() and 1 <= int(want) <= len(names):
        return int(want) - 1
    raise SheetError(f"找不到「{wanted}」這一欄（欄位有：{'、'.join(names)}）。")


def _guess_value(table: Table, kinds: list[str], exclude: set) -> Optional[int]:
    numeric = [i for i, k in enumerate(kinds) if k == "number" and i not in exclude]
    if not numeric:
        return None
    named = [i for i in numeric if any(w in table.headers[i].lower() for w in _AMOUNT_WORDS)]
    return (named or numeric)[0]


def _guess_group(table: Table, kinds: list[str], exclude: set) -> tuple[Optional[int], str]:
    dates = [i for i, k in enumerate(kinds) if k == "date" and i not in exclude]
    if dates:
        named = [i for i in dates if any(w in table.headers[i].lower() for w in _DATE_WORDS)]
        return (named or dates)[0], "date"
    for i, k in enumerate(kinds):
        if k == "text" and i not in exclude:
            distinct = {str(r[i]).strip() for r in table.rows if _filled(r[i])}
            if 2 <= len(distinct) <= 60:
                return i, "text"
    return None, ""


def period_key(d: date, period: str) -> str:
    if period == "day":
        return d.isoformat()
    if period == "week":
        y, w, _ = d.isocalendar()
        return f"{y}-W{w:02d}"
    if period == "quarter":
        return f"{d.year}-Q{(d.month - 1) // 3 + 1}"
    if period == "year":
        return str(d.year)
    return f"{d.year}-{d.month:02d}"


def _aggregate(values: list[float], how: str) -> float:
    if how == "count":
        return float(len(values))
    if not values:
        return 0.0
    if how == "mean":
        return sum(values) / len(values)
    if how == "max":
        return max(values)
    if how == "min":
        return min(values)
    return sum(values)


# ── the analysis ────────────────────────────────────────────────────────────

def analyze(table: Table, *, group_by: str = "", values: Optional[list[str]] = None, how: str = "sum",
            period: str = "", filter_column: str = "", filter_value: str = "", top: int = 0) -> dict:
    """Group the rows and compute each group. Returns the columns used, one row per
    group (in time order for dates, largest first for categories), totals, and what
    was skipped and why."""
    how = how if how in HOWS else "sum"
    kinds = column_kinds(table)
    rows = table.rows
    used_filter = ""
    if filter_column and str(filter_value).strip():
        fi = find_column(table, filter_column)
        want = str(filter_value).strip()
        rows = [r for r in rows if want in str(r[fi] if r[fi] is not None else "")]
        used_filter = f"{table.headers[fi]} 含「{want}」"
        if not rows:
            raise SheetError(f"「{table.headers[fi]}」裡沒有含「{want}」的資料。")

    value_cols = [find_column(table, v) for v in (values or []) if str(v).strip()]
    if group_by:
        gi = find_column(table, group_by)
        gkind = "date" if kinds[gi] == "date" else "text"
    else:
        gi, gkind = _guess_group(table, kinds, set(value_cols))
    if not value_cols and how != "count":
        guess = _guess_value(table, kinds, {gi} if gi is not None else set())
        if guess is None:
            raise SheetError("這份表裡找不到數字的欄位可以加總；告訴我要算哪一欄。")
        value_cols = [guess]
    if gi is None:
        raise SheetError("找不到可以分組的欄位（日期或類別）；告訴我要依哪一欄分。")
    if gkind == "date":
        period = period if period in PERIODS else "month"

    groups: dict[str, list[list[float]]] = {}
    skipped_group = skipped_value = 0
    for r in rows:
        raw = r[gi]
        if gkind == "date":
            d = _as_date(raw)
            if d is None:
                skipped_group += 1
                continue
            key = period_key(d, period)
        else:
            if not _filled(raw):
                skipped_group += 1
                continue
            key = str(raw).strip()
        bucket = groups.setdefault(key, [[] for _ in value_cols] or [[]])
        if how == "count" and not value_cols:
            bucket[0].append(1.0)
            continue
        for k, ci in enumerate(value_cols):
            n = _as_number(r[ci])
            if n is None:
                skipped_value += 1
                continue
            bucket[k].append(n)

    if not groups:
        raise SheetError("讀得到資料，但沒有一列能分組（日期或類別都是空的或看不懂）。")
    keys = sorted(groups) if gkind == "date" else \
        sorted(groups, key=lambda g: -_aggregate(groups[g][0], how))
    if top and gkind != "date":
        keys = keys[:max(1, int(top))]
    value_names = [table.headers[c] for c in value_cols] or ["筆數"]
    out_rows = [[k] + [round(_aggregate(groups[k][j], how), 2) for j in range(len(value_names))] for k in keys]
    totals = [round(_aggregate([v for k in keys for v in groups[k][j]], "sum" if how in ("sum", "count") else how), 2)
              for j in range(len(value_names))]
    label = (_PERIOD_ZH.get(period, "") + "（" + table.headers[gi] + "）") if gkind == "date" else table.headers[gi]
    return {
        "group_column": table.headers[gi], "group_kind": gkind, "period": period if gkind == "date" else "",
        "group_label": label, "value_columns": value_names, "how": how, "how_zh": _HOW_ZH[how],
        "rows": out_rows, "totals": totals, "rows_read": len(table.rows), "rows_used": len(rows) - skipped_group,
        "skipped_no_group": skipped_group, "skipped_not_a_number": skipped_value, "filter": used_filter,
        "sheet": table.sheet, "truncated": table.truncated,
    }
