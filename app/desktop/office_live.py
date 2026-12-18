"""The Excel workbooks and Word documents the owner has OPEN, worked on in place over COM.

spreadsheet_edit / document_edit change a file on disk; with the file open in Excel the
write fails (the file is locked) or Excel overwrites it when the owner saves. This works
on the open copy instead, the way the owner would: cells and formulas written into the
running Excel, words replaced or a paragraph added in the running Word.

Before any change the CURRENT state - unsaved edits included - is copied to
DATA_ROOT/office_backups (Excel: SaveCopyAs; Word: the content copied into a hidden
document saved there). Every write is read back. Saving is only done when asked.

Every COM call runs on one worker thread that initialised COM: COM objects belong to
the thread that made them, and tool calls arrive on different threads.
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Optional

from app import paths
from app.logging_setup import get_logger

logger = get_logger("app.desktop.office_live")

MAX_READ_ROWS = 200
MAX_READ_COLS = 30
MAX_WORD_CHARS = 8000
_CELL_RE = re.compile(r"^\$?[A-Za-z]{1,3}\$?\d{1,7}(?::\$?[A-Za-z]{1,3}\$?\d{1,7})?$")


def _init() -> None:
    import comtypes

    comtypes.CoInitialize()


_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="xiaoyan-office", initializer=_init)


class OfficeError(Exception):
    def __init__(self, reason: str, message: str = ""):
        super().__init__(message or reason)
        self.reason, self.message = reason, message or reason


def _run(fn: Callable[[], Any], timeout: float = 60.0) -> Any:
    return _POOL.submit(fn).result(timeout=timeout)


def _app(prog: str):
    import comtypes.client as cc

    try:
        return cc.GetActiveObject(prog, dynamic=True)
    except Exception:  # noqa: BLE001 - not running is an ordinary answer
        return None


def _backup_dir() -> Path:
    d = paths.DATA_ROOT / "office_backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _stamp() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name)[:80] or "document"


# --- what is open -----------------------------------------------------------------------
def _books(xl) -> list:
    return [xl.Workbooks.Item(i) for i in range(1, int(xl.Workbooks.Count) + 1)] if xl else []


def _docs(wd) -> list:
    return [wd.Documents.Item(i) for i in range(1, int(wd.Documents.Count) + 1)] if wd else []


def _path_of(item) -> str:
    try:
        path = str(item.Path or "")
        return str(Path(path) / str(item.Name)) if path else ""
    except Exception:  # noqa: BLE001
        return ""


def open_documents() -> list[dict]:
    """[{app, name, path, saved, sheets}] for every open workbook and document."""
    def _list():
        out = []
        for wb in _books(_app("Excel.Application")):
            out.append({"app": "excel", "name": str(wb.Name), "path": _path_of(wb), "saved": bool(wb.Saved),
                        "sheets": [str(wb.Worksheets.Item(i).Name) for i in range(1, int(wb.Worksheets.Count) + 1)]})
        for doc in _docs(_app("Word.Application")):
            out.append({"app": "word", "name": str(doc.Name), "path": _path_of(doc), "saved": bool(doc.Saved)})
        return out
    return _run(_list)


def _pick(items: list, name: str, what: str):
    """The open item `name` names (exact, else the one whose name holds it); the only one
    when no name is given. Refused when none or several match - never guessed."""
    if not items:
        raise OfficeError("nothing_open", f"目前沒有開著的 {what}。")
    if not name:
        if len(items) == 1:
            return items[0]
        raise OfficeError("which_document", f"開著 {len(items)} 個 {what}："
                          + "、".join(str(i.Name) for i in items) + "；要說是哪一個。")
    key = name.strip().lower()
    exact = [i for i in items if str(i.Name).lower() in (key, Path(key).name)]
    if exact:
        return exact[0]
    stem = Path(key).stem
    found = [i for i in items if stem and stem in str(i.Name).lower()]
    if len(found) == 1:
        return found[0]
    if not found:
        raise OfficeError("not_open", f"沒有開著叫「{name}」的 {what}；開著的是："
                          + "、".join(str(i.Name) for i in items) + "。")
    raise OfficeError("which_document", f"有 {len(found)} 個名字像「{name}」的 {what}："
                      + "、".join(str(i.Name) for i in found) + "。")


def which_app(document: str) -> str:
    """excel / word for a document name, by extension or by what is open under that name."""
    ext = Path(document or "").suffix.lower()
    if ext in (".xlsx", ".xlsm", ".xls", ".csv"):
        return "excel"
    if ext in (".docx", ".doc", ".docm", ".rtf"):
        return "word"
    names = [(d["app"], d["name"].lower()) for d in open_documents()]
    key = (document or "").strip().lower()
    apps = {a for a, n in names if key and (key == n or key in n)}
    if len(apps) == 1:
        return apps.pop()
    if not key:
        open_apps = {a for a, _ in names}
        if len(open_apps) == 1:
            return open_apps.pop()
    return ""


def full_path(document: str, app: str = "") -> str:
    """The open document's file on disk ("" when never saved / not found)."""
    try:
        app = app or which_app(document)
        for d in open_documents():
            if d["app"] == app and (not document or d["name"].lower() == document.strip().lower()
                                    or Path(document).stem.lower() in d["name"].lower()):
                return d["path"]
    except Exception:  # noqa: BLE001
        return ""
    return ""


