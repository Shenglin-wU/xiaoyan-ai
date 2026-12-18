"""Document reader — extract text/rows from Word / Excel / PowerPoint / PDF / CSV / ODF.

Backs the `file_read_document` tool. Pure-stdlib for `.docx` (a zip of OOXML), `.csv`
and the OpenDocument files public offices send out (`.odt` / `.ods` / `.odp`, a zip
with one content.xml); `openpyxl` for `.xlsx`, `pypdf` for `.pdf`, `python-pptx` for
`.pptx` (all already project dependencies). The old binary formats (`.doc` / `.xls` /
`.ppt`, and `.rtf`) have no reader of their own: an office suite on the computer saves
a modern copy in a temporary folder and that copy is read (app/files/office_suites.py).
Returns a `FileOp` with extracted content and honest evidence; an unsupported type, a
corrupt file, or a missing backend fails honestly — never a fake success and never raw
bytes to the model.

Read-only. Permission gating (workspace policy + the global safety white-wall)
happens in the tool handler, not here; this assumes an already-authorized path.
"""

from __future__ import annotations

import csv as _csv
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from app.files.service import (ENCODING_UNCERTAIN_NOTE, FileOp,
                               detect_text_encoding, read_text)

# Caps so a huge document never floods the model's context (mirrors file_read's
# 200KB text guard, but counted in characters / rows of EXTRACTED content).
MAX_TEXT_CHARS = 60_000
MAX_ROWS = 2_000

# The structured document types this reader parses (beyond plain text).
DOC_SUFFIXES = (".docx", ".docm", ".xlsx", ".xlsm", ".pdf", ".csv", ".pptx", ".pptm", ".ppsx",
                ".odt", ".ods", ".odp", ".doc", ".rtf", ".xls", ".ppt", ".pps")
# Read through an office suite (a few seconds each): fine for one file the owner
# names, not for a search over a whole folder.
LEGACY_SUFFIXES = (".doc", ".rtf", ".xls", ".ppt", ".pps")

_W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


_PROTECTED_MSG = "這個檔案有密碼保護（加密過），我打不開。要讀的話，請先拿掉密碼另存一份。"
# An old-format file somebody renamed to a modern ending: what it is opened as.
_OLD_NAME_OF = {".docx": ".doc", ".docm": ".doc", ".xlsx": ".xls", ".xlsm": ".xls",
                ".pptx": ".ppt", ".pptm": ".ppt", ".ppsx": ".pps"}


def read_document(path: str, *, max_chars: int = MAX_TEXT_CHARS,
                  max_rows: int = MAX_ROWS, through_suite: bool = True) -> FileOp:
    """Read a document into text (word/pdf) or rows (excel/csv). Plain-text files
    fall back to the existing text reader. Honest on missing/corrupt/unsupported.

    Never raises: a file whose own markup is wrong (a count written 「many」) is a file
    that could not be read, for the caller that asked and for a walk over a folder."""
    p = Path(path)
    if not p.exists() or not p.is_file():
        return FileOp(False, error_type="not_found", error_message="檔案不存在")
    suffix = p.suffix.lower()
    try:
        from app.files import office_suites

        wrapped = office_suites.ole_kind(p)
    except Exception:  # noqa: BLE001
        wrapped = ""
    if wrapped == "encrypted":
        return FileOp(False, error_type="document_protected", error_message=_PROTECTED_MSG)
    try:
        if wrapped == "old" and not through_suite:
            # A walk over a folder (a text search, the index) never starts an office
            # program per file: seconds each, and a window when one asks for a password.
            return FileOp(False, error_type="old_format_not_opened",
                          error_message="這是舊格式的檔案（副檔名是新的），要用辦公室軟體才打得開，這次沒有打開。")
        if wrapped == "old":
            # A .doc saved under the name .docx: not a zip and not encrypted. It was
            # called password-protected; it is read as the old-format file it is.
            return _read_through_a_suite(p, max_chars, max_rows, opened_as=_OLD_NAME_OF[suffix])
        return _read_by_kind(p, suffix, max_chars, max_rows)
    except _TooLarge:
        return FileOp(False, error_type="document_too_large",
                      error_message="這個檔案裡面的內容大得不正常，我沒有讀（怕把電腦的記憶體用完）。")
    except Exception as e:  # noqa: BLE001 - a damaged file is reported, never raised
        return FileOp(False, error_type="document_parse_error",
                      error_message=f"這個檔案的內容有問題，讀不出來（{type(e).__name__}）。")


class _TooLarge(Exception):
    """One part of the file would take hundreds of megabytes to read."""


_MAX_PART_BYTES = 48 * 1024 * 1024            # one XML part, uncompressed


def _part(z: zipfile.ZipFile, name: str) -> bytes:
    """One part of a zip, refused when it unpacks to more than a document ever holds
    (a 147 KB .pptx with one 150 MB slide took 568 MB to read)."""
    if z.getinfo(name).file_size > _MAX_PART_BYTES:
        raise _TooLarge(name)
    data = z.read(name)
    if b"purl.oclc.org/ooxml" in data:
        data = _transitional(data)
    return data


