"""Document-reading tool (Phase 4 general capability).

`file_read_document` extracts the CONTENT of a Word / Excel / PDF / CSV (or plain
text) file into text/rows the model can work with — the missing half of 小言's
"read files" capability (the existing `file_read` only handles plain text).

Qualified per the tool contract: schema + explicit payload mapper + real handler
(app.files.document_reader) + capability + per-workspace permission enforcement
(workspace_policy) + the global safety white-wall + post-execution verification
(verified only when real content was extracted) + an integration test that records
the manifest. Read-only, low risk. Never returns raw bytes; honest on a corrupt
file, an unsupported type, or a missing format backend.
"""

from __future__ import annotations

from app.files import document_reader, workspace_policy
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _fs_available() -> bool:
    return True  # local file system is always present; per-format backends checked at read time


def _denied(path: str) -> ToolResult:
    reason = workspace_policy.deny_reason(path, "read")
    msg = ("這個位置是系統或敏感資料夾（例如系統、AppData、回收桶、憑證），為了安全我不能讀取。"
           "你指定一般的檔案（桌面、文件、下載、其他磁碟）就可以。")
    return results.fail(reason, msg, data={"path": path})


def _summary(d: dict) -> str:
    kind = d.get("kind")
    if kind in ("word", "pdf", "text", "slides"):
        extra = f"，共 {d.get('page_count')} 頁" if kind == "pdf" else ""
        if kind == "slides":
            wordless = d.get("slides_without_text") or []
            extra = f"，共 {d.get('page_count')} 張投影片" + (
                f"（其中 {len(wordless)} 張只有圖片，沒有文字）" if wordless else "")
        tail = "（內容較長，已截斷）" if d.get("truncated") else ""
        out = f"已讀取{_kind_label(kind)}，取得約 {d.get('char_count', 0)} 字{extra}{tail}。"
    elif kind in ("excel", "csv"):
        sheets = d.get("sheets") or []
        extra = f"（{len(sheets)} 個工作表：{'、'.join(s['name'] for s in sheets)}）" if len(sheets) > 1 else ""
        tail = "（資料較多，已截斷）" if d.get("truncated") else ""
        cut = d.get("truncated_sheets") or []
        skipped = d.get("skipped_sheets") or []
        if cut:
            tail += f"（工作表「{'、'.join(cut)}」只讀了前面一部分）"
        if skipped:
            tail += f"（工作表「{'、'.join(skipped)}」沒有讀到）"
        out = (f"已讀取{_kind_label(kind)}{extra}，共 {d.get('row_count', 0)} 列、"
               f"{d.get('col_count', 0)} 欄{tail}。")
    else:
        out = "已讀取檔案內容。"
    if d.get("encoding_uncertain"):
        out += "但無法確定文字編碼，部分文字可能是亂碼，內容不一定可靠。"
    return out


def _kind_label(kind: str) -> str:
    return {"word": "Word 文件", "excel": "Excel 試算表", "pdf": "PDF 文件",
            "csv": "CSV 資料", "text": "文字檔", "slides": "PowerPoint 簡報"}.get(kind, "檔案")


def _read_doc(payload: dict) -> ToolResult:
    path = payload["path"]
    if not workspace_policy.can_read(path):
        return _denied(path)
    op = document_reader.read_document(path)
    if not op.ok:
        return results.fail(op.error_type or "document_error", op.error_message or "",
                            data=op.data)
    d = op.data
    # Verified only when REAL content was extracted (a non-empty doc that yields
    # nothing — e.g. a scanned PDF — is executed-but-unverified, not a fake success).
    # Text decoded with replacement characters is not the file's content either.
    got_content = ((bool(d.get("char_count")) or bool(d.get("row_count")))
                   and not d.get("encoding_uncertain"))
    return results.ok(_summary(d), d, executed=True, verified=got_content,
                      verification_evidence=op.evidence)


def _map(args: dict) -> dict:
    return {"path": args.get("path", "")}


