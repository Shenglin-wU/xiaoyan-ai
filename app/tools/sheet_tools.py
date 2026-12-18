"""spreadsheet_analyze - read the owner's Excel / CSV, group it, chart it.

The owner's file is only read. The result is a NEW workbook beside it (or where they
asked): a 「分析結果」 sheet with one row per group and a native Excel chart they
can edit, a 「說明」 sheet saying which columns were used and what was skipped, and
a PNG of the chart for the chat. Both are read back before they are reported.
"""

from __future__ import annotations

import time
from pathlib import Path

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

PIE_SLICES = 7


def _available() -> bool:
    try:
        import openpyxl  # noqa: F401
        from PIL import Image  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def _readable(raw: str):
    from app.files import workspace_policy

    path = Path(str(raw or "").strip().strip('"'))
    if not str(path) or not path.is_file():
        return None, f"找不到「{raw}」這個檔案。"
    if not workspace_policy.can_read(str(path)):
        return None, f"「{path.name}」不在小言可以讀的資料夾裡（設定裡可以加入這個資料夾）。"
    return path, ""


def _target(source: Path, title: str, save_to: str):
    """Beside the source when that folder may be written, else the output folder."""
    from app.files import workspace_policy
    from app.tools import office

    if save_to:
        return office._office_target({"path": save_to}, title, "xlsx")
    beside = source.parent / office._safe_name(title, "xlsx")
    if workspace_policy.can_create_new(str(beside)):
        from app.files import protected_folders

        return protected_folders.place(office._fresh(beside))
    return office._office_target({}, title, "xlsx")


def _chart_kind(asked: str, found: dict) -> str:
    if asked in ("bar", "line", "pie"):
        return asked
    return "line" if found["group_kind"] == "date" and len(found["rows"]) > 2 else "bar"


def _for_pie(rows: list) -> list:
    """Seven slices and 「其他」: a pie of twenty slivers says nothing."""
    if len(rows) <= PIE_SLICES + 1:
        return rows
    rest = rows[PIE_SLICES:]
    return rows[:PIE_SLICES] + [["其他"] + [round(sum(r[j] for r in rest), 2) for j in range(1, len(rows[0]))]]


def _write_workbook(path: Path, found: dict, kind: str, title: str, source: Path) -> None:
    import openpyxl
    from openpyxl.styles import Font

    from app.tools import office

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "分析結果"
    headers = [found["group_label"]] + [f"{name}（{found['how_zh']}）" for name in found["value_columns"]]
    rows = _for_pie(found["rows"]) if kind == "pie" else found["rows"]
    for j, h in enumerate(headers, start=1):
        ws.cell(row=1, column=j, value=h).font = Font(bold=True, name=office.CJK_FONT)
    for i, row in enumerate(rows, start=2):
        for j, v in enumerate(row, start=1):
            office._put(ws, i, j, v)
    total_row = len(rows) + 2
    if found["how"] in ("sum", "count"):
        ws.cell(row=total_row, column=1, value="合計").font = Font(bold=True, name=office.CJK_FONT)
        for j, v in enumerate(found["totals"], start=2):
            ws.cell(row=total_row, column=j, value=v).font = Font(bold=True)
    ws.column_dimensions["A"].width = max(12, min(40, max(len(str(r[0])) for r in rows) * 2 + 2))
    for j in range(2, len(headers) + 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(j)].width = 18
    ws.freeze_panes = "A2"
    office._add_chart(ws, {"type": kind, "title": title}, len(rows) + 1, len(headers))
    notes = wb.create_sheet("說明")
    lines = [("來源檔案", source.name), ("工作表", found["sheet"]), ("分組依據", found["group_label"]),
             ("計算", "、".join(f"{n}{found['how_zh']}" for n in found["value_columns"])),
             ("讀到的資料列", found["rows_read"]), ("用到的資料列", found["rows_used"]),
             ("沒有日期或類別、略過", found["skipped_no_group"]),
             ("數字看不懂、略過", found["skipped_not_a_number"])]
    if found["filter"]:
        lines.append(("篩選", found["filter"]))
    if found["truncated"]:
        lines.append(("注意", "檔案太大，只讀了前 50,000 列"))
    for i, (k, v) in enumerate(lines, start=1):
        notes.cell(row=i, column=1, value=k).font = Font(bold=True, name=office.CJK_FONT)
        notes.cell(row=i, column=2, value=v)
    notes.column_dimensions["A"].width = 22
    notes.column_dimensions["B"].width = 40
    wb.save(path)


def _read_back(path: Path, expected_rows: int) -> bool:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True)
    try:
        ws = wb["分析結果"]
        filled = sum(1 for row in ws.iter_rows(min_row=2, values_only=True) if row and row[0] is not None)
        return filled >= expected_rows
    finally:
        wb.close()