_STRICT_NAMES = (
    # Only where a namespace is declared: the same address in a document's own words stays.
    (re.compile(rb"(xmlns(?::[\w.-]+)?=[\"'])http://purl\.oclc\.org/ooxml/"
                rb"(presentationml|drawingml|wordprocessingml|spreadsheetml)/main"),
     rb"\1http://schemas.openxmlformats.org/\2/2006/main"),
    (re.compile(rb"(xmlns(?::[\w.-]+)?=[\"'])http://purl\.oclc\.org/ooxml/drawingml/(chart|diagram)"),
     rb"\1http://schemas.openxmlformats.org/drawingml/2006/\2"),
    (re.compile(rb"(xmlns(?::[\w.-]+)?=[\"'])http://purl\.oclc\.org/ooxml/officeDocument/relationships"),
     rb"\1http://schemas.openxmlformats.org/officeDocument/2006/relationships"),
)


def _transitional(data: bytes) -> bytes:
    """A file saved as 「Strict Open XML」 names the same elements under other namespaces:
    nothing matched, and a presentation full of text was reported as 「都是圖片，沒有可以讀的
    文字」. The names are put back to the ones every other file uses."""
    for strict, usual in _STRICT_NAMES:
        data = strict.sub(usual, data)
    return data


def _read_by_kind(p: Path, suffix: str, max_chars: int, max_rows: int) -> FileOp:
    if suffix in (".docx", ".docm"):
        return _read_docx(p, max_chars)
    if suffix in (".xlsx", ".xlsm"):
        return _read_xlsx(p, max_rows)
    if suffix == ".pdf":
        return _read_pdf(p, max_chars)
    if suffix == ".csv":
        return _read_csv(p, max_rows)
    if suffix in (".pptx", ".pptm", ".ppsx"):
        return _read_pptx(p, max_chars)
    if suffix in (".odt", ".odp"):
        return _read_odf_text(p, max_chars)
    if suffix == ".ods":
        return _read_ods(p, max_rows)
    if suffix in LEGACY_SUFFIXES:
        return _read_through_a_suite(p, max_chars, max_rows)
    # Anything else: defer to the plain-text reader (honest not_text_file for binary).
    op = read_text(str(p))
    if op.ok:
        op.data["kind"] = "text"
        op.data["char_count"] = len(op.data.get("content", ""))
    return op


def _read_docx(p: Path, max_chars: int) -> FileOp:
    try:
        with zipfile.ZipFile(p) as z:
            xml = _part(z, "word/document.xml")       # bounded like every other part
    except _TooLarge:
        raise
    except KeyError:
        return FileOp(False, error_type="document_parse_error",
                      error_message="這個 Word 檔裡找不到內文")
    except zipfile.BadZipFile:
        return FileOp(False, error_type="document_parse_error",
                      error_message="這不是有效的 Word 檔")
    except Exception as e:  # noqa: BLE001
        return FileOp(False, error_type="read_error", error_message=str(e))
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        return FileOp(False, error_type="document_parse_error", error_message=str(e))
    paragraphs: list[str] = []
    for para in root.iter(f"{_W_NS}p"):
        text = "".join(node.text for node in para.iter(f"{_W_NS}t") if node.text)
        paragraphs.append(text)
    full = "\n".join(paragraphs).strip()
    truncated = len(full) > max_chars
    full = full[:max_chars]
    return FileOp(True, data={"path": str(p), "kind": "word", "text": full,
                              "char_count": len(full), "paragraph_count": len(paragraphs),
                              "truncated": truncated},
                  evidence=["docx_extracted", f"chars={len(full)}"])


def _cell(value: object) -> object:
    """Keep a worksheet cell JSON-serialisable (dates/other → str; None → "")."""
    if value is None:
        return ""
    if isinstance(value, (int, float, str, bool)):
        return value
    return str(value)


MAX_SHEETS = 50


