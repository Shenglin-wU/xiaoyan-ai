"""Office 文件產生工具 — 產出真正可下載的檔案(先做 Excel;Word/PPT 隨後)。

檔案存到 DATA_ROOT/artifacts/generated,handler 回傳 data.local_path + mime,
由 loop._track_artifacts 註冊成可下載 Artifact(絕不回 base64)。內容是真的寫出來的;
寫檔失敗誠實回報,絕不假裝成功(§never fake success)。
"""
from __future__ import annotations

import os
import re
import time
from html import escape
from pathlib import Path

from app import paths
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
_PDF_MIME = "application/pdf"


def _xlsx_available() -> bool:
    try:
        import openpyxl  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _docx_available() -> bool:
    try:
        import docx  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _pptx_available() -> bool:
    try:
        import pptx  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _pdf_available() -> bool:
    try:
        import reportlab  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        pass
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _out_dir() -> Path:
    d = paths.ARTIFACTS_PATH / "generated"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _fresh(target: Path) -> Path:
    """A path that does not already exist, versioned _1, _2 … on collision.

    These tools built a filename from the title and saved straight onto it, so asking
    for the same document twice silently destroyed the first one — and when the safety
    layer caught the overwrite it stopped the task to ask permission for the very thing
    the user had just requested. file_write has auto-versioned since it was written;
    the same rule is reused here rather than restated.
    """
    from app.files.service import _versioned

    return _versioned(target)


def _safe_name(title: str, ext: str) -> str:
    # 「台南一日遊_短影音.mp4」 as a title came out 「…短影音.mp4_1791255197.mp4」.
    title = re.sub(rf"\.{re.escape(ext)}$", "", (title or "").strip(), flags=re.I)
    base = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", title) or "小言表格"
    return f"{base[:60]}_{int(time.time())}.{ext}"


# Characters XML 1.0 cannot hold. One \x0c (a page break pasted from a PDF) or \x0b
# (Word's line break in copied text) made the whole .docx / .xlsx fail with an
# opaque ValueError / IllegalCharacterError. \t \n \r are legal and kept.
_XML_ILLEGAL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")
_LINE_BREAK_CONTROLS = "\x0b\x0c"


def _xml_safe(text: str) -> tuple[str, int]:
    """(text fit for an Office file, how many characters were DROPPED).
    A vertical tab / form feed becomes a line break (its meaning); anything else
    XML cannot hold is removed and counted, so the reply can say so."""
    if not isinstance(text, str) or not _XML_ILLEGAL_RE.search(text):
        return text, 0
    dropped = 0

    def fix(m: "re.Match") -> str:
        nonlocal dropped
        if m.group(0) in _LINE_BREAK_CONTROLS:
            return "\n"
        dropped += 1
        return ""

    return _XML_ILLEGAL_RE.sub(fix, text), dropped


class _Cleaned:
    """Counts characters dropped by _xml_safe across one document."""

    def __init__(self) -> None:
        self.dropped = 0

    def __call__(self, text) -> str:
        out, n = _xml_safe(str(text))
        self.dropped += n
        return out

    def note(self) -> str:
        return (f"（內容裡有 {self.dropped} 個無法寫入檔案的控制字元，已移除。）"
                if self.dropped else "")


_INT_RE = re.compile(r"-?(?:0|[1-9][0-9]*)")
_DEC_RE = re.compile(r"-?(?:0|[1-9][0-9]*)[.][0-9]+")
_GROUPED_RE = re.compile(r"-?[1-9][0-9]{0,2}(?:,[0-9]{3})+(?:[.][0-9]+)?")
_MAX_EXACT_DIGITS = 15          # Excel keeps 15 significant digits; more are rounded away


class Formula(str):
    """A string the CALLER marked as an Excel formula. A plain string that happens
    to start with 「=」 (「=== 小計 ===」) is text."""


def _is_formula_request(value) -> bool:
    return isinstance(value, dict) and isinstance(value.get("formula"), str)


def _cell(value):
    """What goes into a spreadsheet cell.

    「90」 is a number: written as text, a score column could not be summed and
    showed the little green corner in WPS and Excel. But only a string that IS a
    number becomes one - a phone 0912345678, a 統編 12345678, a 20-digit account,
    「1,2,3」 and 「3,5」 are identifiers or lists, and turning them into numbers
    lost the leading zero, the digits past the 15th, or the commas.
    A full date is a date. A formula only when the caller asked for one
    ({"formula": "=SUM(B2:B5)"}); any other string starting with 「=」 stays text.
    """
    if _is_formula_request(value):
        f = value["formula"].strip()
        if not f.startswith("="):
            f = "=" + f
        return Formula(f) if not f.startswith("==") else f
    if isinstance(value, str):
        value, _ = _xml_safe(value)
        plain = value.strip()
        number = None
        if _INT_RE.fullmatch(plain) or _DEC_RE.fullmatch(plain):
            number = plain
        elif _GROUPED_RE.fullmatch(plain):
            number = plain.replace(",", "")
        if number is not None and sum(ch.isdigit() for ch in number) <= _MAX_EXACT_DIGITS:
            return float(number) if "." in number else int(number)
        # A date is a date: 「2026/9/1」 was written as text, so the column sorted as
        # text and could not be filtered by date. Only a full year-month-day is read.
        m = re.fullmatch(r"(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})", plain)
        if m:
            from datetime import date

            try:
                return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return value
    return value


def _put(ws, row: int, col: int, value):
    """Write one cell. A string is ALWAYS stored as text - openpyxl would otherwise
    turn anything starting with 「=」 into a formula - unless _cell marked it one."""
    v = _cell(value)
    if isinstance(v, (list, tuple, dict, set)):
        v = str(v)
    cell = ws.cell(row=row, column=col, value=v)
    if isinstance(v, str) and not isinstance(v, Formula):
        cell.data_type = "s"
    return cell


_SHEET_NAME_BAD_RE = re.compile(r"[\[\]:*?/\\]")


def _sheet_title(name: str) -> str:
    """Excel refuses []:*?/\\ in a sheet name and names over 31 characters."""
    cleaned = _SHEET_NAME_BAD_RE.sub("_", _xml_safe(str(name))[0]).strip("'")
    return cleaned[:31] or "工作表"


_FOLDER_WORD = re.compile(r"\s*(?:資料夾|文件夾|檔案夾|folder)$", re.IGNORECASE)


def _existing_folder_meant(target: Path) -> Path:
    """「存到桌面的剪影片資料夾」 names the folder 剪影片 and the word 資料夾 - the
    model passed …\\剪影片資料夾\\x.mp4 and a second, new folder appeared beside the
    owner's own. When the named folder does not exist but the same name without the
    folder word does, that existing folder is the one meant."""
    parent = target.parent
    if parent.is_dir() or not _FOLDER_WORD.search(parent.name):
        return target
    meant = parent.with_name(_FOLDER_WORD.sub("", parent.name))
    return meant / target.name if meant.name and meant.is_dir() else target


_FULL_PATH_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")


def path_in_name(path: str, name: str) -> tuple[str, str]:
    """(where, name) when the model put the whole place in the NAME. 「存到下載的小言作品」
    came as name=C:\\Users\\…\\Downloads\\小言作品\\薪和院精選短影音.mp4 with no path; the
    slashes became underscores, the film went beside its photos, and the reply said it was
    in 小言作品 (free-key stability check, 2026-11-03)."""
    path, name = str(path or "").strip(), str(name or "").strip()
    if not path and _FULL_PATH_RE.match(name):
        return name, Path(name).stem
    return path, name


def _office_target(payload: dict, title: str, ext: str):
    """Where an office file goes: the path the user named (in an authorized folder),
    else the output folder. Never overwrites. None means the named place is not one
    小言 may write to.

    One rule for all four formats. The spreadsheet and Word tools had it; the slide
    and PDF tools did not - PDF even advertised `path` and then dropped it - so
    「做一份簡報，存到文件資料夾，檔名 夜市.pptx」 was saved in the output folder as
    台灣夜市簡介_1789359886.pptx and the reply named a file that did not exist.
    """
    from app.files import workspace_policy

    wanted, title = path_in_name(str(payload.get("path") or ""), title)
    if not wanted:
        return _fresh(_out_dir() / _safe_name(title, ext))
    target = Path(wanted)
    # A folder named instead of a file. 「存到我的桌面」 arrived as path=…\Desktop and
    # became …\example\Desktop.mp4 - outside the Desktop, so it was refused; …\Videos\小言作品
    # became a file called 小言作品.mp4 next to the folder. A path with no extension, or
    # one that is a folder, is where the file goes; the file is named from the title.
    if wanted.endswith(("\\", "/")) or target.is_dir() or not target.suffix:
        base = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", re.sub(rf"\.{re.escape(ext)}$", "", (title or "").strip(),
                                                         flags=re.I)) or "小言作品"
        target = target / f"{base[:60]}.{ext}"      # a clash is versioned by _fresh below
    if target.suffix.lower() != "." + ext:
        target = target.with_name(target.name + "." + ext) if target.suffix.lower() not in (
            ".xlsx", ".docx", ".pdf", ".pptx") else target.with_suffix("." + ext)
    target = _existing_folder_meant(target)
    if not target.is_absolute() or not workspace_policy.can_create_new(str(target)):
        return None
    from app.files import protected_folders

    # Windows' ransomware protection may refuse the folder (Pictures, Videos,
    # Documents…): then the file goes to Downloads\小言作品 and _where says why.
    return protected_folders.place(_fresh(target) if target.parent.is_dir() else target)