# ── Search INSIDE files ─────────────────────────────────────────────────────
# 「下載資料夾裡哪些檔案有提到報價？」 had no tool that looks inside: file_search matches
# names only, so the answer was either a bare listing or one read per file.
# The old formats (.doc / .xls / .ppt) are not searched: each is opened through an
# office suite, seconds a file, and a folder holds hundreds.
_TEXT_SUFFIXES = (".txt", ".md", ".csv", ".log", ".json", ".html", ".htm",
                  ".docx", ".xlsx", ".pdf", ".pptx", ".odt", ".ods", ".odp")
_TEXT_SEARCH_BUDGET_S = 12.0
_TEXT_SEARCH_MAX_FILES = 3000
_NAME_PASS_S = 4.0
_TEXT_SEARCH_MAX_BYTES = 8 * 1024 * 1024


def _document_text(data: dict) -> str:
    if data.get("text") or data.get("content"):
        return str(data.get("text") or data.get("content") or "")
    rows = data.get("rows") or []
    if not rows and data.get("sheets"):
        rows = [r for sh in data["sheets"] for r in (sh.get("rows") or [])]
    return "\n".join(" ".join(str(c) for c in (r if isinstance(r, (list, tuple)) else [r]))
                     for r in rows)


def _snippet(text: str, at: int, width: int = 30) -> str:
    start, end = max(0, at - width), min(len(text), at + width)
    return ("…" if start else "") + " ".join(text[start:end].split()) + ("…" if end < len(text) else "")