def _read_xlsx(p: Path, max_rows: int) -> FileOp:
    """Every worksheet, in workbook order, within one shared row budget.

    Only the active sheet used to be read and the rest were skipped with
    truncated=False, so a question about the second sheet was answered from the
    first. Each sheet is labelled by name; a sheet cut short or not reached is
    named in `truncated_sheets` / `skipped_sheets` and sets `truncated`."""
    try:
        import openpyxl
    except ImportError:
        return FileOp(False, error_type="backend_unavailable",
                      error_message="目前無法讀取 Excel 檔（缺少讀取元件）")
    try:
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
    except Exception:  # noqa: BLE001
        return FileOp(False, error_type="document_parse_error",
                      error_message="這不是有效的 Excel 檔")
    try:
        names = list(wb.sheetnames)
        active = wb.active.title if wb.active is not None else (names[0] if names else "")
        sheets: list[dict] = []
        per_sheet_rows: list[list[list]] = []
        truncated_sheets: list[str] = []
        skipped_sheets: list[str] = []
        budget = max_rows
        for idx, name in enumerate(names):
            ws = wb[name]
            if idx >= MAX_SHEETS or budget <= 0:
                skipped_sheets.append(name)
                continue
            if not hasattr(ws, "iter_rows"):       # a chart sheet holds no cells
                sheets.append({"name": name, "row_count": 0, "col_count": 0,
                               "truncated": False, "kind": "chart"})
                per_sheet_rows.append([])
                continue
            rows: list[list] = []
            cut = False
            for row in ws.iter_rows(values_only=True):
                if len(rows) >= budget:
                    cut = True
                    break
                rows.append([_cell(c) for c in row])
            while rows and all(c == "" for c in rows[-1]):   # trailing blank rows say nothing
                rows.pop()
            budget -= len(rows)
            if cut:
                truncated_sheets.append(name)
            sheets.append({"name": name, "row_count": len(rows),
                           "col_count": max((len(r) for r in rows), default=0),
                           "truncated": cut})
            per_sheet_rows.append(rows)
    finally:
        wb.close()
    readable = [(sh, rows) for sh, rows in zip(sheets, per_sheet_rows)]
    if len(readable) == 1:
        all_rows = readable[0][1]
    else:
        # More than one sheet: each block starts with a label row naming its sheet,
        # so rows from different sheets are never read as one table.
        all_rows = []
        for sh, rows in readable:
            all_rows.append([f"【工作表：{sh['name']}】"])
            all_rows.extend(rows)
    row_count = sum(sh["row_count"] for sh in sheets)
    data = {"path": str(p), "kind": "excel", "active_sheet": active,
            "sheet_names": names, "sheets": sheets, "rows": all_rows,
            "row_count": row_count,
            "col_count": max((sh["col_count"] for sh in sheets), default=0),
            "truncated": bool(truncated_sheets or skipped_sheets)}
    if truncated_sheets:
        data["truncated_sheets"] = truncated_sheets
    if skipped_sheets:
        data["skipped_sheets"] = skipped_sheets
    return FileOp(True, data=data, evidence=["xlsx_extracted", f"sheets={len(sheets)}",
                                             f"rows={row_count}"])


def _read_pdf(p: Path, max_chars: int) -> FileOp:
    try:
        import pypdf
    except ImportError:
        return FileOp(False, error_type="backend_unavailable",
                      error_message="目前無法讀取 PDF 檔（缺少讀取元件）")
    try:
        reader = pypdf.PdfReader(str(p))
        parts = [(page.extract_text() or "") for page in reader.pages]
    except Exception:  # noqa: BLE001
        return FileOp(False, error_type="document_parse_error",
                      error_message="這個 PDF 讀不到內容（可能是掃描影像或已加密）")
    full = "\n".join(parts).strip()
    truncated = len(full) > max_chars
    full = full[:max_chars]
    return FileOp(True, data={"path": str(p), "kind": "pdf", "text": full,
                              "char_count": len(full), "page_count": len(reader.pages),
                              "truncated": truncated},
                  evidence=["pdf_extracted", f"pages={len(reader.pages)}", f"chars={len(full)}"])


_CSV_SAMPLE_BYTES = 1 << 20


def _read_csv(p: Path, max_rows: int) -> FileOp:
    """Rows of a CSV in whatever encoding it was saved in (Excel on zh-TW Windows
    writes cp950). The encoding is detected from the first megabyte; text that
    still needed replacement characters is flagged, never reported as clean."""
    rows: list[list[str]] = []
    truncated = False
    try:
        size = p.stat().st_size
        with p.open("rb") as fb:
            sample = fb.read(_CSV_SAMPLE_BYTES)
        encoding, certain = detect_text_encoding(sample, complete=len(sample) >= size)
        with p.open("r", encoding=encoding, errors="replace", newline="") as f:
            for i, row in enumerate(_csv.reader(f)):
                if i >= max_rows:
                    truncated = True
                    break
                rows.append(row)
    except Exception as e:  # noqa: BLE001
        return FileOp(False, error_type="read_error", error_message=str(e))
    # A byte past the sample that the chosen encoding could not decode shows up as
    # U+FFFD; that too makes the read uncertain.
    if certain and any("\ufffd" in c for r in rows for c in r):
        certain = False
    data = {"path": str(p), "kind": "csv", "rows": rows, "row_count": len(rows),
            "col_count": max((len(r) for r in rows), default=0),
            "truncated": truncated, "encoding": encoding}
    evidence = ["csv_parsed", f"rows={len(rows)}", f"encoding:{encoding}"]
    if not certain:
        data["encoding_uncertain"] = True
        data["note"] = ENCODING_UNCERTAIN_NOTE
        evidence.append("encoding_uncertain")
    return FileOp(True, data=data, evidence=evidence)