def _where(path: Path) -> str:
    """The saved location, said in full so a reply cannot name a different one -
    and, when Windows kept it out of the folder asked for, why."""
    from app.files import protected_folders

    note = protected_folders.note_for(path)
    return f"{path.name}（存在 {path.parent}）" + (f"。{note}" if note else "")


def _spreadsheet_target(payload: dict):
    """「存到桌面，檔名 X.xlsx」 used to be written to the output folder under a
    timestamped name, then searched for across 120,000 items and copied."""
    return _office_target(payload, payload.get("title") or "小言表格", "xlsx")


def _filled_extent(openpyxl, path: Path) -> list[tuple[str, int, int]]:
    """Per sheet of a saved workbook: (name, last row holding something, cells holding something)."""
    back = openpyxl.load_workbook(str(path), read_only=True)
    try:
        out = []
        for name in back.sheetnames:
            last = filled = 0
            for r, row in enumerate(back[name].iter_rows(values_only=True), start=1):
                n = sum(1 for v in row if v is not None and v != "")
                if n:
                    last, filled = r, filled + n
            out.append((name, last, filled))
        return out
    finally:
        back.close()


def _create_spreadsheet(payload: dict) -> ToolResult:
    try:
        import openpyxl
        from openpyxl.styles import Font
    except Exception:  # noqa: BLE001
        return results.fail("dependency_missing", "openpyxl 未安裝，無法產生 Excel。")

    sheets = payload.get("sheets") or []
    if not sheets and (payload.get("headers") or payload.get("rows")):
        sheets = [{"name": payload.get("sheet_name") or "工作表1",
                   "headers": payload.get("headers") or [],
                   "rows": payload.get("rows") or []}]
    if not sheets:
        return results.fail("empty_content",
                            "沒有可寫入的內容（需要 sheets，或 headers/rows）。")

    cleaned = _Cleaned()
    try:
        wb = openpyxl.Workbook()
        wb.remove(wb.active)                       # 移除預設空白表
        charted = False
        total_rows = 0                             # data rows that hold something
        expected: list[tuple[str, int, int]] = []  # (sheet, last filled row, filled cells)
        for i, sh in enumerate(sheets):
            ws = wb.create_sheet(title=_sheet_title(sh.get("name") or f"工作表{i + 1}"))
            r = last = filled = 0
            headers = sh.get("headers") or []
            if headers:
                r = 1
                for c, h in enumerate(headers, start=1):
                    text = cleaned("" if h is None else h)
                    if text == "":
                        continue
                    cell = ws.cell(row=1, column=c, value=text)
                    cell.data_type = "s"           # a header is a label, never a formula
                    cell.font = Font(bold=True)
                    filled += 1
                    last = 1
                ws.freeze_panes = "A2"             # 標題列捲動時留在上面，當範本才好用
            for row in (sh.get("rows") or []):
                r += 1
                any_value = False
                for c, v in enumerate(row if isinstance(row, (list, tuple)) else [row], start=1):
                    if isinstance(v, str):
                        v = cleaned(v)
                    if v is None or v == "":
                        continue
                    _put(ws, r, c, v)
                    filled += 1
                    any_value = True
                if any_value:
                    last = r
                    total_rows += 1
            expected.append((ws.title, last, filled))
            if i == 0 and payload.get("chart") and headers and last >= 2:
                charted = _add_chart(ws, payload["chart"], last, len(headers))
            for col in ws.columns:                 # 粗略自動欄寬
                width = min(48, max(10, max((len(str(c.value)) for c in col if c.value is not None),
                                            default=10) + 2))
                ws.column_dimensions[col[0].column_letter].width = width
        path = _spreadsheet_target(payload)
        if path is None:
            return results.fail("path_not_in_authorized_workspace",
                                "這個位置不在你授權的工作區內，我不能存到那裡。")
        wb.save(str(path))
    except Exception as e:  # noqa: BLE001
        return results.fail("write_failed", f"產生 Excel 失敗：{type(e).__name__}")

    if not path.exists() or path.stat().st_size == 0:
        return results.fail("write_failed", "檔案未成功寫出。")
    size = path.stat().st_size
    # Read it back: a file that exists is not a file that holds what was asked for.
    # 「記帳表，有日期和金額兩欄」 came back as 「共 0 列資料」 and the reply called it done
    # without saying it was an empty template. What is compared is what was WRITTEN -
    # per sheet, the last row holding something and how many cells hold something -
    # so an empty sheet or a trailing empty row is not a failure.
    try:
        got = _filled_extent(openpyxl, path)
    except Exception as e:  # noqa: BLE001
        return results.fail("verification_failed",
                            f"寫出的 Excel 讀不回來：{type(e).__name__}。檔案仍留在 {path}，"
                            "但不能確定內容完整。", data={"kept_path": str(path)})
    if got != expected:
        return results.fail("verification_failed",
                            f"寫出的 Excel 讀回來的內容和要寫的不一致（寫入 {expected}，讀回 {got}）。"
                            f"檔案仍留在 {path}，但內容可能不完整，不能當成已完成。",
                            data={"kept_path": str(path)})
    read_rows = total_rows
    header_rows = sum(1 for sh in sheets if any(h not in (None, "") for h in (sh.get("headers") or [])))
    if total_rows == 0 and header_rows:
        heads = "、".join(str(h) for sh in sheets for h in (sh.get("headers") or []))[:60]
        summary = (f"已產生 Excel 空白範本：{path.name}（只有標題列：{heads}，還沒有資料列；"
                   "跟使用者說清楚這是空白範本）。")
    elif total_rows == 0:
        summary = f"已產生 Excel：{path.name}，但裡面沒有任何內容（沒有標題也沒有資料列）。"
    else:
        summary = f"已產生 Excel：{path.name}（{len(sheets)} 個工作表、共 {total_rows} 列資料）。"
    summary += cleaned.note()
    evidence = [f"file_written:{size}bytes", f"rows_read_back:{read_rows}"]
    chart_ok = None
    if payload.get("chart"):
        chart_ok = bool(charted) and _chart_in_file(path)
        if chart_ok:
            summary += "第一個工作表裡附了一張圖表。"
            evidence.append("chart_written")
        else:
            summary += ("圖表沒有畫成（需要有欄位標題和至少一列數據，A 欄放類別、其他欄放純數字，"
                        "像 120 而不是「120 萬」）；表格本身已經存好。")
    return results.ok(
        summary,
        {"local_path": str(path), "mime_type": _XLSX_MIME, "artifact_type": "file",
         "filename": path.name, "sheet_count": len(sheets), "row_count": total_rows,
         **({"chart": chart_ok} if chart_ok is not None else {})},
        executed=True, verified=True, verification_evidence=evidence)


def _m_spreadsheet(args: dict) -> dict:
    return {"title": args.get("title"), "sheets": args.get("sheets"),
            "headers": args.get("headers"), "rows": args.get("rows"),
            "sheet_name": args.get("sheet_name"), "path": args.get("path"),
            "chart": args.get("chart")}


# 「把這三個月的營收做成圖表」 had nowhere to go: the image route answered 「你想做什麼樣
# 的圖？例如一隻在海邊的貓」, and no tool could draw a chart from numbers. A chart is
# drawn from the first sheet: column A is the categories, the other columns the series.
def _add_chart(ws, spec, last_row: int, ncols: int) -> bool:
    from openpyxl.chart import BarChart, LineChart, PieChart, Reference
    from openpyxl.utils import get_column_letter

    spec = spec if isinstance(spec, dict) else {"type": str(spec)}
    # Values written as 「120 萬」 stay text, and a chart over text is an empty frame that
    # was reported as 「附了一張圖表」. No number to plot, no chart.
    numbers = sum(1 for row in ws.iter_rows(min_row=2, max_row=last_row, min_col=2,
                                            max_col=max(2, ncols), values_only=True)
                  for v in row if isinstance(v, (int, float)) and not isinstance(v, bool))
    if not numbers:
        return False
    kind = str(spec.get("type") or "bar").lower()
    chart = {"line": LineChart, "pie": PieChart}.get(kind, BarChart)()
    chart.title = str(spec.get("title") or ws.title)
    data = Reference(ws, min_col=2, max_col=max(2, ncols if kind != "pie" else 2),
                     min_row=1, max_row=last_row)
    chart.add_data(data, titles_from_data=True)
    chart.set_categories(Reference(ws, min_col=1, min_row=2, max_row=last_row))
    ws.add_chart(chart, f"{get_column_letter(ncols + 2)}2")
    return True