def _analyze_sheet(payload: dict) -> ToolResult:
    from app.files import sheet_analysis as sa
    from app.media import chart_image
    from app.tools import office

    source, why = _readable(payload.get("path"))
    if source is None:
        return results.fail("file_not_readable", why)
    try:
        table = sa.read_table(source, str(payload.get("sheet") or ""))
        found = sa.analyze(table, group_by=str(payload.get("group_by") or ""),
                           values=payload.get("values") or [], how=str(payload.get("how") or "sum"),
                           period=str(payload.get("period") or ""),
                           filter_column=str(payload.get("filter_column") or ""),
                           filter_value=str(payload.get("filter_value") or ""),
                           top=int(payload.get("top") or 0))
    except sa.SheetError as exc:
        return results.fail("sheet_not_analysable", str(exc))
    except Exception as exc:  # noqa: BLE001 - an unreadable workbook is said, never guessed
        return results.fail("sheet_unreadable", f"「{source.name}」讀不出來（{type(exc).__name__}）。")
    kind = _chart_kind(str(payload.get("chart") or ""), found)
    title = str(payload.get("title") or "").strip() or \
        f"{source.stem} {found['group_label']}{'、'.join(found['value_columns'])}{found['how_zh']}"
    target = _target(source, f"{source.stem}_分析", str(payload.get("save_to") or ""))
    if target is None:
        return results.fail("target_not_allowed", f"「{payload.get('save_to')}」不是小言可以存檔的資料夾。")
    _write_workbook(target, found, kind, title, source)
    rows = _for_pie(found["rows"]) if kind == "pie" else found["rows"]
    if not _read_back(target, len(rows)) or not office._chart_in_file(target):
        return ToolResult(success=False, summary="分析結果寫進 Excel 後讀回來對不上，這個檔案先不要用。",
                          executed=True, verified=False, error_type="verification_failed",
                          data={"kept_path": str(target)})
    png = target.with_name(target.stem + "_圖表.png")
    series = [(name, [r[j + 1] for r in rows]) for j, name in enumerate(found["value_columns"])]
    try:
        chart_image.render(kind, [str(r[0]) for r in rows], series, title, png)
        extra = [{"local_path": str(png), "mime_type": "image/png", "artifact_type": "image"}]
    except Exception:  # noqa: BLE001 - the workbook stands without its picture
        extra = []
    lines = [f"{r[0]}：" + "、".join(f"{v:,.2f}".rstrip("0").rstrip(".") for v in r[1:])
             for r in found["rows"][:24]]
    more = len(found["rows"]) - 24
    summary = (f"分析好了：{office._where(target)}。依「{found['group_label']}」分 {len(found['rows'])} 組，"
               f"算的是 {'、'.join(found['value_columns'])}的{found['how_zh']}"
               + (f"（篩選：{found['filter']}）" if found["filter"] else "") + "。\n"
               + "\n".join(lines) + (f"\n…還有 {more} 組在檔案裡" if more > 0 else "")
               + (f"\n全部合計：{'、'.join(f'{t:,.2f}'.rstrip('0').rstrip('.') for t in found['totals'])}"
                  if found["how"] in ("sum", "count") else "")
               + f"\n讀了 {found['rows_read']} 列，用了 {found['rows_used']} 列"
               + (f"；{found['skipped_no_group']} 列沒有日期或類別、略過" if found["skipped_no_group"] else "")
               + (f"；{found['skipped_not_a_number']} 個數字看不懂、略過" if found["skipped_not_a_number"] else "")
               + "。Excel 裡有可以編輯的圖表" + ("，另外附一張圖表圖片" if extra else "") + "。原本的檔案沒有動。")
    return results.ok(summary, {"local_path": str(target), "mime_type":
                                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                "artifact_type": "file", "filename": target.name, "extra_files": extra,
                                "groups": len(found["rows"]), "chart": kind, "analysis": found,
                                "made_at": time.time()},
                      executed=True, verified=True,
                      verification_evidence=[f"rows_read_back:{len(rows)}", "chart_written"]
                      + (["chart_png_written"] if extra else []))


def _map(args: dict) -> dict:
    values = args.get("values")
    if isinstance(values, str):
        values = [values]
    return {k: args.get(k) for k in ("path", "sheet", "group_by", "how", "period", "filter_column",
                                      "filter_value", "top", "chart", "title", "save_to")} | {"values": values or []}


register(ToolSpec(
    name="spreadsheet_analyze",
    description=("分析使用者自己的 Excel／CSV：依月份（日期欄）或類別分組，算合計／平均／筆數／最大／最小，"
                 "畫成圖表（Excel 裡可編輯的圖表＋一張圖片），結果另存成新的 Excel，原檔不動。"
                 "「這份帳單整理成每月花費圖」「看各分類花多少」「每月平均營業額」「哪個客戶買最多」都用這個，"
                 "不要自己讀完再手算。欄位不確定可以不給，會自己找日期、類別和金額欄並說用了哪幾欄。"),
    parameters_schema={"type": "object", "required": ["path"], "properties": {
        "path": {"type": "string", "description": "要分析的 .xlsx 或 .csv 完整路徑"},
        "sheet": {"type": "string", "description": "工作表名稱（不給用第一張／作用中的）"},
        "group_by": {"type": "string", "description": "依哪一欄分組（欄名、或欄位字母如 A）；日期欄會依 period 分"},
        "values": {"type": "array", "items": {"type": "string"}, "description": "要計算的數字欄（可多欄）"},
        "how": {"type": "string", "enum": ["sum", "mean", "count", "max", "min"], "description": "怎麼算（預設合計）"},
        "period": {"type": "string", "enum": ["day", "week", "month", "quarter", "year"],
                   "description": "日期分組的單位（預設每月）"},
        "filter_column": {"type": "string", "description": "只算某一欄含某些字的列：欄名"},
        "filter_value": {"type": "string", "description": "只算某一欄含某些字的列：要含的字"},
        "top": {"type": "integer", "description": "類別只留前幾名"},
        "chart": {"type": "string", "enum": ["auto", "bar", "line", "pie"], "description": "圖表種類（預設自動）"},
        "title": {"type": "string", "description": "圖表標題"},
        "save_to": {"type": "string", "description": "結果要存的完整路徑或資料夾（不給就存在原檔旁邊）"}}},
    handler=_analyze_sheet, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="files",
    capability_category="file",
))
