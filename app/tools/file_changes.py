"""Take back what 小言 changed; change a document instead of copying it.

Live, asked 「剛剛整理的照片幫我復原」, the model moved three photos back one at a time
and then asked to recycle the empty month folders - there was no undo. Asked 「把剛剛
那份會議記錄的標題改成「九月例會」」, it wrote a second document, 會議記錄_1.docx,
because nothing could edit the first. file_undo_last reverses the most recent change
recorded in app/files/undo_journal; document_edit edits a .docx in place after keeping
a backup there, so the edit itself can be undone.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.files import undo_journal, workspace_policy
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_KIND_NAMES = {"move": "移動檔案", "organize": "依月份整理", "edit_document": "修改文件"}



def _open_in_office(path):
    """The file is open in Excel / Word: written on disk it is locked, or the owner's next
    save in Office throws the change away. The open copy is changed instead."""
    from app.desktop import office_live

    app = office_live.open_as(path)
    if not app:
        return None
    return results.fail("file_open_in_office",
                        f"「{path.name}」正開在 {'Excel' if app == 'excel' else 'Word'} 裡；改磁碟上的檔會被鎖住、"
                        "或在你存檔時被蓋掉。改用 office_live_edit 直接改開著的那份（document 寫這個檔名）。",
                        data={"path": str(path), "open_in": app, "recommended_tool": "office_live_edit"})

def _available() -> bool:
    return True


def _undo(_payload: dict) -> ToolResult:
    r = undo_journal.undo_last()
    if not r.get("ok"):
        return results.fail("nothing_to_undo",
                            "最近沒有小言做過、可以復原的檔案變動。已經丟進資源回收筒的檔案，要從資源回收筒還原。")
    what = r.get("summary") or _KIND_NAMES.get(r.get("kind"), "上一個動作")
    summary = f"已復原：{what}（{r['restored']} 個檔案回到原本的樣子）"
    if r["skipped"]:
        summary += "；有 " + str(len(r["skipped"])) + " 個沒動：" + "、".join(
            f"{Path(s['file']).name}（{s['why']}）" for s in r["skipped"][:3])
    return results.ok(summary, {"restored": r["restored"], "skipped": r["skipped"]},
                      executed=True, verified=r["restored"] > 0 and not r["skipped"],
                      verification_evidence=["files_restored"] if r["restored"] else [])


def _all_paragraphs(doc):
    yield from doc.paragraphs
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                yield from cell.paragraphs


def _edit_document(payload: dict) -> ToolResult:
    from docx import Document

    path = Path(str(payload.get("path") or ""))
    if path.suffix.lower() != ".docx" or not path.is_file():
        return results.fail("not_a_docx", f"找不到這個 Word 檔：{path}", data={"path": str(path)})
    if not workspace_policy.can_write(str(path)):
        return results.fail("path_not_in_authorized_workspace", "這個位置不在你授權的工作區內，我不能改它。")
    title = str(payload.get("title") or "").strip()
    replace = [r for r in (payload.get("replace") or []) if isinstance(r, dict) and r.get("old")]
    append = [str(t) for t in (payload.get("append") or []) if str(t).strip()]
    if not (title or replace or append):
        return results.fail("nothing_to_change", "要改什麼：標題、取代哪段文字，或加上哪些段落？")

    opened = _open_in_office(path)
    if opened:
        return opened
    backup = undo_journal.backup_file(path)
    doc = Document(str(path))
    changes = []
    if title:
        first = doc.paragraphs[0] if doc.paragraphs else None
        style = (first.style.name if first is not None and first.style is not None else "") or ""
        if first is not None and (style.startswith("Title") or style.startswith("Heading")):
            first.text = title
        elif first is not None:
            first.insert_paragraph_before(title, style="Title")
        else:
            doc.add_heading(title, level=0)
        changes.append(f"標題改成「{title}」")
    for pair in replace:
        old, new = str(pair["old"]), str(pair.get("new") or "")
        hits = 0
        for paragraph in _all_paragraphs(doc):
            if old in paragraph.text:
                paragraph.text = paragraph.text.replace(old, new)
                hits += 1
        if hits:
            changes.append(f"「{old}」改成「{new}」（{hits} 處）")
    for text in append:
        doc.add_paragraph(text)
    if append:
        changes.append(f"加上 {len(append)} 段")
    if not changes:
        return results.fail("nothing_changed", "文件裡找不到要取代的文字，沒有改動。")
    doc.save(str(path))

    check = Document(str(path))
    body = "\n".join(p.text for p in _all_paragraphs(check))
    verified = (not title or check.paragraphs[0].text == title) and all(
        str(p.get("new") or "") in body for p in replace if str(p["old"]) in "".join(changes)) and all(
        t in body for t in append)
    undo_journal.record("edit_document", backups=[(path, backup)], summary=f"修改「{path.name}」")
    return results.ok(f"已修改「{path.name}」：" + "；".join(changes) + "。要改回去就說「復原」。",
                      {"local_path": str(path), "changes": changes},
                      executed=True, verified=verified,
                      verification_evidence=["document_reread"] if verified else ["reread_mismatch"])


_CELL_REF_RE = re.compile(r"^[A-Za-z]{1,3}[1-9][0-9]{0,6}$")


def _edit_spreadsheet(payload: dict) -> ToolResult:
    """Change cells of an existing .xlsx in place, after a journaled backup.

    Nothing could edit a spreadsheet: 「把 精準.xlsx 的 B3 改成 150」 had only
    create_spreadsheet to reach for, which writes a second file. The Word case was
    fixed the same way (document_edit); this is its spreadsheet twin.
    """
    try:
        from openpyxl import load_workbook
    except Exception:  # noqa: BLE001
        return results.fail("dependency_missing", "openpyxl 未安裝，無法修改 Excel。")
    from app.tools import office

    path = Path(str(payload.get("path") or ""))
    if path.suffix.lower() != ".xlsx" or not path.is_file():
        return results.fail("not_an_xlsx", f"找不到這個 Excel 檔：{path}", data={"path": str(path)})
    if not workspace_policy.can_write(str(path)):
        return results.fail("path_not_in_authorized_workspace", "這個位置不在你授權的工作區內，我不能改它。")
    cells = [c for c in (payload.get("cells") or []) if isinstance(c, dict) and c.get("cell")]
    rows = [r for r in (payload.get("append_rows") or []) if isinstance(r, list) and r]
    if not (cells or rows):
        return results.fail("nothing_to_change", "要改哪一格、改成什麼？或是要加哪幾列？")
    bad = [str(c["cell"]) for c in cells if not _CELL_REF_RE.match(str(c["cell"]).strip())]
    if bad:
        return results.fail("bad_cell_reference", f"看不懂這個儲存格位置：{'、'.join(bad)}（例如 B3）")

    kept_out = office.drawings_in(path)
    if kept_out:
        return results.fail("workbook_has_drawings",
                            f"「{path.name}」裡有{'、'.join(kept_out)}，用我的方式改會把它們弄丟，所以沒有動它。"
                            "要的話我另存一份改好的新檔，或你在 Excel 裡開著它讓我直接改。",
                            data={"path": str(path)})
    opened = _open_in_office(path)
    if opened:
        return opened
    backup = undo_journal.backup_file(path)
    wb = load_workbook(str(path))
    sheet_name = str(payload.get("sheet") or "").strip()
    if sheet_name and sheet_name not in wb.sheetnames:
        return results.fail("sheet_not_found", f"這個檔案沒有「{sheet_name}」這個工作表：{'、'.join(wb.sheetnames)}")
    ws = wb[sheet_name] if sheet_name else wb.active
    wanted = []
    # Written through office._put, the one place that keeps a string a string:
    # assigning it directly let openpyxl turn 「=== 小計 ===」 into a formula here
    # while create_spreadsheet kept the same text as text.
    from openpyxl.utils.cell import coordinate_from_string, column_index_from_string

    for c in cells:
        ref = str(c["cell"]).strip().upper()
        col_letter, row_no = coordinate_from_string(ref)
        cell = office._put(ws, row_no, column_index_from_string(col_letter), c.get("value"))
        wanted.append((ref, cell.value))
    start = ws.max_row + 1 if ws.max_row > 1 or ws.cell(row=1, column=1).value is not None else 1
    for offset, row in enumerate(rows):
        for col, v in enumerate(row, 1):
            office._put(ws, start + offset, col, v)
    wb.save(str(path))

    check = load_workbook(str(path))
    cws = check[sheet_name] if sheet_name else check.active
    verified = all(cws[ref].value == value for ref, value in wanted) and cws.max_row >= ws.max_row
    undo_journal.record("edit_document", backups=[(path, backup)], summary=f"修改「{path.name}」")
    changes = [f"{ref} 改成 {value}" for ref, value in wanted]
    if rows:
        changes.append(f"加上 {len(rows)} 列")
    return results.ok(f"已修改「{path.name}」：" + "；".join(changes) + "。要改回去就說「復原」。",
                      {"local_path": str(path), "changes": changes}, executed=True, verified=verified,
                      verification_evidence=["workbook_reread"] if verified else ["reread_mismatch"])


def _made_file(path: str) -> str:
    from app.files import undo_journal

    return undo_journal.recently_made_named(path) or path


def _m_edit_spreadsheet(args: dict) -> dict:
    return {"path": _made_file(str(args.get("path") or "")), "sheet": str(args.get("sheet") or ""),
            "cells": args.get("cells") or [], "append_rows": args.get("append_rows") or []}


def _m_none(_args: dict) -> dict:
    return {}


def _m_edit(args: dict) -> dict:
    return {"path": _made_file(str(args.get("path") or "")), "title": args.get("title") or "",
            "replace": args.get("replace") or [], "append": args.get("append") or []}


register(ToolSpec(
    name="file_undo_last", capability_category="file",
    description="復原小言最近一次做的檔案變動：把移動、改名、依月份整理過的檔案放回原位，"
                "或把修改過的 Word 文件改回原本的內容。使用者說「復原」「改回來」「剛剛那個不要」時用。"
                "已經丟進資源回收筒的檔案不能用這個，要從資源回收筒還原。",
    parameters_schema={"type": "object", "properties": {}},
    handler=_undo, capability=_available, payload_mapper=_m_none,
    risk_level="low", state=STABLE, has_integration_test=True, domain="file",
))

register(ToolSpec(
    name="document_edit", capability_category="file",
    description="直接修改一份已經存在的 Word 文件（.docx），不另存新檔：改標題、把某段文字換成另一段、"
                "在最後加段落。改之前會自動備份，之後說「復原」就能改回來。使用者說「把剛剛那份的標題改成…」"
                "「把 A 改成 B」時用這個，不要重新做一份。",
    parameters_schema={"type": "object", "required": ["path"], "properties": {
        "path": {"type": "string", "description": "Word 檔完整路徑"},
        "title": {"type": "string", "description": "新的標題（可省略）"},
        "replace": {"type": "array", "description": "要取代的文字（可省略）", "items": {
            "type": "object", "properties": {"old": {"type": "string"}, "new": {"type": "string"}}}},
        "append": {"type": "array", "items": {"type": "string"}, "description": "要加在最後的段落（可省略）"}}},
    handler=_edit_document, capability=_available, payload_mapper=_m_edit,
    risk_level="low", state=STABLE, has_integration_test=True, domain="file",
))

register(ToolSpec(
    name="spreadsheet_edit", capability_category="file",
    description="直接修改一份已經存在的 Excel（.xlsx），不另存新檔：把指定儲存格改成新的值（例：B3 改成 150），"
                "或在最後加幾列。改之前會自動備份，之後說「復原」就能改回來。使用者說「把某某.xlsx 的 B3 改成…」"
                "「在表格最後加一列…」時用這個，不要重新做一份。",
    parameters_schema={"type": "object", "required": ["path"], "properties": {
        "path": {"type": "string", "description": "Excel 檔完整路徑"},
        "sheet": {"type": "string", "description": "工作表名稱（可省略，預設第一個）"},
        "cells": {"type": "array", "description": "要改的儲存格", "items": {
            "type": "object", "required": ["cell", "value"], "properties": {
                "cell": {"type": "string", "description": "儲存格位置，例如 B3"},
                "value": {"type": "string", "description": "新的值（數字會自動存成數字）"}}}},
        "append_rows": {"type": "array", "description": "要加在最後的列", "items": {
            "type": "array", "items": {"type": "string"}}}}},
    handler=_edit_spreadsheet, capability=_available, payload_mapper=_m_edit_spreadsheet,
    risk_level="low", state=STABLE, has_integration_test=True, domain="file",
))