def drawings_in(path: Path) -> list[str]:
    """What openpyxl would drop if this workbook were loaded and saved again: it does not
    read charts, pictures, shapes or pivot tables back, so an edit made through it
    silently removed them (review, 2026-10-21). [] when there are none."""
    import zipfile

    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
    except (OSError, zipfile.BadZipFile):
        return []
    found = []
    for part, said in (("xl/charts/", "圖表"), ("xl/media/", "圖片"), ("xl/drawings/", "圖案"),
                       ("xl/pivotTables/", "樞紐分析表")):
        if any(n.startswith(part) for n in names) and said not in found:
            found.append(said)
    if "圖案" in found and len(found) > 1:
        found.remove("圖案")          # a chart or a picture lives in a drawing too
    return found


def _chart_in_file(path: Path) -> bool:
    """openpyxl drops charts when it reads a file back, so the saved package is opened."""
    import zipfile

    try:
        with zipfile.ZipFile(path) as z:
            return any(n.startswith("xl/charts/chart") for n in z.namelist())
    except (OSError, zipfile.BadZipFile):
        return False


_SPREADSHEET_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "檔名／表格標題（會成為下載檔名）"},
        "path": {"type": "string", "description": "要存到的完整路徑（可省略）；使用者指定位置或檔名時用，例如桌面上的「成績.xlsx」的完整路徑"},
        "sheets": {
            "type": "array",
            "description": "一個或多個工作表",
            "items": {"type": "object", "properties": {
                "name": {"type": "string", "description": "工作表名稱"},
                "headers": {"type": "array", "items": {"type": "string"},
                            "description": "欄位標題列"},
                "rows": {"type": "array", "items": {"type": "array"},
                         "description": ("資料列，每列是一個陣列；要放公式時寫成 "
                                         "{\"formula\": \"=SUM(B2:B5)\"}")}}},
        },
        "headers": {"type": "array", "items": {"type": "string"},
                    "description": "單一工作表時的欄位標題（sheets 的簡化寫法）"},
        "rows": {"type": "array", "items": {"type": "array"},
                 "description": ("單一工作表時的資料列。電話、統編、帳號等以 0 開頭或很長的號碼會保留成文字；"
                                 "要放公式時寫成 {\"formula\": \"=SUM(B2:B5)\"}，一般以 = 開頭的字會當文字")},
        "sheet_name": {"type": "string", "description": "單一工作表時的表名"},
        "chart": {"type": "object",
                  "description": ("要做成圖表時給這個：在第一個工作表畫圖，A 欄是類別（例如月份），"
                                  "其他欄是數值（要給數字，不要帶單位文字）"),
                  "properties": {"type": {"type": "string", "enum": ["bar", "line", "pie"],
                                          "description": "bar 長條圖、line 折線圖、pie 圓餅圖"},
                                 "title": {"type": "string", "description": "圖表標題"}}},
    },
}


def _document_target(payload: dict, title: str):
    """The Word file's path: where the user asked, else the output folder.

    「做成 Word 行程表，存到文件資料夾，檔名 台北一日遊.docx」 came out in the output
    folder as 台北一日遊行程表 (2026_09_13)_1789188079.docx - the same detour the
    spreadsheet had. Never overwrites; authorized folders only.
    """
    return _office_target(payload, title, "docx")


CJK_FONT = "Microsoft JhengHei"


def _use_cjk_fonts(doc) -> None:
    """Name an East Asian font on every text style.

    python-docx's template leaves the theme's East Asian font EMPTY; Word falls
    back by script, WPS does not, and a report opened in WPS showed every Chinese
    character as an empty box.
    """
    from docx.oxml.ns import qn
    from docx.shared import RGBColor

    for style in doc.styles:
        if style.type != 1:          # paragraph styles only (WD_STYLE_TYPE.PARAGRAPH)
            continue
        try:
            rpr = style.element.get_or_add_rPr()
            fonts = rpr.find(qn("w:rFonts"))
            if fonts is None:
                fonts = rpr.makeelement(qn("w:rFonts"), {})
                rpr.append(fonts)
            for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
                fonts.attrib.pop(qn(attr), None)
            for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
                fonts.set(qn(attr), CJK_FONT)
        except Exception:  # noqa: BLE001 - a style we cannot touch keeps its own font
            continue
    try:
        doc.styles["Title"].font.color.rgb = RGBColor(0x0B, 0x1F, 0x3A)
    except Exception:  # noqa: BLE001
        pass


def _create_document(payload: dict) -> ToolResult:
    try:
        from docx import Document
    except Exception:  # noqa: BLE001
        return results.fail("dependency_missing", "python-docx 未安裝，無法產生 Word。")

    title = (payload.get("title") or "").strip()
    blocks = payload.get("blocks") or []
    if not title and not blocks and not payload.get("body"):
        return results.fail("empty_content", "沒有可寫入的內容（需要 title 或 blocks/body）。")
    # 純文字 body 的簡化寫法:每段換行成一段落
    if not blocks and payload.get("body"):
        blocks = [{"type": "paragraph", "text": ln}
                  for ln in str(payload["body"]).split("\n") if ln.strip()]
    # The model often repeats the title as the first block; live, every document
    # opened with 「會議記錄」 twice.
    if title and blocks and str(blocks[0].get("text", "")).strip() == title:
        blocks = blocks[1:]
    cleaned = _Cleaned()
    try:
        doc = Document()
        _use_cjk_fonts(doc)
        if title:
            doc.add_heading(cleaned(title), level=0)
        n = 0
        for b in blocks:
            t = (b.get("type") or "paragraph").lower()
            txt = cleaned(b.get("text", ""))
            if t == "heading":
                doc.add_heading(txt, level=min(max(int(b.get("level", 1) or 1), 1), 4))
            elif t in ("bullet", "list"):
                doc.add_paragraph(txt, style="List Bullet")
            elif t in ("number", "ordered"):
                doc.add_paragraph(txt, style="List Number")
            else:
                doc.add_paragraph(txt)
            n += 1
        path = _document_target(payload, title or "小言文件")
        if path is None:
            return results.fail("path_not_in_authorized_workspace",
                                "這個位置不在你授權的工作區內，我不能存到那裡。")
        doc.save(str(path))
    except Exception as e:  # noqa: BLE001
        return results.fail("write_failed", f"產生 Word 失敗：{type(e).__name__}")
    if not path.exists() or path.stat().st_size == 0:
        return results.fail("write_failed", "檔案未成功寫出。")
    size = path.stat().st_size
    # A title and nothing under it is not the document that was asked for: an empty
    # résumé was reported 「已產生 Word 文件（0 個段落）」 and handed over as done.
    empty = n == 0
    note = "注意：這份文件只有標題、沒有內文。" if empty else ""
    return results.ok(
        f"已產生 Word 文件：{path.name}（{n} 個段落）。{note}{cleaned.note()}",
        {"local_path": str(path), "mime_type": _DOCX_MIME, "artifact_type": "file",
         "filename": path.name, "block_count": n},
        executed=True, verified=not empty, verification_evidence=[f"file_written:{size}bytes"])


def _blocks_from_payload(payload: dict) -> tuple[str, list[dict]]:
    title = (payload.get("title") or "").strip()
    blocks = payload.get("blocks") or []
    if not blocks and payload.get("body"):
        blocks = [{"type": "paragraph", "text": ln}
                  for ln in str(payload["body"]).split("\n") if ln.strip()]
    return title, blocks


def _html_from_blocks(title: str, blocks: list[dict]) -> str:
    parts = []
    if title:
        parts.append(f"<h1>{escape(title)}</h1>")
    open_list = ""        # consecutive list items share ONE <ul>/<ol>, so numbering runs on
    for b in blocks:
        t = (b.get("type") or "paragraph").lower()
        txt = escape(str(b.get("text", "")))
        if not txt:
            continue
        tag = "ul" if t in ("bullet", "list") else "ol" if t in ("number", "ordered") else ""
        if open_list and tag != open_list:
            parts.append(f"</{open_list}>")
            open_list = ""
        if tag:
            if not open_list:
                parts.append(f"<{tag}>")
                open_list = tag
            parts.append(f"<li>{txt}</li>")
        elif t == "heading":
            level = min(max(int(b.get("level", 2) or 2), 2), 4)
            parts.append(f"<h{level}>{txt}</h{level}>")
        else:
            parts.append(f"<p>{txt}</p>")
    if open_list:
        parts.append(f"</{open_list}>")
    body = "\n".join(parts) or "<p></p>"
    return f"""<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<style>
@page {{ size: A4; margin: 18mm 16mm; }}
body {{
  font-family: "Microsoft JhengHei", "Noto Sans CJK TC", "PingFang TC", Arial, sans-serif;
  color: #111827; line-height: 1.72; font-size: 11.5pt;
}}
h1 {{ font-size: 22pt; margin: 0 0 18px; color: #0f172a; }}
h2 {{ font-size: 16pt; margin: 18px 0 8px; color: #111827; }}
h3, h4 {{ font-size: 13pt; margin: 14px 0 6px; color: #1f2937; }}
p {{ margin: 0 0 9px; }}
ul, ol {{ margin: 0 0 9px 22px; padding: 0; }}
li {{ margin: 0 0 5px; }}
</style>
</head>
<body>{body}</body>
</html>"""