def _search_text(payload: dict) -> ToolResult:
    import os
    import time
    from pathlib import Path

    from app.files.service import _SEARCH_SKIP_DIRS

    root, needle = str(payload.get("root") or ""), str(payload.get("text") or "").strip()
    limit = max(1, min(int(payload.get("max_results") or 30), 100))
    if not needle:
        return results.fail("empty_query", "請告訴我要找哪些字。")
    base = Path(root)
    if not base.is_dir():
        return results.fail("not_found", "要搜尋的資料夾不存在。", data={"root": root})
    if not workspace_policy.can_read(str(base)):
        # What the owner sent 小言 sits under a blocked AppData folder: look there
        # instead of refusing (the same rule as file_search).
        from app.tools.files import own_roots_under

        own = own_roots_under(str(base))
        if not own:
            return _denied(str(base))
        base = Path(own[0])

    low = needle.lower()
    asked_kinds = [k for k in (payload.get("kinds") or [])]
    suffixes = tuple(k for k in asked_kinds if k in _TEXT_SUFFIXES)
    if not asked_kinds:
        suffixes = _TEXT_SUFFIXES
    # The old formats are not opened here (seconds each through an office suite). They
    # are still looked at by name and COUNTED: 「完整看過的 1 個檔案，沒有一個提到」 was
    # said of a folder whose two .doc and one .xls were in no list at all, and asking
    # for .doc searched every other kind instead.
    old_kinds = tuple(k for k in document_reader.LEGACY_SUFFIXES if not asked_kinds or k in asked_kinds)
    old_format: list[str] = []
    matches: list[dict] = []
    # Only a file read in full, in a known encoding, can be said NOT to mention the
    # words. 「看了 3 個檔案的內容，沒有一個提到…」 used to be said while large files
    # were skipped uncounted, long files were only half read, a cp950 CSV was
    # searched as 「���」 and all but one Excel sheet were never opened.
    scanned = full_reads = 0
    too_large: list[str] = []
    not_allowed: list[str] = []
    unreadable: list[str] = []
    partial: list[str] = []
    truncated = False
    deadline = time.monotonic() + _TEXT_SEARCH_BUDGET_S
    # The budget was checked between files only: one large PDF in Downloads took ~60 s
    # by itself and the turn sat on a 73 s search (free-key benchmark, 2026-11-05). Each
    # read now waits only for what is left of the budget; a read still running then is
    # left to finish on its own and the search says it stopped early.
    import concurrent.futures

    readers = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="text_search")
    slow: list[str] = []
    names_only = False
    for current, dirnames, filenames in os.walk(base):
        # The walk itself is bounded too: folders of photos or videos hold no file it
        # opens, so a check inside the file loop never ran there (review, 2026-11-07).
        if time.monotonic() > deadline + _NAME_PASS_S:
            truncated = True
            break
        dirnames[:] = [d for d in dirnames if d not in _SEARCH_SKIP_DIRS]
        for name in filenames:
            p = Path(current) / name
            if p.suffix.lower() in old_kinds:
                if low in p.name.lower() and workspace_policy.can_read(str(p)):
                    matches.append({"path": str(p), "name": p.name, "snippet": "（檔名就有）"})
                elif len(old_format) < 200:
                    old_format.append(p.name)
                continue
            if p.suffix.lower() not in suffixes:
                continue
            if scanned >= _TEXT_SEARCH_MAX_FILES or len(matches) >= limit:
                truncated = True
                break
            if names_only or time.monotonic() > deadline:
                # Out of time for opening files: the rest are still looked at by name,
                # for a few seconds more - walking all 800 folders of a Downloads took 38 s.
                truncated = True
                names_only = True
                if time.monotonic() > deadline + _NAME_PASS_S:
                    names_only = False
                    break
                if low in p.name.lower() and workspace_policy.can_read(str(p)):
                    matches.append({"path": str(p), "name": p.name, "snippet": "（檔名就有）"})
                continue
            try:
                if p.stat().st_size > _TEXT_SEARCH_MAX_BYTES:
                    too_large.append(p.name)
                    continue
            except OSError:
                unreadable.append(p.name)
                continue
            if not workspace_policy.can_read(str(p)):
                not_allowed.append(p.name)
                continue
            scanned += 1
            if low in p.name.lower():
                # 「裡面有跟契約有關的嗎」: a file called …契約書.pdf is about it - no need
                # to open it to say so.
                matches.append({"path": str(p), "name": p.name, "snippet": "（檔名就有）"})
                continue
            job = readers.submit(document_reader.read_document, str(p),
                                 max_chars=200_000, max_rows=5_000, through_suite=False)
            try:
                op = job.result(timeout=max(0.5, deadline - time.monotonic()))
            except concurrent.futures.TimeoutError:
                slow.append(p.name)
                truncated = names_only = True
                continue
            except Exception:  # noqa: BLE001 - one unreadable file never ends the search
                unreadable.append(p.name)
                continue
            if not op.ok and op.error_type == "old_format_not_opened":
                if len(old_format) < 200:
                    old_format.append(p.name)                 # an old file under a modern name
                continue
            if not op.ok:
                unreadable.append(p.name)
                continue
            text = _document_text(op.data)
            at = text.lower().find(low)
            if at >= 0:
                matches.append({"path": str(p), "name": p.name, "snippet": _snippet(text, at)})
            elif op.data.get("truncated") or op.data.get("encoding_uncertain"):
                partial.append(p.name)
            else:
                full_reads += 1
        if truncated and not names_only:
            break
    readers.shutdown(wait=False, cancel_futures=True)

    summary = _search_summary(base.name or str(base), needle, matches, full_reads,
                              too_large, not_allowed, unreadable, partial, truncated, old_format)
    return results.ok(summary, {"root": str(base), "text": needle, "matches": matches,
                                "old_format_not_opened": old_format[:20],
                                "scanned": scanned, "read_in_full": full_reads,
                                "truncated": truncated,
                                "unreadable": len(unreadable), "unreadable_files": unreadable[:20],
                                "too_large_files": too_large[:20],
                                "not_allowed_files": not_allowed[:20],
                                "partially_read_files": partial[:20],
                                "too_slow_files": slow[:5]},
                      executed=True, verified=bool(matches) or full_reads > 0,
                      verification_evidence=[f"files_read:{scanned}", f"read_in_full:{full_reads}",
                                             f"matches:{len(matches)}"])


def _names(files: list[str], n: int = 5) -> str:
    shown = "、".join(files[:n])
    return shown + (f" 等 {len(files)} 個" if len(files) > n else "")