def open_as(path) -> str:
    """excel / word when this file is open in Office now, else "". Never raises."""
    try:
        want = str(Path(path).resolve()).lower()
        for d in open_documents():
            if d["path"] and str(Path(d["path"]).resolve()).lower() == want:
                return d["app"]
    except Exception:  # noqa: BLE001 - no Office, nothing open
        return ""
    return ""


# comtypes' late binding reads Value / Address as properties that take arguments (it
# hands back an object, not the cells): Value2 and Address() are used throughout.

# --- Excel ----------------------------------------------------------------------------
def _sheet(wb, sheet: str):
    if not sheet:
        return wb.ActiveSheet
    for i in range(1, int(wb.Worksheets.Count) + 1):
        ws = wb.Worksheets.Item(i)
        if str(ws.Name).strip().lower() == sheet.strip().lower():
            return ws
    raise OfficeError("no_sheet", f"「{wb.Name}」沒有叫「{sheet}」的工作表。")


def _plain(v):
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v if v is None or isinstance(v, (int, float, str, bool)) else str(v)


def _rows(value) -> list[list]:
    if not isinstance(value, (tuple, list)):
        return [[_plain(value)]]
    return [[_plain(c) for c in (r if isinstance(r, (tuple, list)) else (r,))] for r in value]


def excel_read(document: str = "", sheet: str = "", cells: str = "") -> dict:
    def _read():
        wb = _pick(_books(_app("Excel.Application")), document, "Excel 活頁簿")
        ws = _sheet(wb, sheet)
        if cells:
            if not _CELL_RE.match(cells.strip()):
                raise OfficeError("bad_cells", f"「{cells}」不是儲存格位置（例如 A1 或 A1:C10）。")
            rng = ws.Range(cells.strip())
        else:
            used = ws.UsedRange
            rows = min(int(used.Rows.Count), MAX_READ_ROWS)
            cols = min(int(used.Columns.Count), MAX_READ_COLS)
            rng = ws.Range(used.Cells(1, 1), used.Cells(rows, cols))
        return {"document": str(wb.Name), "sheet": str(ws.Name), "address": str(rng.Address()).replace("$", ""),
                "rows": _rows(rng.Value2)[:MAX_READ_ROWS], "path": _path_of(wb), "saved": bool(wb.Saved)}
    return _run(_read)


def _number(v):
    if isinstance(v, str):
        s = v.strip().replace(",", "")
        if re.fullmatch(r"-?\d+(?:\.\d+)?", s):
            return float(s) if "." in s else int(s)
    return v