def _wrap_pdf_text(text: str, max_units: int = 42) -> list[str]:
    """Wrap mixed Traditional Chinese/ASCII text without external layout code."""
    lines: list[str] = []
    current = ""
    units = 0.0
    for ch in str(text):
        if ch in "\r\n":
            if current:
                lines.append(current)
            current = ""
            units = 0.0
            continue
        width = 0.55 if ord(ch) < 128 else 1.0
        if current and units + width > max_units:
            lines.append(current)
            current = ch
            units = width
        else:
            current += ch
            units += width
    if current:
        lines.append(current)
    return lines or [""]


def _traditional_cid_font(UnicodeCIDFont):
    """MSung-Light (Adobe-CNS1, Traditional Chinese) with the CMap that belongs to it.

    reportlab 5 pairs MSung-Light with UniGB-UCS2-H - the Simplified Chinese
    (Adobe-GB1) CMap - while the font declares CIDSystemInfo Ordering CNS1, so a
    viewer that follows the declared collection looks Traditional characters up
    through the wrong table. UniCNS-UCS2-H maps the same UCS-2 codes into CNS1.
    The text encoding (UTF-16BE) and the widths (by Unicode character) do not
    depend on the CMap name, so only the name written into the font dict changes."""
    font = UnicodeCIDFont("MSung-Light")
    if font.encodingName != "UniCNS-UCS2-H":
        font.encodingName = "UniCNS-UCS2-H"
        try:
            font.encoding.name = "UniCNS-UCS2-H"
        except Exception:  # noqa: BLE001
            pass
    return font


def _create_pdf_reportlab(path: Path, title: str, blocks: list[dict]) -> tuple[bool, str, int]:
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.pdfgen import canvas
    except Exception as e:  # noqa: BLE001
        return False, f"reportlab_missing:{type(e).__name__}", 0

    font = "MSung-Light"
    try:
        pdfmetrics.registerFont(_traditional_cid_font(UnicodeCIDFont))
    except Exception:  # noqa: BLE001
        font = "STSong-Light"
        try:
            pdfmetrics.registerFont(UnicodeCIDFont(font))
        except Exception as e:  # noqa: BLE001
            return False, f"font_missing:{type(e).__name__}", 0
    dropped = 0

    def renderable(text: str) -> str:
        """The CID fonts are not embedded and have no glyph outside the BMP
        (emoji, rare CJK extension B); such a character would print as garbage."""
        nonlocal dropped
        kept = "".join(ch for ch in text if ord(ch) <= 0xFFFF)
        dropped += len(text) - len(kept)
        return kept

    try:
        page_w, page_h = A4
        margin_x = 48
        top = page_h - 54
        bottom = 48
        y = top
        c = canvas.Canvas(str(path), pagesize=A4)

        def new_page() -> None:
            nonlocal y
            c.showPage()
            y = top

        def draw_line(text: str, *, size: int = 11, indent: int = 0) -> None:
            nonlocal y
            if y < bottom:
                new_page()
            c.setFont(font, size)
            c.drawString(margin_x + indent, y, text)
            y -= size + 7

        if title:
            for line in _wrap_pdf_text(renderable(title), 28):
                draw_line(line, size=18)
            y -= 8

        count = 0
        number = 0            # a numbered list counts on until something else interrupts it
        for block in blocks:
            kind = (block.get("type") or "paragraph").lower()
            text = renderable(str(block.get("text") or "").strip())
            if not text:
                continue
            number = number + 1 if kind in ("number", "ordered") else 0
            if kind == "heading":
                y -= 4
                for line in _wrap_pdf_text(text, 34):
                    draw_line(line, size=14)
            elif kind in ("bullet", "list"):
                for idx, line in enumerate(_wrap_pdf_text(text, 39)):
                    draw_line(("- " if idx == 0 else "  ") + line, size=11, indent=10)
            elif kind in ("number", "ordered"):
                label = f"{number}. "
                for idx, line in enumerate(_wrap_pdf_text(text, 39)):
                    draw_line((label if idx == 0 else " " * len(label)) + line, size=11, indent=10)
            else:
                for line in _wrap_pdf_text(text, 42):
                    draw_line(line, size=11)
                y -= 2
            count += 1
        c.save()
        return True, (f"dropped_non_bmp:{dropped}" if dropped else ""), count
    except Exception as e:  # noqa: BLE001
        return False, f"write_failed:{type(e).__name__}", 0


def _create_pdf_playwright(path: Path, title: str, blocks: list[dict]) -> tuple[bool, str]:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:  # noqa: BLE001
        return False, "playwright_missing"

    html = _html_from_blocks(title, blocks)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_content(html, wait_until="load")
            page.pdf(path=str(path), format="A4", print_background=True)
            browser.close()
    except Exception as e:  # noqa: BLE001
        return False, f"write_failed:{type(e).__name__}"
    return True, ""


# 「把 report.docx 轉成 PDF」: without a source the model had to read the file and copy
# every paragraph into `body` itself - a long document came back shortened, and with
# nothing read it wrote 「(這是由 report.docx 轉換而來的內容)」 as the whole PDF. The
# tool reads the file; the model only names it.
_PDF_SOURCE_SUFFIXES = (".docx", ".txt", ".md", ".log")
_PDF_SOURCE_MAX_CHARS = 400_000


def _blocks_from_source(source: str):
    """(blocks, truncated) read from an existing document, or a failed ToolResult."""
    from app.files import document_reader, workspace_policy

    if not workspace_policy.can_read(source):
        return results.fail(workspace_policy.deny_reason(source, "read") or "read_path_blocked",
                            "這個位置我不能讀取，沒有產生 PDF。", data={"source": source})
    suffix = Path(source).suffix.lower()
    if suffix == ".pdf":
        return results.fail("already_pdf", "這個檔案本來就是 PDF，不用再轉。", data={"source": source})
    if suffix not in _PDF_SOURCE_SUFFIXES:
        return results.fail("unsupported_source",
                            "目前只能把 Word（.docx）或文字檔（.txt、.md）轉成 PDF。",
                            data={"source": source})
    op = document_reader.read_document(source, max_chars=_PDF_SOURCE_MAX_CHARS)
    if not op.ok:
        return results.fail(op.error_type or "document_error",
                            op.error_message or "讀不到這個檔案，沒有產生 PDF。", data={"source": source})
    if op.data.get("encoding_uncertain"):
        return results.fail("encoding_uncertain", "這個檔案的文字編碼無法確定，轉出來會是亂碼，所以沒有產生 PDF。",
                            data={"source": source})
    text = str(op.data.get("text") or op.data.get("content") or "")
    blocks = [{"type": "paragraph", "text": ln.strip()} for ln in text.split("\n") if ln.strip()]
    if not blocks:
        return results.fail("no_readable_text", "這個檔案裡讀不到文字，沒有產生 PDF。", data={"source": source})
    return blocks, bool(op.data.get("truncated"))