def _search_summary(where: str, needle: str, matches: list[dict], full_reads: int,
                    too_large: list[str], not_allowed: list[str], unreadable: list[str],
                    partial: list[str], truncated: bool, old_format: list[str] | None = None) -> str:
    if matches:
        names = "、".join(m["name"] for m in matches[:10])
        summary = f"在「{where}」有 {len(matches)} 個檔案提到「{needle}」：{names}。"
    elif full_reads:
        summary = f"在「{where}」完整看過的 {full_reads} 個檔案，沒有一個提到「{needle}」。"
    else:
        summary = f"在「{where}」沒有任何檔案能完整看完，所以無法說有沒有提到「{needle}」。"
    unseen = []
    if old_format:
        unseen.append(f"{len(old_format)} 個舊格式的檔案（.doc／.xls／.ppt）沒有打開看（{_names(old_format)}），"
                      "要看的話可以一個一個打開來讀")
    if too_large:
        unseen.append(f"{len(too_large)} 個檔案太大沒有看（{_names(too_large)}）")
    if partial:
        unseen.append(f"{len(partial)} 個只看了一部分或有文字無法辨識（{_names(partial)}）")
    if unreadable:
        unseen.append(f"{len(unreadable)} 個讀不到內容（{_names(unreadable)}）")
    if not_allowed:
        unseen.append(f"{len(not_allowed)} 個不在可讀取的範圍（{_names(not_allowed)}）")
    if truncated:
        unseen.append("檔案太多，只看了一部分")
    if unseen:
        summary += "另外：" + "；".join(unseen) + "。沒看完的檔案不代表沒有提到。"
    return summary


def _map_search_text(args: dict) -> dict:
    kinds = args.get("kinds") or []
    if isinstance(kinds, str):
        kinds = kinds.replace("，", ",").split(",")
    return {"root": args.get("root", ""), "text": args.get("text", ""),
            "kinds": ["." + str(k).strip().lower().lstrip(".") for k in kinds if str(k).strip()],
            "max_results": args.get("max_results")}


_SPECS = [
    ToolSpec(
        name="file_read_document",
        description="讀取 Word(.docx/.doc)／Excel(.xlsx/.xls)／PowerPoint 簡報(.pptx/.ppt)／PDF／CSV／"
                    "OpenDocument(.odt/.ods/.odp)／純文字檔的內容，回傳文字或表格列；簡報逐張列出標題、內文和備忘稿。"
                    "舊格式（.doc/.xls/.ppt）靠這台電腦的 Office、WPS 或 LibreOffice 打開。"
                    "只能存取你已授權的工作區。掃描影像型或加密的 PDF、只有圖片的簡報讀不到文字。",
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "檔案完整路徑（Word／Excel／簡報／PDF／CSV／ODF／文字檔）"}}},
        handler=_read_doc, capability=_fs_available, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_search_text",
        description="在資料夾（含子資料夾）裡找『內容』提到某些字的檔案，讀文字檔、Word、Excel、"
                    "PDF、CSV 的內文，回傳是哪些檔案和那一句的前後文。問「哪些檔案有提到／寫到 X」"
                    "時用這個；只看檔名請用 file_search。剛剛已經列出的檔案問「有沒有跟 X 有關的」，"
                    "先從列出的檔名回答，不用再搜內容。只問某種檔案（例如剛列出的 PDF）就給 kinds，"
                    "大資料夾會快很多。只能搜尋已授權的工作區，唯讀。",
        parameters_schema={"type": "object", "required": ["root", "text"], "properties": {
            "root": {"type": "string", "description": "搜尋起點資料夾的完整路徑"},
            "text": {"type": "string", "description": "要在內容裡找的字"},
            "kinds": {"type": "array", "items": {"type": "string"},
                      "description": "只看這些檔案類型，例如 [\"pdf\"]、[\"docx\",\"xlsx\"]（可空白＝全部）"},
            "max_results": {"type": "integer", "description": "最多幾個檔案（預設 30）"}}},
        handler=_search_text, capability=_fs_available, payload_mapper=_map_search_text,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
]

for _spec in _SPECS:
    register(_spec)