def excel_write(document: str = "", sheet: str = "", cells: Optional[dict] = None,
                append_rows: Optional[list] = None, save: bool = False) -> dict:
    cells = dict(cells or {})
    append_rows = [list(r) for r in (append_rows or []) if isinstance(r, (list, tuple))]
    for ref in cells:
        if not _CELL_RE.match(str(ref).strip()) or ":" in str(ref):
            raise OfficeError("bad_cells", f"「{ref}」不是單一儲存格位置（例如 B3）。")
    if not cells and not append_rows:
        raise OfficeError("nothing_to_write", "沒有要寫的內容。")

    def _write():
        wb = _pick(_books(_app("Excel.Application")), document, "Excel 活頁簿")
        ws = _sheet(wb, sheet)
        backup = _backup_dir() / f"{_safe_name(Path(str(wb.Name)).stem)}_{_stamp()}.xlsx"
        wb.SaveCopyAs(str(backup))
        if not backup.exists():
            raise OfficeError("backup_failed", "備份沒有成功，所以沒有動這份活頁簿。")
        written = []
        for ref, value in cells.items():
            rng = ws.Range(str(ref).strip())
            if isinstance(value, str) and value.startswith("="):
                rng.Formula = value
                ok = str(rng.Formula) == value
            else:
                rng.Value2 = _number(value)
                ok = _plain(rng.Value2) == _plain(_number(value)) or str(rng.Value2) == str(value)
            written.append({"cell": str(ref).upper(), "now": _plain(rng.Value2), "ok": bool(ok)})
        if append_rows:
            used = ws.UsedRange
            last = int(used.Row) + int(used.Rows.Count) - 1
            empty = int(ws.Application.WorksheetFunction.CountA(ws.Rows(last))) == 0
            row = last if empty and last == 1 else last + 1
            for values in append_rows:
                for c, value in enumerate(values, 1):
                    cell = ws.Cells(row, c)
                    if isinstance(value, str) and value.startswith("="):
                        cell.Formula = value
                    else:
                        cell.Value2 = _number(value)
                got = [_plain(ws.Cells(row, c).Value2) for c in range(1, len(values) + 1)]
                written.append({"row": row, "now": got,
                                "ok": all(str(g) == str(_plain(_number(v))) or str(v).startswith("=")
                                          for g, v in zip(got, values))})
                row += 1
        saved = False
        if save:
            if not _path_of(wb):
                raise OfficeError("never_saved", "這份活頁簿還沒存過檔，要先決定存在哪裡；內容已經寫進去了。")
            wb.Save()
            saved = bool(wb.Saved)
        return {"document": str(wb.Name), "sheet": str(ws.Name), "backup": str(backup),
                "written": written, "saved": saved, "path": _path_of(wb)}
    return _run(_write)


# --- Word -----------------------------------------------------------------------------
# Word's text marks the end of a table cell with \r\x07. Shown to the model as a tab (it
# had been an invisible BEL the model wrote back as \t, and 「管 理 費\t無」 - two cells -
# was never found, 2026-11-20).
_CELL_END = "\r\x07"
# What may stand between two characters inside one paragraph / cell: spaces and tabs.
# Forms lay words out as 「管 理 費」; the model writes 「管理費」 or 「管 理 費 無」.
_GAP = "[ \\t\u3000\xa0]*"


def _readable(text: str) -> str:
    return str(text or "").replace(_CELL_END, "\t").replace("\x07", "").replace("\r", "\n")


def _found_as(text: str, find: str) -> tuple[str, str]:
    """(the words as they stand in the document, why not found).

    Exact first; then the same characters with any spacing between them, inside one
    paragraph or cell. Text that runs across two table cells is named as such - one
    replacement cannot span cells - so the model changes each cell on its own."""
    if find in text:
        return find, ""
    chars = [c for c in find if not c.isspace()]
    if not chars:
        return "", ""
    m = re.search(_GAP.join(re.escape(c) for c in chars), text)
    if m:
        return m.group(0), ""
    if re.search("[\\s\x07]*".join(re.escape(c) for c in chars), text):
        return "", "cells"
    return "", ""


def _find_text(s: str) -> str:
    """Word's Find syntax: ^ is its escape, ^t a tab."""
    return s.replace("^", "^^").replace("\t", "^t")


def _as_typed(s: str) -> str:
    """What goes into the document: a line break - real or the two characters \\n the
    model sometimes writes - is a new paragraph (\\r in Word)."""
    return re.sub(r"\r\n|\r|\n|\\n", "\r", str(s or ""))


def word_read(document: str = "") -> dict:
    def _read():
        doc = _pick(_docs(_app("Word.Application")), document, "Word 文件")
        text = _readable(doc.Content.Text)
        return {"document": str(doc.Name), "text": text[:MAX_WORD_CHARS], "truncated": len(text) > MAX_WORD_CHARS,
                "paragraphs": int(doc.Paragraphs.Count), "path": _path_of(doc), "saved": bool(doc.Saved)}
    return _run(_read)