def _create_pdf(payload: dict) -> ToolResult:
    source = str(payload.get("source") or "").strip()
    converted = ""
    if source:
        read = _blocks_from_source(source)
        if isinstance(read, ToolResult):
            return read
        blocks, truncated = read
        name = (payload.get("title") or "").strip() or Path(source).stem
        title = ""          # the document's own first lines are its heading
        converted = (f"（從 {Path(source).name} 轉換，只帶過文字；原檔的圖片、表格和版面格式沒有保留。"
                     + ("原檔很長，只轉了前面一部分。" if truncated else "") + "）")
        path = None
        if not payload.get("path"):
            # Beside the original, where people look for it; else the output folder.
            path = _office_target({"path": str(Path(source).with_suffix(".pdf"))}, name, "pdf")
        if path is None:
            path = _office_target(payload, name, "pdf")
    else:
        title, blocks = _blocks_from_payload(payload)
        if not title and not blocks:
            return results.fail("empty_content", "沒有可寫入 PDF 的內容（需要 title 或 blocks/body）。")
        path = _office_target(payload, title or "小言PDF", "pdf")
    if path is None:
        return results.fail("path_not_in_authorized_workspace",
                            "這個位置不在你授權的工作區內，我不能存到那裡。")

    engine = "reportlab"
    ok, reason, count = _create_pdf_reportlab(path, title, blocks)
    note = ""
    if ok and reason.startswith("dropped_non_bmp:"):
        note = (f"（PDF 字型無法顯示表情符號等特殊字元，有 {reason.split(':', 1)[1]} 個字元"
                "沒有放進檔案。）")
    if not ok:
        engine = "playwright"
        ok2, reason2 = _create_pdf_playwright(path, title, blocks)
        if not ok2:
            if "missing" in reason and "missing" in reason2:
                return results.fail("dependency_missing", "PDF 產生元件未安裝，這次沒有建立檔案。")
            return results.fail("write_failed", f"產生 PDF 失敗：{reason2 or reason}")
        count = len(blocks)
    if not path.exists() or path.stat().st_size == 0:
        return results.fail("write_failed", "PDF 檔案未成功寫出。")
    size = path.stat().st_size
    return results.ok(
        f"已產生 PDF：{_where(path)}，{len(blocks)} 個內容區塊。{converted}{note}",
        {"local_path": str(path), "mime_type": _PDF_MIME, "artifact_type": "pdf",
         "filename": path.name, "block_count": count, "format": "pdf", "engine": engine,
         **({"source": source} if source else {})},
        executed=True, verified=True, verification_evidence=[f"file_written:{size}bytes"])


_DECK_SENT_BACK: dict = {}        # which request had a bare deck sent back -> when
_TRENDS_RE = re.compile(r"趨勢|市場|分析|成長|統計|數據|業績|營收|比較|占比|佔比|調查|行情|走勢|年報|季報|成果")


def _logo_is_not_a_picture(design):
    """The design without a cover picture that is the logo itself: given as `cover.image`
    it was laid over half the cover, enlarged until two characters filled it (live,
    2026-11-15). The logo has its own place; the cover's picture is drawn."""
    if not isinstance(design, dict) or not isinstance(design.get("cover"), dict):
        return design
    image = str(design["cover"].get("image") or "").strip()
    logo = str(design.get("logo") or "").strip()
    if image and (image.lower() == logo.lower() or "logo" in Path(image).name.lower()):
        cover = {k: v for k, v in design["cover"].items() if k != "image"}
        design = dict(design, cover=cover, logo=logo or image)
    return design


def _deck_key(asked: str) -> str:
    try:
        from app.agent import cancellation

        return str(cancellation.active() or asked)
    except Exception:  # noqa: BLE001
        return asked


def _too_bare(built: dict, to_draw: list, title: str, asked: str) -> str:
    """What to say when a deck is sent back, "" when it is kept.

    Owner, 2026-11-15, on three decks in a row (20, 20 and 18 pages, not one chart or
    picture among them): 「還是很醜 很敷衍…也沒有趨勢圖分析…大部分還是文字」. The release that
    made them only SAID so after saving the deck, and the model went on to its reply. A
    deck that is nearly all text, or that is about how something is going and draws no
    chart, is not kept the first time: the model is told what to do and makes it again.
    Sent back once per request - the second one is kept whatever it is, so a subject
    with nothing to chart still gets its deck."""
    pages = int(built.get("content_slides") or 0)
    if pages < 5:
        return ""
    key = _deck_key(asked)
    before = _DECK_SENT_BACK.get(key)
    if before and time.time() - before <= REDO_WITHIN_S:
        return ""
    pictures = sum(1 for j in to_draw if j["at"] != "cover" and str(j.get("prompt") or "")[:1] != "和")
    shown = int(built.get("slides_that_show") or 0) + pictures
    layouts = built.get("layouts") or []
    try:
        from app.agent import turn_context

        about = title + " " + turn_context.owner_text()
    except Exception:  # noqa: BLE001
        about = title
    no_chart = pages >= 6 and "chart" not in layouts and bool(_TRENDS_RE.search(about))
    bare = shown * 3 < pages
    if not (bare or no_chart):
        return ""
    _DECK_SENT_BACK[key] = time.time()
    why = []
    if bare:
        why.append(f"{pages} 張內容頁裡只有 {shown} 張有圖表、數據、流程、對照、表格或圖片，其餘都是文字")
    if no_chart:
        why.append("題目講的是趨勢／市場／分析，卻沒有任何一張圖表")
    return ("這份簡報還不能交（沒有存檔）：" + "；".join(why) + "。看的人會想睡。請照下面做完再呼叫一次："
            "\n1. 先用 web_search 查兩三次，找和題目有關、可以畫成圖的真實數字（逐年的量、各區的價格、各類的占比…），"
            "放進 layout=chart 的投影片（趨勢用 line、占比用 pie、比較用 column 或 bar）並寫 source。查不到的就不要放數字。"
            "\n2. 至少三分之一的內容頁用 chart／stats／steps／compare／table／picture，不要連續三頁都是文字，也不要每頁都是卡片。"
            "\n3. 在 design.cover.picture 寫封面要畫什麼，再挑兩三張投影片寫 picture（一句畫面描述），工具會畫好放進去。"
            "\n4. 文字頁每點只留一句話。")


_DECK_JUST_MADE: dict = {}        # what was asked for -> (the file made, when)
REDO_WITHIN_S = 600.0
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")


def _figures_of(spec: dict) -> set:
    """The numbers a stats / chart slide shows."""
    found: set = set()
    for point in spec.get("bullets") or []:
        found.update(n.replace(",", "") for n in _NUMBER_RE.findall(str(point)))
    for series in ((spec.get("chart") or {}).get("series") or []):
        for v in (series.get("values") or []) if isinstance(series, dict) else []:
            try:
                f = float(v)
                found.add(str(int(f)) if f == int(f) else str(f))
            except (TypeError, ValueError):
                pass
    return {n for n in found if n not in ("0", "1")}


def _figures_backed(spec: dict) -> bool:
    """Whether this slide's figures can be shown as findings: something was really looked
    up in this conversation lately, or the owner's own words hold most of the numbers."""
    try:
        from app.agent import cancellation, turn_context

        if turn_context.found_lately(cancellation.active()):
            return True
        said = {n.replace(",", "") for n in _NUMBER_RE.findall(turn_context.owner_text())}
        shown = _figures_of(spec)
        return bool(shown) and len(shown & said) * 2 >= len(shown)
    except Exception:  # noqa: BLE001 - unsure: not vouched for
        return False