# ── PowerPoint ──────────────────────────────────────────────────────────────

_A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P_NS = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_R_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_MC_NS = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_C_NS = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
_DGM_NS = "{http://schemas.openxmlformats.org/drawingml/2006/diagram}"
_DGM_URI = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
_CHART_URI = "http://schemas.openxmlformats.org/drawingml/2006/chart"


def _slides_result(p: Path, slides: list[dict], max_chars: int, evidence: str) -> FileOp:
    """One text for the model: every slide under its number and title, notes after it.

    A slide with nothing read is said for what it is: 「只有圖片」 only when that is all
    it holds - a SmartArt or a chart whose words could not be reached is named."""
    parts: list[str] = []
    wordless: list[int] = []
    hidden: list[int] = []
    unread_on: list[int] = []
    said = 0
    for i, sl in enumerate(slides, 1):
        title = (sl.get("title") or "").strip()
        body = [ln for ln in sl.get("lines") or [] if ln.strip() and ln.strip() != title]
        notes = (sl.get("notes") or "").strip()
        unread = list(dict.fromkeys(sl.get("unread") or []))
        said += len(title) + sum(len(ln) for ln in body) + len(notes)
        mark = "（隱藏的投影片）" if sl.get("hidden") else ""
        if sl.get("hidden"):
            hidden.append(i)
        if unread:
            unread_on.append(i)
        if not (title or body or notes):
            wordless.append(i)
            what = (f"（有{'、'.join(unread)}，裡面的字沒讀到）" if unread else "（只有圖片，沒有文字）")
            parts.append(f"【第 {i} 張】{mark}{what}")
            continue
        block = [f"【第 {i} 張】{mark}" + title, *body]
        if unread:
            block.append(f"（這張還有{'、'.join(unread)}，裡面的字沒讀到）")
        if notes:
            block.append("（備忘稿）" + notes)
        parts.append("\n".join(block))
    if slides and len(wordless) == len(slides):
        # Nothing was read, and a page of slide numbers is not content.
        what = "只有圖片或圖表，沒有讀到文字" if unread_on else "都是圖片，沒有可以讀的文字"
        return FileOp(False, error_type="no_text_in_document",
                      error_message=f"這份簡報的 {len(slides)} 張投影片{what}。")
    full = "\n\n".join(parts).strip()
    truncated = len(full) > max_chars
    full = full[:max_chars]
    data = {"path": str(p), "kind": "slides", "text": full, "char_count": said,
            "page_count": len(slides),
            "slide_titles": [sl.get("title") or "" for sl in slides][:200],
            "truncated": truncated}
    if wordless:
        data["slides_without_text"] = wordless
    if hidden:
        data["hidden_slides"] = hidden
    if unread_on:
        data["slides_with_unread_parts"] = unread_on
    return FileOp(True, data=data, evidence=[evidence, f"slides={len(slides)}", f"chars={said}"])


def _paragraphs(node) -> list[str]:
    """The text of each a:p under `node`, runs joined, a line break kept as a break."""
    out: list[str] = []
    for para in node.iter(f"{_A_NS}p"):
        bits: list[str] = []
        for el in para.iter():
            if el.tag == f"{_A_NS}t" and el.text:
                bits.append(el.text)
            elif el.tag == f"{_A_NS}br":
                bits.append("\n")
        text = "".join(bits).strip()
        if text:
            out.append(text)
    return out


def _upright(node, lines: list[str]) -> bool:
    """Is this text typed one character a line to stand upright? Only in a box that is
    tall and narrow: three bullets 甲 / 乙 / 丙 in an ordinary box are three bullets."""
    if len(lines) < 3 or any(len(ln) != 1 for ln in lines):
        return False
    ext = node.find(f"{_P_NS}spPr/{_A_NS}xfrm/{_A_NS}ext")
    try:
        wide, tall = int(ext.get("cx") or 0), int(ext.get("cy") or 0)
    except (AttributeError, ValueError):
        return False
    return wide > 0 and tall >= 2 * wide


def _frame_words(data, uri: str, load) -> list[str]:
    """The words of a SmartArt or a chart, which live in a part of their own."""
    if data is None or load is None:
        return []
    try:
        if uri == _DGM_URI:
            rel = data.find(f"{_DGM_NS}relIds")
            xml = load(rel.get(f"{_R_NS}dm") or "") if rel is not None else None
            return list(dict.fromkeys(_paragraphs(ET.fromstring(xml)))) if xml else []
        if uri == _CHART_URI:
            ref = data.find(f"{_C_NS}chart")
            xml = load(ref.get(f"{_R_NS}id") or "") if ref is not None else None
            if not xml:
                return []
            root = ET.fromstring(xml)
            titles = [" ".join(_paragraphs(t)) for t in root.iter(f"{_C_NS}title")]
            series = [(v.text or "").strip() for ser in root.iter(f"{_C_NS}ser")
                      for v in ser.findall(f"{_C_NS}tx//{_C_NS}v")]
            first = next(iter(root.iter(f"{_C_NS}ser")), None)
            cats = ([(v.text or "").strip() for v in first.findall(f"{_C_NS}cat//{_C_NS}v")][:30]
                    if first is not None else [])
            lines = ["（圖表）" + t for t in titles if t]
            if any(series):
                lines.append("（圖表的數列）" + "、".join(x for x in series if x))
            if any(cats):
                lines.append("（圖表的類別）" + "、".join(x for x in cats if x))
            return lines
    except _TooLarge:
        raise
    except Exception:  # noqa: BLE001 - a part that cannot be read is named as unread
        return []
    return []