def _word_backup(wd, doc) -> Path:
    """The content as it is now, unsaved edits included, in a hidden copy saved aside."""
    backup = _backup_dir() / f"{_safe_name(Path(str(doc.Name)).stem)}_{_stamp()}.docx"
    copy = wd.Documents.Add("", False, 0, False)
    try:
        copy.Content.FormattedText = doc.Content.FormattedText
        copy.SaveAs2(str(backup), 16)                     # wdFormatDocumentDefault
    finally:
        copy.Close(0)                                       # wdDoNotSaveChanges
    return backup


def word_edit(document: str = "", replace: Optional[list] = None, append: str = "",
              save: bool = False) -> dict:
    pairs = [(str(p.get("find") or ""), str(p.get("with") if p.get("with") is not None else ""))
             for p in (replace or []) if isinstance(p, dict) and p.get("find")]
    if not pairs and not append:
        raise OfficeError("nothing_to_write", "沒有要改的內容。")

    def _edit():
        wd = _app("Word.Application")
        doc = _pick(_docs(wd), document, "Word 文件")
        before = str(doc.Content.Text or "")
        todo, already, missing, across = [], [], [], []
        for find, new in pairs:
            found, why = _found_as(before, find)
            if found:
                todo.append((found, new))
            elif new.strip() and _found_as(before, _as_typed(new).split("\r")[0])[0]:
                already.append(find)       # done by an earlier call: the new words are there
            elif why == "cells":
                across.append(find)
            else:
                missing.append(find)
        if missing or across:
            parts = []
            if missing:
                parts.append("文件裡找不到：" + "、".join(f"「{m}」" for m in missing))
            if across:
                parts.append("、".join(f"「{m}」" for m in across)
                             + " 跨了表格的兩格，一次只能改一格裡的字，要分開改")
            if already:
                parts.append("、".join(f"「{m}」" for m in already) + " 已經是新的內容了")
            raise OfficeError("not_in_document", "；".join(parts) + "；這次什麼都沒改。")
        if not (todo or append):
            # Everything asked for is already in the document (an earlier call did it).
            return {"document": str(doc.Name), "backup": "", "appended": False, "verified": True,
                    "saved": False, "path": _path_of(doc),
                    "changes": [{"find": f, "with": "", "times": 0, "already": True} for f in already]}
        backup = _word_backup(wd, doc)
        if not backup.exists():
            raise OfficeError("backup_failed", "備份沒有成功，所以沒有動這份文件。")
        changes = []
        for found, new in todo:
            count = before.count(found)
            typed = _as_typed(new)
            rng = doc.Content
            rng.Find.ClearFormatting()
            rng.Find.Replacement.ClearFormatting()
            # FindText, MatchCase, MatchWholeWord, MatchWildcards, MatchSoundsLike,
            # MatchAllWordForms, Forward, Wrap(wdFindStop=0), Format, ReplaceWith, Replace(all=2)
            replacement = _find_text(typed).replace("\r", "^p")
            if len(replacement) <= 255:
                rng.Find.Execute(_find_text(found), True, False, False, False, False, True, 0, False,
                                 replacement, 2)
            else:
                # Word's ReplaceWith takes 255 characters: longer words are put in place
                # occurrence by occurrence, searching on after each one.
                for _ in range(count):
                    if not rng.Find.Execute(_find_text(found), True, False, False, False, False, True,
                                            0, False, "", 0):
                        break
                    rng.Text = typed
                    rng.Collapse(0)                      # wdCollapseEnd
            changes.append({"find": found, "with": new, "times": count})
        for find in already:
            changes.append({"find": find, "with": "", "times": 0, "already": True})
        if append:
            doc.Content.InsertParagraphAfter()
            doc.Content.InsertAfter(_as_typed(append))
        after = str(doc.Content.Text or "")
        # The old words are gone - unless the new words hold them, however spaced.
        ok = (all(not _found_as(after, f)[0] or (n and _found_as(n, f)[0]) for f, n in todo)
              and all(not n.strip() or _found_as(after, _as_typed(n).split("\r")[0])[0] for _, n in todo)
              and (not append or _as_typed(append).strip() in after))
        saved = False
        if save:
            if not _path_of(doc):
                raise OfficeError("never_saved", "這份文件還沒存過檔，要先決定存在哪裡；內容已經改好了。")
            doc.Save()
            saved = bool(doc.Saved)
        return {"document": str(doc.Name), "backup": str(backup), "changes": changes,
                "appended": bool(append), "verified": bool(ok), "saved": saved, "path": _path_of(doc)}
    return _run(_edit)