def _create_presentation(payload: dict) -> ToolResult:
    try:
        from pptx import Presentation
    except Exception:  # noqa: BLE001
        return results.fail("dependency_missing", "python-pptx 未安裝，無法產生 PowerPoint。")

    title = (payload.get("title") or "").strip()
    slides = payload.get("slides") or []
    if not title and not slides:
        return results.fail("empty_content", "沒有可放入的內容（需要 title 或 slides）。")
    # The same deck made again a moment later (told it was all text, or that its figures
    # were not looked up) takes the place of the one just made. Versioned, the redo left
    # 品牌.pptx and 品牌_1.pptx and then asked to move one over the other (live, 2026-11-15).
    asked = (str(payload.get("path") or "").strip().lower() or "title:" + title)
    before = _DECK_JUST_MADE.get(asked)
    again = bool(before and time.time() - before[1] <= REDO_WITHIN_S and Path(before[0]).is_file())
    path = Path(before[0]) if again else _office_target(payload, title or "小言簡報", "pptx")
    if path is None:
        return results.fail("path_not_in_authorized_workspace",
                            "這個位置不在你授權的工作區內，我不能存到那裡。")
    from app.tools import deck_pictures, slide_design, slide_look

    design = _logo_is_not_a_picture(payload.get("design"))
    slides = [x for x in slides if x]
    subtitle = (payload.get("subtitle") or "").strip()
    making = path.with_name(path.stem + ".~making.pptx")
    drawn = {"asked": 0, "drawn": 0, "failed": [], "left_out": 0}
    try:
        # Laid out once without its pictures (a third of a second) to see what the deck
        # is made of, before anything is drawn or kept.
        built = slide_design.build(title, subtitle, slides, making, design=design, figures_backed=_figures_backed)
        split = slide_look.parse(design, title or "簡報").cover_layout == "split"
        to_draw = deck_pictures.wanted(design, slides, split, title)
        sent_back = _too_bare(built, to_draw, title, asked)
        if sent_back:
            making.unlink(missing_ok=True)
            return results.fail("deck_needs_more_to_look_at", sent_back)
        if to_draw:
            from app.agent import progress_bus

            design, slides, drawn = deck_pictures.draw(design, slides, split, report=progress_bus.report,
                                                       title=title)
            if drawn["drawn"]:
                built = slide_design.build(title, subtitle, slides, making, design=design,
                                           figures_backed=_figures_backed)
    except Exception as e:  # noqa: BLE001
        making.unlink(missing_ok=True)
        return results.fail("write_failed", f"產生 PowerPoint 失敗：{type(e).__name__}")
    if not making.exists() or making.stat().st_size == 0:
        return results.fail("write_failed", "檔案未成功寫出。")
    elsewhere = ""
    try:
        os.replace(making, path)
    except PermissionError:
        # The deck it would replace is open in PowerPoint / WPS (the owner was looking at
        # it): 「產生 PowerPoint 失敗：PermissionError」 (installed log, 2026-11-15). This
        # one is saved beside it under the next free name.
        try:
            other = _fresh(path)
            os.replace(making, other)
            elsewhere, path = f"原本那個檔案正開著不能覆蓋，這一份另存成 {other.name}。", other
        except Exception as e:  # noqa: BLE001
            making.unlink(missing_ok=True)
            return results.fail("write_failed", f"產生 PowerPoint 失敗：{type(e).__name__}")
    size = path.stat().st_size
    _DECK_SENT_BACK.pop(_deck_key(asked), None)
    _DECK_JUST_MADE[asked] = (str(path), time.time())
    for key in [k for k, v in _DECK_JUST_MADE.items() if time.time() - v[1] > REDO_WITHIN_S]:
        _DECK_JUST_MADE.pop(key, None)
    extra = ("（這是重做的一份，已取代剛剛那一份，檔案只有這一個。）" if again and not elsewhere else "") + elsewhere
    if drawn["drawn"]:
        extra += f"畫了 {drawn['drawn']} 張插圖放進簡報。"
    if drawn["failed"]:
        extra += (f"有 {len(drawn['failed'])} 張插圖沒畫出來（{deck_pictures.reason(drawn['failed'])}），"
                  "那幾頁改用圖形背景；回覆時照實說。")
    if drawn["left_out"]:
        extra += f"一份最多畫 {deck_pictures.MAX_PICTURES} 張插圖，多寫的 {drawn['left_out']} 張沒有畫。"
    if built.get("continued"):
        extra += "；".join(built["continued"]) + "。"
    if built.get("omitted"):
        extra += "沒有放進簡報的內容：" + "；".join(built["omitted"]) + "。"
    look = built.get("design") or {}
    if look.get("from_logo"):
        # The colours are the logo's, whatever the design guessed the brand's to be.
        extra += (f"這份的設計：顏色直接取自 logo（主色 {look.get('primary')}），{look.get('summary')}。"
                  "回覆時照這個說，不要說成別的顏色。")
    elif look.get("given"):
        extra += f"這份的設計：{look.get('concept') or look.get('summary')}。"
    else:
        # No design was written: one was made for this deck from its title. Said to the
        # model, so the next deck is designed (the owner asked for a style, or the topic
        # has one).
        extra += (f"這次沒有給 design，樣子是依標題自動配的（{look.get('summary')}）；"
                  "下一份請你自己依題目與對象把 design（構圖、配色、字體、裝飾）想好寫出來；"
                  "使用者有指定風格或想換樣子時，用新的 design 重做。")
    if look.get("notes"):
        extra += "為了看得清楚做的調整：" + "；".join(look["notes"]) + "。"
    pages, shown = int(built.get("content_slides") or 0), int(built.get("slides_that_show") or 0)
    if pages >= 5 and shown * 3 < pages:
        # Owner, 2026-11-15, on a 22-slide deck with no chart in it: 「人是看圖片比較多的…
        # 都是文字大家都會想睡覺」. Said to the model, which can make the deck again.
        extra += (f"這份 {pages} 張內容頁裡只有 {shown} 張有圖表、數據、表格、流程、對照或圖片，其餘都是文字，"
                  "看的人會累。把能用趨勢、占比、數字、步驟、比較表達的頁改成 chart / stats / steps / compare / "
                  "table 再做一次（數字要是查得到的真實資料並寫 source，查不到就用流程、對照這類不需要數字的畫法，"
                  "不可編造）。")
    if int(built.get("sections") or 0) * 5 > max(1, pages) and int(built.get("sections") or 0) >= 3:
        extra += "章節頁偏多（章節頁不放內容），下次少用幾張。"
    kinds: dict = {}
    for name in built.get("layouts") or []:
        kinds[name] = kinds.get(name, 0) + 1
    most = max(kinds, key=kinds.get) if kinds else ""
    if most and pages >= 6 and kinds[most] * 2 > pages and most not in ("chart",):
        extra += (f"{pages} 張內容頁裡有 {kinds[most]} 張都是「{_LAYOUT_NAMES.get(most, most)}」，看起來每頁都一樣；"
                  "下次依每頁的內容換不同的畫法。")
    if built.get("unsourced"):
        extra += ("這幾張的數字不是查到的資料（這次對話沒有先查過、也不是使用者給的；自己寫上出處不算）："
                  + "、".join(f"「{x}」" for x in built["unsourced"][:6])
                  + f"，頁面上已標「{slide_design.UNSOURCED}」。回覆時要告訴使用者這些數字是示意、要換成他的實際資料；"
                  "或先用查詢工具查到真實數據、寫上 source 再重做一份。")
    try:
        from app.tools import deck_memory

        deck_memory.remember(title or "簡報", look, built.get("layouts") or [],
                             logo=str((design or {}).get("logo") or "") if look.get("from_logo") else "")
    except Exception:  # noqa: BLE001
        pass
    return results.ok(
        f"已產生 PowerPoint：{_where(path)}，含標題頁共 {built['slide_count']} 張投影片"
        f"（內容頁 {built['slide_count'] - 1} 張，版型："
        f"{'、'.join(_LAYOUT_NAMES.get(x, x) for x in built['layouts']) or '無'}"
        + ("；每頁有淡入轉場與逐項出現的動畫" if look.get("motion", True) else "") + "）。" + extra,
        {"local_path": str(path), "mime_type": _PPTX_MIME, "artifact_type": "file",
         "filename": path.name, "slide_count": built["slide_count"],
         "layouts": built["layouts"], "continued": built.get("continued") or [],
         "omitted": built.get("omitted") or [], "design": look},
        executed=True, verified=True, verification_evidence=[f"file_written:{size}bytes"])


def _m_document(args: dict) -> dict:
    return {"title": args.get("title"), "blocks": args.get("blocks"),
            "body": args.get("body"), "path": args.get("path")}


def _m_pdf(args: dict) -> dict:
    return {"title": args.get("title"), "blocks": args.get("blocks"),
            "body": args.get("body"), "path": args.get("path"), "source": args.get("source")}


def _m_presentation(args: dict) -> dict:
    return {"title": args.get("title"), "subtitle": args.get("subtitle"),
            "slides": args.get("slides"), "path": args.get("path"), "design": args.get("design")}


_DOCUMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "文件標題（會成為下載檔名與最上方大標）"},
        "blocks": {
            "type": "array",
            "description": "文件內容,依序排列",
            "items": {"type": "object", "properties": {
                "type": {"type": "string", "enum": ["heading", "paragraph", "bullet", "number"],
                         "description": "區塊型別:標題/段落/項目符號/編號"},
                "text": {"type": "string"},
                "level": {"type": "integer", "description": "heading 的層級 1-4"}}},
        },
        "body": {"type": "string", "description": "純文字內容的簡化寫法（用換行分段）"},
    },
}

_PDF_SCHEMA = {
    "type": "object",
    "properties": {
        "source": {"type": "string",
                   "description": "把現有的 Word（.docx）或文字檔轉成 PDF 時，給原檔的完整路徑；"
                                  "工具會自己讀內容，不必再給 blocks/body"},
    },
}

_LAYOUT_NAMES = {"bullets": "條列", "cards": "卡片", "stats": "數據", "chart": "圖表",
                 "section": "章節", "table": "表格", "quote": "引言", "big": "大字",
                 "contact": "聯絡方式", "canvas": "自由排版", "steps": "流程", "compare": "對照", "picture": "圖文"}