def _slide_from_xml(xml: bytes, load=None) -> dict:
    """Title and lines of one slide, shapes read top to bottom, tables row by row.

    `load(relationship id)` gives the bytes of a part the slide points at (a SmartArt's
    data, a chart) or None. What holds words that could not be reached is listed under
    `unread`, so the slide is never called 「只有圖片」."""
    root = ET.fromstring(xml)
    tree = root.find(f"{_P_NS}cSld/{_P_NS}spTree")
    hidden = (root.get("show") or "").lower() in ("0", "false")
    if tree is None:
        return {"title": "", "lines": [], "hidden": hidden}
    title = ""
    shapes: list[tuple[int, int, list[str]]] = []
    unread: list[str] = []

    def place(node) -> tuple[int, int]:
        off = node.find(f".//{_A_NS}off")
        try:
            return int(off.get("y") or 0), int(off.get("x") or 0)
        except (AttributeError, ValueError):
            return 0, 0

    def walk(group, at=None) -> None:
        """`at`: where the group this belongs to stands on the slide. A shape inside a
        group is placed in the group's own coordinates - sorted by those, a group moved
        to the bottom of the slide was read first."""
        nonlocal title
        for node in list(group):
            tag = node.tag
            where = at if at is not None else place(node)
            if tag == f"{_P_NS}grpSp":
                walk(node, where)
            elif tag == f"{_MC_NS}AlternateContent":
                # A box PowerPoint wrote two ways (one holding an equation, say): the
                # first is the one it shows; reading both would say everything twice.
                pick = node.find(f"{_MC_NS}Choice")
                if pick is None:
                    pick = node.find(f"{_MC_NS}Fallback")
                if pick is not None:
                    walk(pick, at)
            elif tag == f"{_P_NS}sp":
                lines = _paragraphs(node)
                if _upright(node, lines):
                    lines = ["".join(lines)]      # upright text typed one character a line
                ph = node.find(f"{_P_NS}nvSpPr/{_P_NS}nvPr/{_P_NS}ph")
                kind = ph.get("type") if ph is not None else ""
                if kind in ("title", "ctrTitle") and lines and not title:
                    title = " ".join(lines)
                    continue
                if kind in ("sldNum", "dt", "ftr"):
                    continue                      # page number / date / footer say nothing
                if lines:
                    shapes.append((*where, lines))
            elif tag == f"{_P_NS}graphicFrame":
                rows = []
                for tr in node.iter(f"{_A_NS}tr"):
                    cells = [" ".join(_paragraphs(tc)) for tc in tr.iter(f"{_A_NS}tc")]
                    if any(cells):
                        rows.append(" | ".join(cells))
                if rows:
                    shapes.append((*where, rows))
                    continue
                data = node.find(f".//{_A_NS}graphicData")
                uri = (data.get("uri") or "") if data is not None else ""
                words = _frame_words(data, uri, load)
                if words:
                    shapes.append((*where, words))
                elif uri == _DGM_URI:
                    unread.append("SmartArt 圖形")
                elif uri == _CHART_URI:
                    unread.append("圖表")

    walk(tree)
    shapes.sort(key=lambda sh: (sh[0], sh[1]))
    return {"title": title, "lines": [ln for _y, _x, lines in shapes for ln in lines],
            "hidden": hidden, "unread": unread}


