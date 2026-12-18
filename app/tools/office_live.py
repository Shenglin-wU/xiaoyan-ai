"""office_live_list / office_live_read / office_live_edit: the Excel and Word documents the
owner has OPEN, read and changed in place (app/desktop/office_live.py). A backup of the
current state is made before every change; saving only when asked."""

from __future__ import annotations

from app.desktop import office_live
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    import importlib.util
    import sys

    return sys.platform == "win32" and importlib.util.find_spec("comtypes") is not None


def _failed(e: Exception) -> ToolResult:
    if isinstance(e, office_live.OfficeError):
        return results.fail(e.reason, e.message)
    return results.fail("office_unavailable", f"沒辦法連到 Office（{type(e).__name__}）。")


def _app_of(payload: dict) -> str:
    return (payload.get("app") or office_live.which_app(payload.get("document") or "")).lower()


def _list(payload: dict) -> ToolResult:
    try:
        docs = office_live.open_documents()
    except Exception as e:  # noqa: BLE001
        return _failed(e)
    if not docs:
        return results.ok("目前沒有開著的 Excel 或 Word 檔。", {"documents": []}, verified=True)
    lines = [f"{d['name']}（{'Excel' if d['app'] == 'excel' else 'Word'}"
             + ("" if d["saved"] else "，有還沒存的修改") + "）" for d in docs]
    return results.ok("開著的檔案：" + "；".join(lines), {"documents": docs}, verified=True)


def _read(payload: dict) -> ToolResult:
    app = _app_of(payload)
    try:
        if app == "word":
            r = office_live.word_read(payload.get("document") or "")
            return results.ok(f"讀了開著的「{r['document']}」（{r['paragraphs']} 段）。", r, verified=True)
        if app != "excel":
            return results.fail("which_app", "要說是 Excel 還是 Word 的檔案（或檔名）。")
        r = office_live.excel_read(payload.get("document") or "", payload.get("sheet") or "",
                                   payload.get("cells") or "")
        return results.ok(f"讀了開著的「{r['document']}」工作表「{r['sheet']}」{r['address']}。", r, verified=True)
    except Exception as e:  # noqa: BLE001
        return _failed(e)


def _edit(payload: dict) -> ToolResult:
    app = _app_of(payload)
    try:
        if app == "word":
            r = office_live.word_edit(payload.get("document") or "", payload.get("replace"),
                                      payload.get("append") or "", bool(payload.get("save")))
            ok = r["verified"]
            parts = [(f"「{c['find']}」已經是新的內容，沒有再改" if c.get("already")
                      else f"「{c['find']}」→「{c['with']}」{c['times']} 處") for c in r["changes"]]
            if r["appended"]:
                parts.append("在最後加了一段")
        elif app == "excel":
            r = office_live.excel_write(payload.get("document") or "", payload.get("sheet") or "",
                                        payload.get("cells"), payload.get("append_rows"), bool(payload.get("save")))
            ok = all(w["ok"] for w in r["written"])
            cells = [w for w in r["written"] if "cell" in w]
            rows = [w for w in r["written"] if "row" in w]
            parts = ([("、".join(f"{w['cell']}={w['now']}" for w in cells[:6])
                       + (f" 等 {len(cells)} 格" if len(cells) > 6 else ""))] if cells else []) + (
                [f"加了 {len(rows)} 列（第 {rows[0]['row']} 列起）"] if rows else [])
        else:
            return results.fail("which_app", "要說是 Excel 還是 Word 的檔案（或檔名）。")
    except Exception as e:  # noqa: BLE001
        return _failed(e)
    saved = "，已存檔" if r["saved"] else "，還沒存檔（要存的話跟我說）"
    summary = (f"改好開著的「{r['document']}」：" + "；".join(parts) + saved
               + (f"。改之前的樣子備份在 {r['backup']}。" if r.get("backup") else "。"))
    if not ok:
        return ToolResult(success=True, summary=summary + " 有些地方讀回來和要寫的不一樣，看一下畫面。",
                          data=r, executed=True, verified=False)
    return results.ok(summary, r, executed=True, verified=True,
                      verification_evidence=["backup_made", "read_back"] + (["saved"] if r["saved"] else []))


def _map(args: dict) -> dict:
    return {k: args.get(k) for k in ("app", "document", "sheet", "cells", "append_rows", "replace",
                                     "append", "save") if args.get(k) not in (None, "")}


_WHICH = {"app": {"type": "string", "enum": ["excel", "word"], "description": "哪個程式（可從檔名判斷時可省）"},
          "document": {"type": "string", "description": "開著的檔名（只開一個時可省）"}}

register(ToolSpec(
    name="office_live_list", capability_category="file",
    description="列出目前開著的 Excel 活頁簿和 Word 文件（檔名、有沒有還沒存的修改）。",
    parameters_schema={"type": "object", "properties": {}},
    handler=_list, capability=_available, payload_mapper=lambda a: {},
    risk_level="low", state=STABLE, has_integration_test=True, domain="file",
))

register(ToolSpec(
    name="office_live_read", capability_category="file",
    description=("讀使用者『正開著』的 Excel 或 Word：Excel 讀一個範圍（cells，例如 A1:D20；省略＝整張用到的範圍），"
                 "Word 讀全文。檔案開著時用這個，不要讀磁碟上的檔案。"),
    parameters_schema={"type": "object", "properties": {
        **_WHICH, "sheet": {"type": "string", "description": "Excel 工作表名稱（省略＝目前的）"},
        "cells": {"type": "string", "description": "Excel 範圍，例如 A1:D20"}}},
    handler=_read, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="file",
))

register(ToolSpec(
    name="office_live_edit", capability_category="file",
    description=("直接改使用者『正開著』的 Excel 或 Word（像使用者自己在打字一樣，改的是畫面上那份）：先把目前的樣子"
                 "（含還沒存的修改）備份，再改，改完讀回來確認。Excel：cells 寫儲存格（{\"B3\": 150, "
                 "\"D10\": \"=SUM(D2:D9)\"}）、append_rows 在最後加列；Word：replace 取代文字、append 在最後加一段。"
                 "save=true 才存檔。檔案正開著時用這個，不要用 spreadsheet_edit / document_edit 改磁碟上的檔。"
                 "Word 讀出來的 Tab 是表格的格子分界：一個 replace 只改一格裡的字；要改的地方全部放進同一次呼叫，"
                 "不要一次只改兩三個。"),
    parameters_schema={"type": "object", "properties": {
        **_WHICH, "sheet": {"type": "string", "description": "Excel 工作表名稱（省略＝目前的）"},
        "cells": {"type": "object", "description": "Excel：要寫的儲存格 → 值或 =公式"},
        "append_rows": {"type": "array", "items": {"type": "array", "items": {}},
                        "description": "Excel：加在最後的列，每列是一串值"},
        "replace": {"type": "array", "items": {"type": "object", "properties": {
            "find": {"type": "string"}, "with": {"type": "string"}}},
            "description": "Word：要取代的文字"},
        "append": {"type": "string", "description": "Word：加在文件最後的一段"},
        "save": {"type": "boolean", "description": "改完要不要存檔（預設不存）"}}},
    handler=_edit, capability=_available, payload_mapper=_map,
    risk_level="low", state=STABLE, has_integration_test=True, domain="file",
))