_COLOR = {"type": "string", "description": "顏色，寫 #rrggbb"}
_PRESENTATION_SCHEMA = {
    "type": "object",
    "required": ["title", "slides", "design"],
    "properties": {
        "title": {"type": "string", "description": "簡報標題（標題頁大標、下載檔名）"},
        "subtitle": {"type": "string", "description": "標題頁副標（選填）"},
        "design": {
            "type": "object",
            "description": ("這份簡報的樣子，由你為這一份從頭設計——沒有模板、沒有內建風格可選。每次都要先想："
                            "這個標題在講什麼、給誰看、在什麼場合（提案、教學、年度報告、活動、對客戶說明…）、"
                            "使用者說了什麼風格的詞（任何詞都照他的意思做），這樣的內容該給人什麼感覺；"
                            "再由你決定整份的構圖（composition）、配色、字體、標題怎麼標、形狀、頁面上的裝飾。"
                            "風格不是換顏色：兩份風格不同的簡報，版面骨架就該不同（標題放哪、封面怎麼排、卡片怎麼畫）。"
                            "不要每次都做成同一種；同一個使用者做第二份時，構圖也要換。"
                            "使用者說「某公司／某品牌的風格」時：有那家的 logo 圖檔就放進 logo（顏色會直接從 logo 取，"
                            "不要自己猜品牌色）；沒有圖檔就照你確實知道的品牌色做，並在回覆說明顏色是依印象配的、"
                            "給 logo 或色號可以做得更準。至少給 colors 的 background、primary、accent（或給 logo）；"
                            "沒寫的會從你給的推出來，看不清楚的字會自動調整。"),
            "required": ["concept", "composition", "colors", "fonts", "shape"],
            "properties": {
                "concept": {"type": "string",
                            "description": "一句話說你為什麼這樣設計這一份：內容與對象 → 給人的感覺 → 用了什麼構圖與配色（會告訴使用者）"},
                "logo": {"type": "string",
                         "description": ("品牌 logo 圖檔的本機路徑（使用者給的、或用 file_search 找到的）。"
                                         "給了就會：從 logo 取出品牌色當主色、封面放 logo、內容頁角落放小 logo")},
                "composition": {
                    "type": "object",
                    "description": ("整份的版面骨架，每一項都由你依這份的內容與感覺決定，各項可以任意搭配"
                                    "（再加上顏色、字體、裝飾與 canvas 自由排版，做得出的樣子沒有上限）。"
                                    "不要每次都選同一種，也不要選清單上的第一個了事——先問自己：這份是要人細讀的報告、"
                                    "要打動人的提案、給小孩看的教材、還是活動宣傳？內容多、標題長的報告適合把標題"
                                    "收到側欄或邊欄，讓內容有整片空間；講感覺、講品牌的適合大字海報式封面與留白多的頁面；"
                                    "正式典雅的適合細框與置中；輕鬆親切的適合紙張感、圓角與色塊。這些只是想法的方向，"
                                    "不是規則，最後由你為這一份決定。"),
                    "required": ["page", "cover", "section", "cards"],
                    "properties": {
                        "page": {"type": "string", "enum": ["plain", "side", "paper", "rail", "frame"],
                                 "description": ("內容頁怎麼構成：plain=標題在上、內容在下；side=標題放在一側的色塊欄、"
                                                 "內容在另一側；paper=一張紙浮在外層底色上；rail=一側有細長邊欄；"
                                                 "frame=整頁細線外框")},
                        "side": {"type": "string", "enum": ["left", "right"], "description": "side / rail 的欄放哪一側"},
                        "panel_width": {"type": "number", "description": "side 色塊欄的寬度，佔投影片 20-40（%）"},
                        "cover": {"type": "string", "enum": ["full", "split", "poster", "frame", "band"],
                                  "description": ("封面：full=滿版底色；split=一側色塊、一側放字（cover.align=right 色塊在右）；"
                                                  "poster=超大標題壓在下方；frame=細框置中；band=一條橫向色帶放標題")},
                        "section": {"type": "string", "enum": ["full", "number", "watermark"],
                                    "description": "章節頁：full=滿版；number=大編號配標題；watermark=淡淡的超大編號當背景"},
                        "cards": {"type": "string", "enum": ["columns", "rows", "grid"],
                                  "description": "卡片的走向：columns=並排；rows=一列一列；grid=四張時排成 2×2"},
                        "footer": {"type": "string", "enum": ["none", "line"], "description": "line=頁尾細線加簡報名稱"},
                        "page_number": {"type": "string", "enum": ["plain", "fraction", "pill", "none"],
                                        "description": "頁碼：plain=數字；fraction=03 / 12；pill=色塊小圓牌；none=不放"}}},
                "colors": {"type": "object", "description": "配色。深色底就把 background 寫成深色。",
                           "properties": {
                               "background": _COLOR, "surface": {"type": "string", "description": "卡片底色 #rrggbb（選填）"},
                               "outer": {"type": "string", "description": "page=paper 時紙張外面那一圈的顏色 #rrggbb（選填）"},
                               "text": {"type": "string", "description": "內文字色 #rrggbb（選填）"},
                               "muted": {"type": "string", "description": "次要文字 #rrggbb（選填）"},
                               "primary": {"type": "string", "description": "主色：標題、表頭、數據卡 #rrggbb"},
                               "accent": {"type": "string", "description": "強調色：記號、線條、亮點 #rrggbb"}}},
                "palette": {"type": "array", "items": {"type": "string"},
                            "description": "圖表各組數據的顏色（選填，#rrggbb）"},
                "fonts": {"type": "object", "properties": {
                    "title": {"type": "string", "description": "標題字體：黑體、細黑、粗黑、明體、楷體、圓體，或字型名稱"},
                    "body": {"type": "string", "description": "內文字體（同上）"}}},
                "title": {"type": "object", "description": "內容頁標題的樣子", "properties": {
                    "mark": {"type": "string", "enum": ["bar", "underline", "band", "dot", "none"],
                             "description": "bar=左邊直條；underline=底下短線；band=整條色帶襯底；dot=圓點；none=不加"},
                    "align": {"type": "string", "enum": ["left", "center"]},
                    "size": {"type": "number", "description": "字級 20-44"},
                    "color": {"type": "string", "description": "#rrggbb（選填）"}}},
                "shape": {"type": "object", "description": "卡片與方塊的樣子", "properties": {
                    "corner": {"type": "number", "description": "圓角 0（直角）到 0.5（很圓）"},
                    "style": {"type": "string", "enum": ["fill", "outline", "soft", "open"],
                              "description": ("fill=實心底色；outline=只有外框；soft=淡淡的強調色底；"
                                              "open=不畫框，只有細線、大編號和字（編輯感、顧問報告感）")}}},
                "bullet": {"type": "string", "enum": ["dot", "dash", "square", "number", "check", "none"],
                           "description": "條列前面的記號"},
                "background": {"type": "object", "description": "內容頁漸層底（選填）", "properties": {
                    "to": {"type": "string", "description": "漸層到這個顏色 #rrggbb"},
                    "angle": {"type": "number"}}},
                "cover": {"type": "object", "description": "封面與章節頁", "properties": {
                    "background": {"type": "string", "description": "#rrggbb"},
                    "to": {"type": "string", "description": "漸層到這個顏色（選填）"},
                    "angle": {"type": "number"},
                    "align": {"type": "string", "enum": ["left", "center", "right"]},
                    "title_color": {"type": "string"}, "accent": {"type": "string"},
                    "picture": {"type": "string",
                                "description": ("封面要畫的圖，一句畫面描述（例：『清晨的城市天際線，前景是一排新建住宅，暖色晨光』）。"
                                                "工具會畫好放上封面；不要寫要出現的文字")},
                    "image": {"type": "string", "description": "封面圖片的本機路徑（已經有圖檔時用）"}}},
                "picture_style": {"type": "string",
                                  "description": "整份插圖共同的畫風（例：『扁平向量插畫，米白底，配這份的主色』『寫實攝影，自然光』），讓每張圖是同一套"},
                "decorations": {
                    "type": "array",
                    "description": ("頁面上的裝飾圖形，位置大小用投影片的百分比（可超出邊界做出血）。"
                                    "用它做出這份簡報自己的樣子：側邊色條、角落圓、斜放的色塊、細線、圓環…最多 10 個。"
                                    "不要畫在標題或內容的字上面。不寫這一項的話，工具會自己為這份配背景圖形；"
                                    "寫成空陣列 [] 表示這份刻意不要任何裝飾。"),
                    "items": {"type": "object", "properties": {
                        "shape": {"type": "string", "enum": ["rect", "ellipse", "triangle", "line", "ring", "pill", "diamond"]},
                        "x": {"type": "number"}, "y": {"type": "number"},
                        "w": {"type": "number"}, "h": {"type": "number"},
                        "color": {"type": "string", "description": "primary / accent / surface 或 #rrggbb"},
                        "opacity": {"type": "number", "description": "不透明度 3-100"},
                        "rotate": {"type": "number", "description": "旋轉角度"},
                        "on": {"type": "string", "enum": ["all", "cover", "content", "section"],
                               "description": "放在哪種頁面"}}}},
                "motion": {"type": "string", "enum": ["fade", "none"], "description": "none=不要轉場與動畫"}},
        },
        "slides": {
            "type": "array",
            "description": ("內容投影片。人是看圖的：整份至少三分之一的內容頁要「給人看」而不是「給人讀」，"
                            "不要連續三張都是文字。趨勢、逐年變化用 chart 的 line；占比、組成用 pie；"
                            "幾個項目比大小用 column / bar；兩三個關鍵數字用 stats；有先後的事用 steps；"
                            "兩種做法、前後、優缺點用 compare；同一類的多筆資料用 table；"
                            "2-4 個重點用 cards（最重要的那張用 highlight 標出來）；一句金句用 quote；一個大數字或主張用 big；"
                            "聯絡方式用 contact；想自己排版用 canvas；真的只是幾點說明才用 bullets。"
                            "要插圖可以先用 create_image 畫好，把路徑放進 image。"
                            "數字一定要是真的：先用查詢工具查到再放，並在 source 寫出處；查不到就不要放數字，"
                            "改用 steps、compare 這類不需要數字的畫法，絕不可編造數據。"
                            "章節頁（section）只在真的換大段落時用，大約每五六張內容頁最多一張。"
                            "一張投影片只講一件事、每點一句話（條列不超過 5 點，字會自動放大排滿版面）。"),
            "items": {"type": "object", "properties": {
                "title": {"type": "string", "description": "這張投影片的標題"},
                "layout": {"type": "string",
                           "enum": ["bullets", "cards", "stats", "chart", "table", "section", "quote", "big",
                                    "contact", "canvas", "steps", "compare", "picture"],
                           "description": ("bullets=條列；cards=2-4 張重點卡（寫成「小標：一句說明」）；"
                                           "picture=圖文頁（一半是圖，另一半是一句話 text 或最多 4 點；圖用 picture 寫描述或 image 給檔案）；"
                                           "stats=大數字（bullets 寫成「項目：數值」，數值後面可用括號加一句說明；"
                                           "百分比會畫成比例條）；chart=圖表；"
                                           "steps=流程（3-6 步，bullets 寫成「步驟名：做什麼」）；"
                                           "compare=左右對照（給 left、right）；"
                                           "table=表格（給 table）；section=章節頁；quote=引言（text、by）；"
                                           "big=一個很大的數字或一句話（text、caption）；"
                                           "contact=聯絡頁（photo 照片路徑、qr QR Code 圖片路徑、bullets 寫姓名電話等；"
                                           "沒給圖就留一個標好的框讓使用者自己放）；canvas=自由排版（給 elements）")},
                "bullets": {"type": "array", "items": {"type": "string"},
                            "description": "條列重點（stats / cards 版型寫成「項目：數值」）"},
                "text": {"type": "string", "description": "quote / big 版型的那一句話或那個數字"},
                "left": {"type": "object", "description": "compare 版型的左邊",
                         "properties": {"title": {"type": "string"},
                                        "bullets": {"type": "array", "items": {"type": "string"}}}},
                "right": {"type": "object", "description": "compare 版型的右邊",
                          "properties": {"title": {"type": "string"},
                                         "bullets": {"type": "array", "items": {"type": "string"}}}},
                "highlight": {"type": "integer",
                              "description": "cards / stats 版型：第幾個是最要被記住的（從 1 算），會用主色特別標出來"},
                "source": {"type": "string", "description": "這張的數字出處（機構、報告、年份），會小字印在頁面下方"},
                "by": {"type": "string", "description": "quote 版型：誰說的（選填）"},
                "caption": {"type": "string", "description": "big / contact 版型底下的一行說明（選填）"},
                "photo": {"type": "string", "description": "contact 版型：照片的本機路徑（選填）"},
                "qr": {"type": "string", "description": "contact 版型：QR Code 圖片的本機路徑（可先用 make_qr_code 做）"},
                "elements": {
                    "type": "array",
                    "description": ("canvas 版型：你自己擺的元素，位置大小用投影片的百分比（x、y、w、h 0-100）。"
                                    "文字會自動縮到放得進框、並調成在底色上看得清楚。"),
                    "items": {"type": "object", "properties": {
                        "type": {"type": "string", "enum": ["text", "shape", "image"]},
                        "x": {"type": "number"}, "y": {"type": "number"},
                        "w": {"type": "number"}, "h": {"type": "number"},
                        "text": {"type": "string"}, "size": {"type": "number", "description": "字級"},
                        "bold": {"type": "boolean"},
                        "align": {"type": "string", "enum": ["left", "center", "right"]},
                        "color": {"type": "string", "description": "文字顏色：primary / accent / text / muted 或 #rrggbb"},
                        "fill": {"type": "string", "description": "底色（文字框有底色，或 shape 的顏色）"},
                        "opacity": {"type": "number"},
                        "shape": {"type": "string", "enum": ["rect", "ellipse", "triangle", "line", "ring", "pill", "diamond"]},
                        "corner": {"type": "number", "description": "圓角 0-0.5"},
                        "image": {"type": "string", "description": "圖片的本機路徑"},
                        "label": {"type": "string", "description": "沒有圖片時框裡寫的字（例：放照片）"}}}},
                "table": {"type": "object", "description": "layout=table 時的表格，內容要是真實資料",
                          "properties": {
                              "columns": {"type": "array", "items": {"type": "string"},
                                          "description": "欄位名稱（例：成交月份、樓層、總價、單價、坪數）"},
                              "rows": {"type": "array", "description": "每一列的儲存格，順序同 columns",
                                       "items": {"type": "array", "items": {"type": "string"}}}}},
                "chart": {"type": "object", "description": "layout=chart 時的真實數據，不可編造",
                          "properties": {
                              "type": {"type": "string", "enum": ["column", "bar", "line", "pie"]},
                              "categories": {"type": "array", "items": {"type": "string"}},
                              "series": {"type": "array", "items": {"type": "object", "properties": {
                                  "name": {"type": "string"},
                                  "values": {"type": "array", "items": {"type": "number"}}}}}}},
                "picture": {"type": "string",
                            "description": ("這張要畫的插圖，一句畫面描述，工具會畫好放進去（一份最多畫 4 張，含封面）。"
                                            "可用在 section（當章節頁的底圖）、picture（圖文頁）、bullets（條列旁的插圖）；"
                                            "不要寫要出現的文字")},
                "image": {"type": "string",
                          "description": "已經有的本機圖片路徑（截圖、使用者上傳的圖、先前畫好的圖），放法同 picture"},
                "notes": {"type": "string", "description": "講者備忘稿，選填"}}},
        },
    },
}


