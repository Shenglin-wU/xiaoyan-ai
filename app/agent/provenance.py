"""Every value put in a table has to come from something actually read.

Reliability test, 2026-11-15: asked to copy six listings from a website into Excel, the
model invented the names twice (「楊梅範例社區三房」 became 「民生路景觀戶」) and twice copied
an Excel left on the disk by an earlier run while saying the data came from the website.
Each time the reply said 「已完成」. The completion checks only asked whether a file had
been made.

So before a table is saved, its values are compared with what this turn really saw:
every tool result the model was shown, what the owner wrote, and the last few messages
of the conversation (the data may have been read a turn earlier). Compared loosely
enough for honest reformatting (spaces, full-width, 「1,288 萬」 for 12880000, a column
cut from a longer line), strictly enough that a name nobody read does not pass.

  * A table with values that were never read is sent back ONCE, unsaved, naming them,
    with the way out: copy them as read, or write 「待補」.
  * If it is saved anyway, the reply must say which values have no source, and the
    turn is not 「done」.
  * When the owner asked for a WEBSITE's data, values found only in files on this
    computer do not count: that was the old-file copy.

Not a judgement of prose: long text (an ad, a paragraph) is the model's own writing and
is not checked. Small whole numbers (counts, a row number) are not checked either.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

CHECKED_TOOLS = frozenset({"create_spreadsheet", "spreadsheet_edit"})
REFUSED = "values_without_source"

# Tools whose results are what was READ from the website / screen, from this computer's
# files, or that only make things (their arguments are the model's, not a source).
_LOCAL_SOURCES = ("file_", "docs_", "spreadsheet_analyze", "office_live_read", "recall_")
_MAKING = frozenset({"create_spreadsheet", "spreadsheet_edit", "create_document", "create_pdf",
                     "create_presentation", "document_edit", "file_write", "request_tools"})
_PLACEHOLDER_RE = re.compile(r"^(?:待補|待確認|缺|缺少|無|沒有|未提供|不明|未知|n/?a|none|null|-+|—+|是|否|有|x|v|✓)$"
                             r"|^(?:待補|待確認|缺少|缺|無|沒有|未提供|不明)[（(：:「\s]"
                             # 「屋主未定」「缺漏」「價格不詳」: saying a value is not known.
                             r"|^.{0,4}(?:未定|待定|不詳|缺漏|未提供|未知|待補|待確認|未填|未給)$", re.I)
# A column the model writes itself - a note, what is missing, a status, an ad - is its
# own words, not data copied from somewhere (scenario test, 2026-11-15: 「格局/備註」 and
# 「缺失資料」 beside the listing columns).
_COMMENTARY_HEADER_RE = re.compile(r"備註|說明|註記|缺失|缺少|缺漏|狀態|文案|廣告|特色|建議|摘要|評語|心得|"
                                   r"note|remark|comment|status|description|summary|copy", re.I)
_NUMBER_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(萬|億|千)?")
_WEBSITE_RE = re.compile(r"https?://|網站|網頁|官網|頁面上|website", re.I)
_LOCAL_FILE_RE = re.compile(r"\.(?:xlsx?|csv|docx?|pdf|txt|pptx?)\b|資料夾|桌面上的|檔案裡", re.I)
LONG_TEXT = 60                       # longer cells are the model's own writing (an ad, a note)
_MAX_LISTED = 8


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKC", str(text or "")).lower()
    return re.sub(r"[\s\W_]+", "", t, flags=re.UNICODE)


def _number_groups(text: str) -> list[set[float]]:
    """Each number in the text: as written and with 萬 / 億 / 千 applied."""
    out: list[set[float]] = []
    for m in _NUMBER_RE.finditer(unicodedata.normalize("NFKC", str(text or ""))):
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        group = {value}
        unit = m.group(2)
        if unit:
            group.add(value * {"萬": 10_000, "億": 100_000_000, "千": 1_000}[unit])
        out.append(group)
    return out


def _numbers(text: str) -> set[float]:
    return {n for group in _number_groups(text) for n in group}


# A column headed 「總價(萬元)」 holds 1288 for 12,880,000: the same number in another unit.
_SCALES = (1.0, 10_000.0, 1e-4, 1_000.0, 1e-3, 100_000_000.0, 1e-8, 100.0, 0.01)


def _matches(value: float, numbers: set[float]) -> bool:
    for scale in _SCALES:
        v = value * scale
        if any(abs(v - n) <= max(0.005 * abs(n), 0.05) for n in numbers):
            return True
    return False


def note(ctx: dict, name: str, result: Any) -> None:
    """Keep what a tool showed the model this turn, by where it came from."""
    if name in _MAKING or not getattr(result, "success", False):
        return
    try:
        text = result.content_for_llm()
    except Exception:  # noqa: BLE001
        return
    kind = "local" if name.startswith(_LOCAL_SOURCES) else "read"
    bucket = ctx.setdefault("_provenance_sources", [])
    bucket.append({"kind": kind, "tool": name, "text": text[:200_000]})


def has_reads(ctx: dict) -> bool:
    return bool(ctx.get("_provenance_sources"))


def _looks_like_headers(row: Any) -> bool:
    return (isinstance(row, (list, tuple)) and bool(row)
            and all(isinstance(c, str) and 0 < len(c.strip()) <= 12 and not re.search(r"\d", c) for c in row))


def _cells(name: str, args: dict) -> list[Any]:
    """The data values a table call would write. Header rows are labels, not data, and
    a column the model writes itself (notes, what is missing, an ad) is left out."""
    args = args or {}
    values: list[Any] = []
    if name == "create_spreadsheet":
        sheets = args.get("sheets") or [{"rows": args.get("rows") or [], "headers": args.get("headers")}]
        for sheet in sheets:
            rows = [r for r in (sheet or {}).get("rows") or []]
            headers = list((sheet or {}).get("headers") or args.get("headers") or [])
            if not headers and rows and _looks_like_headers(rows[0]):
                headers, rows = list(rows[0]), rows[1:]
            skip = {i for i, h in enumerate(headers) if _COMMENTARY_HEADER_RE.search(str(h or ""))}
            for row in rows:
                cells = row if isinstance(row, (list, tuple)) else [row]
                values.extend(c for i, c in enumerate(cells) if i not in skip)
    elif name == "spreadsheet_edit":
        values.extend((c or {}).get("value") for c in args.get("cells") or [] if isinstance(c, dict))
        for row in args.get("append_rows") or []:
            values.extend(row if isinstance(row, (list, tuple)) else [row])
    return values


def _bigram_cover(value: str, blob: str) -> float:
    grams = [value[i:i + 2] for i in range(len(value) - 1)]
    if not grams:
        return 1.0
    return sum(1 for g in grams if g in blob) / len(grams)


def _found(value: Any, blob: str, numbers: set[float], blob_words: str = "") -> bool:
    if isinstance(value, bool) or value is None or isinstance(value, dict):
        return True
    if isinstance(value, (int, float)):
        if float(value).is_integer() and abs(value) < 100:
            return True
        return _matches(float(value), numbers)
    text = str(value).strip()
    if not text or len(text) > LONG_TEXT or _PLACEHOLDER_RE.match(text) or text.startswith("="):
        return True
    norm = _norm(text)
    if len(norm) < 2 or norm in blob:
        return True
    groups = _number_groups(text)
    if groups:
        for group in groups:
            if all(n.is_integer() and n < 100 for n in group):
                continue
            if not any(_matches(n, numbers) for n in group):
                return False
        # The words around the numbers, against the read text without its numbers
        # (「民生路100號5樓」 → 民生路號樓 is read as 民生路…號…樓).
        words = re.sub(r"[\d.]", "", norm)
        return len(words) < 2 or _bigram_cover(words, blob_words or re.sub(r"[\d.]", "", blob)) >= 0.85
    return _bigram_cover(norm, blob) >= 0.85


def _conversation_text(conversation_id: str) -> str:
    if not conversation_id:
        return ""
    try:
        from app.db import database

        rows = database.recent_messages(conversation_id, limit=8) or []
    except Exception:  # noqa: BLE001
        return ""
    out = []
    for r in rows:
        out.append(str(r.get("content") if isinstance(r, dict) else getattr(r, "content", r)))
    return "\n".join(out)


def unsourced(ctx: dict, name: str, args: dict, *, owner_text: str = "",
              conversation_id: str = "") -> dict[str, Any]:
    """{'values': [...not found anywhere...], 'local_only': [...found only in this
    computer's files while the owner asked for a website's data]}."""
    sources = ctx.get("_provenance_sources") or []
    if not sources:
        return {"values": [], "local_only": []}
    talk = owner_text + "\n" + _conversation_text(conversation_id)
    read_text = "\n".join(s["text"] for s in sources if s["kind"] != "local") + "\n" + talk
    local_text = "\n".join(s["text"] for s in sources if s["kind"] == "local")
    blob_read, blob_local = _norm(read_text), _norm(local_text)
    nums_read, nums_local = _numbers(read_text), _numbers(local_text)
    wants_website = bool(_WEBSITE_RE.search(owner_text or "")) and not _LOCAL_FILE_RE.search(owner_text or "")
    missing: list[str] = []
    local_only: list[str] = []
    words_read = re.sub(r"[\d.]", "", blob_read)
    words_local = re.sub(r"[\d.]", "", blob_local)
    for value in _cells(name, args):
        if _found(value, blob_read, nums_read, words_read):
            continue
        shown = str(value).strip()[:30]
        if _found(value, blob_local, nums_local, words_local):
            if wants_website and shown not in local_only:
                local_only.append(shown)
            continue
        if shown not in missing:
            missing.append(shown)
    return {"values": missing, "local_only": local_only}


def send_back_message(report: dict[str, Any]) -> str:
    parts = []
    if report.get("values"):
        parts.append("這些值在這一輪讀到的資料裡找不到：「" + "」「".join(report["values"][:_MAX_LISTED]) + "」"
                     + ("等" if len(report["values"]) > _MAX_LISTED else ""))
    if report.get("local_only"):
        parts.append("這些值只出現在這台電腦上的檔案裡，不是使用者要的網站資料：「"
                     + "」「".join(report["local_only"][:_MAX_LISTED]) + "」")
    return ("表格還沒存。" + "；".join(parts) + "。請照實際讀到的原文填（必要時再讀一次頁面或檔案），"
            "數字的計算用 data_analyze 或公式；真的沒有讀到的欄位填「待補」，不要自己編。")


def disclosure(report: dict[str, Any]) -> str:
    """What the reply must say when the table was saved with unsourced values anyway."""
    lines = []
    if report.get("values"):
        lines.append("表格裡這些內容，我在這次讀到的資料裡找不到來源，請你核對："
                     + "、".join(report["values"][:_MAX_LISTED]))
    if report.get("local_only"):
        lines.append("這些內容來自這台電腦上的檔案，不是你指定的網站："
                     + "、".join(report["local_only"][:_MAX_LISTED]))
    return "\n".join(lines)