def _rels(z: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """{rId: (type, target path inside the zip)} of one part."""
    folder, name = part.rsplit("/", 1)
    try:
        root = ET.fromstring(_part(z, f"{folder}/_rels/{name}.rels"))
    except (KeyError, ET.ParseError):
        return {}
    out = {}
    for rel in root.iter(f"{_REL_NS}Relationship"):
        target = rel.get("Target") or ""
        if target.startswith("/"):
            path = target.lstrip("/")
        else:
            pieces: list[str] = folder.split("/")
            for piece in target.split("/"):
                if piece == "..":
                    pieces = pieces[:-1]
                elif piece and piece != ".":
                    pieces.append(piece)
            path = "/".join(pieces)
        out[rel.get("Id") or ""] = ((rel.get("Type") or "").rsplit("/", 1)[-1], path)
    return out


def _read_pptx(p: Path, max_chars: int) -> FileOp:
    """Slides in the order the presentation shows them, each with its notes.

    Read from the file's own XML: the presentation lists its slides in order, a slide
    file's number is only the order it was made in."""
    try:
        with zipfile.ZipFile(p) as z:
            names = set(z.namelist())
            order: list[str] = []
            try:
                pres = ET.fromstring(_part(z, "ppt/presentation.xml"))
                rels = _rels(z, "ppt/presentation.xml")
                for sld in pres.iter(f"{_P_NS}sldId"):
                    kind, path = rels.get(sld.get(f"{_R_NS}id") or "", ("", ""))
                    if kind == "slide" and path in names:
                        order.append(path)
            except (KeyError, ET.ParseError):
                order = []
            if not order:                         # a damaged list: the slides as numbered
                def number(n: str) -> int:
                    digits = "".join(ch for ch in n.rsplit("/", 1)[-1] if ch.isdigit())
                    return int(digits or 0)
                order = sorted((n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml")),
                               key=number)
            if not order:
                return FileOp(False, error_type="document_parse_error",
                              error_message="這個簡報檔裡找不到投影片")
            slides: list[dict] = []
            for path in order:
                slide_rels = _rels(z, path)

                def load(rid: str, _rels_of=slide_rels):
                    target = _rels_of.get(rid, ("", ""))[1]
                    return _part(z, target) if target in names else None

                slide = _slide_from_xml(_part(z, path), load)
                for kind, target in slide_rels.values():
                    if kind == "notesSlide" and target in names:
                        notes_root = ET.fromstring(_part(z, target))
                        notes = []
                        for sp in notes_root.iter(f"{_P_NS}sp"):
                            ph = sp.find(f"{_P_NS}nvSpPr/{_P_NS}nvPr/{_P_NS}ph")
                            if ph is not None and ph.get("type") == "body":
                                notes.extend(_paragraphs(sp))
                        slide["notes"] = "\n".join(notes)
                slides.append(slide)
    except zipfile.BadZipFile:
        return FileOp(False, error_type="document_parse_error",
                      error_message="這不是有效的 PowerPoint 檔")
    except ET.ParseError as e:
        return FileOp(False, error_type="document_parse_error", error_message=str(e))
    except _TooLarge:
        raise
    except Exception as e:  # noqa: BLE001
        return FileOp(False, error_type="read_error", error_message=str(e))
    return _slides_result(p, slides, max_chars, "pptx_extracted")


# ── OpenDocument (.odt / .odp / .ods) ───────────────────────────────────────

_ODF_TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_ODF_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
_ODF_OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
_ODF_DRAW = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
_ODF_PRES = "{urn:oasis:names:tc:opendocument:xmlns:presentation:1.0}"


def _odf_protected(z: zipfile.ZipFile) -> bool:
    """A file saved with a password: its manifest says how each part was encrypted."""
    try:
        return b"encryption-data" in _part(z, "META-INF/manifest.xml")
    except (KeyError, _TooLarge):
        return False


def _odf_body(p: Path) -> tuple[ET.Element | None, FileOp | None]:
    try:
        with zipfile.ZipFile(p) as z:
            if _odf_protected(z):
                return None, FileOp(False, error_type="document_protected", error_message=_PROTECTED_MSG)
            xml = _part(z, "content.xml")
        root = ET.fromstring(xml)
    except (KeyError, zipfile.BadZipFile, ET.ParseError):
        return None, FileOp(False, error_type="document_parse_error",
                            error_message="這不是有效的 OpenDocument 檔")
    except _TooLarge:
        raise
    except Exception as e:  # noqa: BLE001
        return None, FileOp(False, error_type="read_error", error_message=str(e))
    return root.find(f"{_ODF_OFFICE}body"), None


def _count(raw, least: int = 1) -> int:
    """A repeat count as the file wrote it; anything that is not a number counts once."""
    try:
        return max(least, int(str(raw).strip()))
    except (TypeError, ValueError):
        return least


# Not the document's words: a sentence somebody deleted with changes tracked (it is still
# in the file, and was read ahead of the sentence that replaced it - a contract's 「百分之
# 三十」 before its 「百分之十五」), and a comment with its author and time.
_ODF_NOT_CONTENT = (f"{_ODF_TEXT}tracked-changes", f"{_ODF_OFFICE}annotation",
                    f"{_ODF_OFFICE}annotation-end")


def _odf_line(node) -> str:
    """The text of one paragraph or heading: spaces, tabs and breaks as written, and
    not the paragraphs of a text box or shape that hangs inside it (they are read by
    themselves), nor a comment put on it."""
    bits: list[str] = [node.text or ""]
    for child in node:
        tag = child.tag
        if tag == f"{_ODF_TEXT}s":
            bits.append(" " * min(_count(child.get(f"{_ODF_TEXT}c")), 200))
        elif tag == f"{_ODF_TEXT}tab":
            bits.append("\t")
        elif tag == f"{_ODF_TEXT}line-break":
            bits.append("\n")
        elif not (tag.startswith(_ODF_DRAW) or tag == f"{_ODF_TEXT}note" or tag in _ODF_NOT_CONTENT):
            bits.append(_odf_line(child))
        bits.append(child.tail or "")
    return "".join(bits)


def _odf_lines(node) -> list[str]:
    out: list[str] = []

    def walk(el) -> None:
        if el.tag in _ODF_NOT_CONTENT:
            return
        if el.tag in (f"{_ODF_TEXT}p", f"{_ODF_TEXT}h"):
            line = _odf_line(el).strip()
            if line:
                out.append(line)
        for child in el:
            walk(child)

    walk(node)
    return out


def _read_odf_text(p: Path, max_chars: int) -> FileOp:
    body, failed = _odf_body(p)
    if failed is not None:
        return failed
    if body is None:
        return FileOp(False, error_type="document_parse_error", error_message="這個檔案裡找不到內文")
    pages = list(body.iter(f"{_ODF_DRAW}page"))
    if pages:                                     # a presentation: one block per slide
        slides = []
        for page in pages:
            lines, notes = [], []
            for child in page:
                (notes if child.tag == f"{_ODF_PRES}notes" else lines).extend(_odf_lines(child))
            slides.append({"title": lines[0] if lines else "", "lines": lines[1:], "notes": "\n".join(notes)})
        return _slides_result(p, slides, max_chars, "odp_extracted")
    lines = _odf_lines(body)
    full = "\n".join(lines).strip()
    truncated = len(full) > max_chars
    full = full[:max_chars]
    return FileOp(True, data={"path": str(p), "kind": "word", "text": full,
                              "char_count": len(full), "paragraph_count": len(lines),
                              "truncated": truncated},
                  evidence=["odt_extracted", f"chars={len(full)}"])


_ODS_MAX_REPEAT = 200      # a run of identical EMPTY rows longer than this is filler
_ODS_MAX_COLS = 2_000      # a row is not wider than this (one cell 「repeated 3,000,000 times」)


def _ods_cell(cell) -> object:
    kind = cell.get(f"{_ODF_OFFICE}value-type") or ""
    if kind in ("float", "currency", "percentage"):
        raw = cell.get(f"{_ODF_OFFICE}value") or ""
        try:
            number = float(raw)
            return int(number) if number.is_integer() and "." not in raw else number
        except ValueError:
            pass
    if kind == "date" and cell.get(f"{_ODF_OFFICE}date-value"):
        return cell.get(f"{_ODF_OFFICE}date-value")
    return "\n".join(_odf_lines(cell))


def _ods_row(row) -> tuple[list, bool]:
    """The cells of one row as written - an empty run inside the row keeps its length, so
    what follows stays in its column - and whether the row was wider than is kept."""
    cells: list = []
    clipped = False
    for cell in row:
        if cell.tag not in (f"{_ODF_TABLE}table-cell", f"{_ODF_TABLE}covered-table-cell"):
            continue
        value = _ods_cell(cell)
        times = _count(cell.get(f"{_ODF_TABLE}number-columns-repeated"))
        room = _ODS_MAX_COLS - len(cells)
        if times > room:
            clipped = clipped or value != ""
            times = max(room, 0)
        cells.extend([value] * times)
    while cells and cells[-1] == "":
        cells.pop()
    return cells, clipped


def _read_ods(p: Path, max_rows: int) -> FileOp:
    """Every sheet, in order, within one shared row budget - the shape _read_xlsx gives.

    Read as it streams by, each row let go once it is taken: a 5 MB .ods holds some
    70 MB of XML, and building all of it took 600 MB to hand back 2,000 rows."""
    table_tag, row_tag = f"{_ODF_TABLE}table", f"{_ODF_TABLE}table-row"
    sheets: list[dict] = []
    blocks: list[list[list]] = []
    names: list[str] = []
    cut_sheets: list[str] = []
    skipped: list[str] = []
    budget = max_rows
    wide = False
    try:
        with zipfile.ZipFile(p) as z:
            if _odf_protected(z):
                return FileOp(False, error_type="document_protected", error_message=_PROTECTED_MSG)
            with z.open("content.xml") as stream:
                depth = 0
                rows: list[list] = []
                name = ""
                cut = taking = False
                for event, el in ET.iterparse(stream, events=("start", "end")):
                    tag = el.tag
                    if tag == table_tag and event == "start":
                        depth += 1
                        if depth == 1:
                            name = el.get(f"{_ODF_TABLE}name") or f"工作表{len(names) + 1}"
                            names.append(name)
                            taking = len(names) <= MAX_SHEETS and budget > 0
                            if not taking:
                                skipped.append(name)
                            rows, cut = [], False
                    elif tag == table_tag:
                        if depth == 1:
                            if taking:
                                while rows and not rows[-1]:
                                    rows.pop()
                                budget -= len(rows)
                                if cut:
                                    cut_sheets.append(name)
                                sheets.append({"name": name, "row_count": len(rows),
                                               "col_count": max((len(r) for r in rows), default=0),
                                               "truncated": cut})
                                blocks.append(rows)
                            el.clear()
                        depth -= 1
                    elif tag == row_tag and event == "end" and depth == 1:
                        if taking and not cut:
                            cells, clipped = _ods_row(el)
                            wide = wide or clipped
                            times = _count(el.get(f"{_ODF_TABLE}number-rows-repeated"))
                            for _ in range(times if cells else min(times, _ODS_MAX_REPEAT)):
                                if len(rows) >= budget:
                                    # The empty filler a sheet ends with (「repeat this
                                    # empty row 1,048,000 times」) is not content cut short:
                                    # a sheet read whole was called truncated, and so was
                                    # the one-row sheet after it.
                                    cut = bool(cells)
                                    break
                                rows.append(list(cells))
                        el.clear()                    # the row is taken: its cells are let go
    except (KeyError, zipfile.BadZipFile, ET.ParseError):
        return FileOp(False, error_type="document_parse_error",
                      error_message="這不是有效的 OpenDocument 檔")
    if not names:
        return FileOp(False, error_type="document_parse_error", error_message="這個試算表裡找不到工作表")
    if len(blocks) == 1:
        all_rows = blocks[0]
    else:
        all_rows = []
        for sh, sheet_rows in zip(sheets, blocks):
            all_rows.append([f"【工作表：{sh['name']}】"])
            all_rows.extend(sheet_rows)
    row_count = sum(sh["row_count"] for sh in sheets)
    data = {"path": str(p), "kind": "excel", "active_sheet": names[0] if names else "",
            "sheet_names": names, "sheets": sheets, "rows": all_rows, "row_count": row_count,
            "col_count": max((sh["col_count"] for sh in sheets), default=0),
            "truncated": bool(cut_sheets or skipped or wide)}
    if cut_sheets:
        data["truncated_sheets"] = cut_sheets
    if skipped:
        data["skipped_sheets"] = skipped
    if wide:
        data["rows_cut_at_columns"] = _ODS_MAX_COLS
    return FileOp(True, data=data, evidence=["ods_extracted", f"sheets={len(sheets)}", f"rows={row_count}"])


# ── The old formats, through an office suite ────────────────────────────────

def _suite_failure(p: Path, why: str) -> FileOp:
    """Why an old-format file was not read, said for what it was. 「No office software
    here」 is one thing; a program that IS here and could not open this file is another
    (it used to be told as the first, with an offer to install what was not missing)."""
    from app.files import office_suites

    if why in office_suites.NOT_INSTALLED:
        return FileOp(False, error_type="needs_office_suite", error_message=(
            f"{p.suffix} 是舊格式，要靠辦公室軟體（Microsoft Office、WPS Office 或 LibreOffice）"
            "才打得開，這台電腦上沒有，所以這個檔案還沒讀到。" + office_suites.WAY_ON))
    if why == "office_error:password_protected":
        return FileOp(False, error_type="document_protected", error_message=_PROTECTED_MSG)
    if why == office_suites.ASKED:
        return FileOp(False, error_type="document_asks_a_question", error_message=(
            "打開這個檔案時，辦公室軟體跳出了要人回答的視窗（最常見的是檔案有密碼保護），"
            "所以沒辦法自動讀；那個視窗我已經關掉。有密碼的話，請先拿掉密碼另存一份再給我。"))
    if why == "office_timeout":
        return FileOp(False, error_type="office_could_not_open", error_message=(
            "這台電腦上的辦公室軟體打開這個檔案太久沒有回應，我先停下來了，內容還沒讀到。"))
    return FileOp(False, error_type="office_could_not_open", error_message=(
        "這台電腦上的辦公室軟體打不開這個檔案（可能是檔案損壞，或有密碼保護），所以內容還沒讀到。"))


def _read_through_a_suite(p: Path, max_chars: int, max_rows: int, *, opened_as: str = "") -> FileOp:
    """.doc / .xls / .ppt / .rtf: an office suite on this computer saves a modern copy
    in a temporary folder, the copy is read, and the folder is removed again."""
    import shutil
    import tempfile

    from app.files import office_suites

    kind = office_suites.kind_of(p.suffix)
    work = Path(tempfile.mkdtemp(prefix="xiaoyan_read_"))
    try:
        copy = work / ("copy" + office_suites.MODERN_SUFFIX[kind])
        named = {"opened_as": opened_as} if opened_as else {}
        why, suite = office_suites.convert(p, copy, office_suites.MODERN, **named)
        if why:
            return _suite_failure(p, why)
        op = read_document(str(copy), max_chars=max_chars, max_rows=max_rows)
        if op.ok:
            op.data["path"] = str(p)
            op.data["read_with"] = suite
            op.evidence = [*list(op.evidence or []), f"converted_with:{suite}"]
        return op
    finally:
        shutil.rmtree(work, ignore_errors=True)