_SPECS = [
    ToolSpec(
        name="create_spreadsheet",
        description=("把資料做成 Excel 試算表（.xlsx）並產生可下載的檔案。適合表格、清單、"
                     "統計、比較、報表。給欄位標題與資料列即可，可一次多個工作表。"),
        parameters_schema=_SPREADSHEET_SCHEMA,
        handler=_create_spreadsheet, capability=_xlsx_available,
        payload_mapper=_m_spreadsheet,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="create_document",
        description=("把內容做成 Word 文件（.docx）並產生可下載的檔案。適合文章、報告、"
                     "信件、說明。給標題與段落／小標／項目符號即可，或直接給純文字 body。"),
        parameters_schema=_DOCUMENT_SCHEMA,
        handler=_create_document, capability=_docx_available,
        payload_mapper=_m_document,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="create_pdf",
        description=("把內容做成 PDF 文件（.pdf）並產生可下載的檔案。使用者明確要求 PDF/"
                     "下載 PDF 時必須使用這個工具,不要改成 Word/docx。給標題與段落／小標／"
                     "項目符號即可，或直接給純文字 body。要把現有的 Word/文字檔轉成 PDF，"
                     "只要給 source（原檔路徑）。"),
        parameters_schema=_PDF_SCHEMA,
        handler=_create_pdf, capability=_pdf_available,
        payload_mapper=_m_pdf,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="create_presentation",
        description=("把內容做成 PowerPoint 簡報（.pptx）並產生可下載的檔案。內容和樣子都由你自己想："
                     "先想這個題目適合什麼樣的簡報（給誰看、什麼場合、該有什麼感覺），再用 design 為這一份設計"
                     "整體構圖、配色、字體與裝飾——沒有模板可套，每一份都不同；slides 寫每張的內容與畫法，"
                     "多用圖表、數據、流程、對照與插圖（寫 picture，工具會畫），少用整頁文字——幾乎都是文字的簡報會被退回。"
                     "講趨勢、市場、分析的題目先用 web_search 查到真實數字再做。使用者要換風格時，用新的 design（構圖也換）重做一份。"
                     "會自動加一張封面。"),
        parameters_schema=_PRESENTATION_SCHEMA,
        handler=_create_presentation, capability=_pptx_available,
        payload_mapper=_m_presentation,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
]

_DOCUMENT_SCHEMA["properties"]["path"] = {
    "type": "string",
    "description": "要存到的完整路徑（可省略）；使用者指定位置或檔名時用，例如文件資料夾裡的「行程表.docx」的完整路徑"}
_PDF_SCHEMA["properties"] = {**_DOCUMENT_SCHEMA["properties"], **_PDF_SCHEMA["properties"]}
_PRESENTATION_SCHEMA["properties"]["path"] = {
    "type": "string",
    "description": "要存到的完整路徑（可省略）；使用者指定位置或檔名時用，例如文件資料夾裡的「夜市.pptx」的完整路徑"}

for _spec in _SPECS:
    register(_spec)
