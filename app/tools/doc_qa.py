"""Questions answered from the owner's own documents (app/files/doc_index.py).

`docs_index` reads a folder the owner names into a local index (again only what
changed); `docs_search` finds the passages that answer a question, with the file and
page they came from. Read-only and local: the index lives under the data root, the
documents are never sent anywhere by these tools, and only folders the workspace
policy lets 小言 read are indexed.
"""

from __future__ import annotations

import time
from pathlib import Path

from app.files import doc_index, workspace_policy
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

# A folder asked about again within this long is searched as it is; older, it is
# brought up to date first (only changed files are read again).
_FRESH_S = 600.0
_ASK_REFRESH_BUDGET_S = 90.0


def _available() -> bool:
    return True


def _report(text: str) -> None:
    try:
        from app.agent import progress_bus

        progress_bus.report(text)
    except Exception:  # noqa: BLE001 - progress is a nicety
        pass


def _folder(payload: dict) -> tuple[str, ToolResult | None]:
    folder = str(payload.get("folder") or "").strip().strip('"')
    if not folder:
        return "", None
    p = Path(folder)
    if not p.is_dir():
        return "", results.fail("not_found", "這個資料夾不存在，請給我完整的資料夾位置。",
                                data={"folder": folder})
    if not workspace_policy.can_read(str(p)):
        return "", results.fail(workspace_policy.deny_reason(str(p), "read"),
                                "這個位置是系統或受保護的資料夾，我不能讀它的文件。"
                                "換成桌面、文件、下載或其他磁碟的資料夾就可以。", data={"folder": folder})
    return str(p), None


def _refresh_summary(name: str, s: dict) -> str:
    parts = [f"「{name}」裡 {s['files']} 個文件已建好索引"]
    changed = s["added"] + s["updated"]
    if changed:
        parts.append(f"這次讀了 {changed} 個")
    if s["removed"]:
        parts.append(f"{s['removed']} 個已不在、從索引拿掉")
    text = "，".join(parts) + "。"
    if s["unreadable"]:
        text += f"{len(s['unreadable'])} 個讀不到內容（例如掃描的 PDF）：{'、'.join(s['unreadable'][:5])}。"
    if s["too_large"]:
        text += f"{len(s['too_large'])} 個太大沒有讀。"
    if s.get("old_format"):
        old = s["old_format"]
        text += (f"{len(old)} 個舊格式的檔案（.doc／.xls／.ppt）沒有放進索引：{'、'.join(old[:5])}"
                 + ("等" if len(old) > 5 else "") + "；要問裡面的內容，可以指名那個檔案讓我打開讀。")
    if s["truncated"]:
        text += "檔案太多，時間內沒讀完；再叫我建一次索引會接著讀。"
    return text


def _index(payload: dict) -> ToolResult:
    folder, err = _folder(payload)
    if err:
        return err
    if not folder:
        return results.fail("missing_folder", "要替哪個資料夾建索引？請給我資料夾位置。")
    if payload.get("forget"):
        n = doc_index.forget(folder)
        return results.ok(f"已經把「{Path(folder).name}」的索引刪掉（{n} 個文件），文件本身沒有動。",
                          {"folder": folder, "forgotten": n}, executed=True, verified=True,
                          verification_evidence=[f"forgotten:{n}"])
    s = doc_index.refresh(folder, progress=_report, can_read=workspace_policy.can_read)
    if not s.get("ok"):
        return results.fail(s.get("error") or "index_failed", "這個資料夾讀不到。", data={"folder": folder})
    data = {"folder": folder, **{k: s[k] for k in ("files", "added", "updated", "removed", "unchanged",
                                                    "truncated")},
            "unreadable_files": s["unreadable"][:20], "too_large_files": s["too_large"][:20],
            "old_format_files": (s.get("old_format") or [])[:20]}
    return results.ok(_refresh_summary(Path(folder).name or folder, s), data, executed=True,
                      verified=s["files"] > 0, verification_evidence=[f"files:{s['files']}"])


def _search(payload: dict) -> ToolResult:
    folder, err = _folder(payload)
    if err:
        return err
    terms = [str(t) for t in (payload.get("terms") or []) if str(t).strip()]
    question = str(payload.get("question") or "").strip()
    if not terms and question:
        terms = [question]
    if not terms:
        return results.fail("empty_query", "要在文件裡找什麼？")
    refreshed = None
    if folder and time.time() - doc_index.refreshed_at(folder) > _FRESH_S:
        _report("正在整理這個資料夾的文件")
        refreshed = doc_index.refresh(folder, budget_s=_ASK_REFRESH_BUDGET_S, progress=_report,
                                      can_read=workspace_policy.can_read)
    if not folder and not doc_index.folders():
        return results.fail("nothing_indexed",
                            "還沒有替任何資料夾建索引。告訴我文件放在哪個資料夾，我先建索引再找。")
    found = doc_index.search(terms, folder=folder, limit=int(payload.get("max_passages") or 8))
    passages = found["passages"]
    where = f"「{Path(folder).name}」" if folder else "已建索引的資料夾"
    if not passages:
        summary = (f"在{where}的文件裡沒有找到提到「{'、'.join(found['terms'][:6])}」的段落。"
                   "可以換別的說法再找；文件裡沒有就照實跟使用者說沒找到，不要猜。")
    else:
        files = list(dict.fromkeys(p["file"] for p in passages))
        summary = (f"在{where}找到 {len(passages)} 段相關內容，出自 {'、'.join(files[:5])}。"
                   "只根據這些段落回答，說出是哪個檔案（和第幾頁、哪個工作表）；"
                   "段落裡沒有答案就說沒找到，不要猜。")
    data = {"folder": folder, "terms": found["terms"], "passages": passages,
            "passages_searched": found.get("searched", 0)}
    if refreshed and refreshed.get("ok"):
        data["index"] = {k: refreshed[k] for k in ("files", "added", "updated", "removed", "truncated")}
        if refreshed["truncated"]:
            summary += "（這個資料夾的文件太多，還沒全部讀完，結果可能不完整。）"
    return results.ok(summary, data, executed=True, verified=bool(passages),
                      verification_evidence=[f"passages:{len(passages)}"])


def _map_index(args: dict) -> dict:
    return {"folder": args.get("folder", ""), "forget": bool(args.get("forget"))}


def _map_search(args: dict) -> dict:
    return {"folder": args.get("folder", ""), "question": args.get("question", ""),
            "terms": args.get("terms") or [], "max_passages": args.get("max_passages")}


_SPECS = [
    ToolSpec(
        name="docs_index", capability_category="file",
        description=("替使用者指定的資料夾建立文件索引（Word、Excel、PDF、CSV、文字檔，含子資料夾），"
                     "之後就能用 docs_search 從這些文件裡找答案。再建一次只會讀有改過的檔案。"
                     "索引只存在這台電腦。forget=true 會刪掉這個資料夾的索引（文件本身不動）。"),
        parameters_schema={"type": "object", "required": ["folder"], "properties": {
            "folder": {"type": "string", "description": "資料夾的完整路徑"},
            "forget": {"type": "boolean", "description": "true＝刪掉這個資料夾的索引"}}},
        handler=_index, capability=_available, payload_mapper=_map_index,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="docs_search", capability_category="file",
        description=("從使用者自己的文件裡找答案（例如「我的租約什麼時候到期」「保單的理賠電話」"
                     "「去年電費一共多少」）。terms 要給好幾個詞：問題裡的關鍵字，加上文件裡可能用的說法"
                     "（到期→到期日、租期、屆滿；電話→電話、專線、聯絡）。給 folder 會先把那個資料夾的"
                     "索引更新再找（第一次會花一點時間讀）；不給就找所有已建索引的資料夾。"
                     "回傳最相關的段落和出處；只根據段落回答並說出處，沒找到就說沒找到。"),
        parameters_schema={"type": "object", "required": ["terms"], "properties": {
            "question": {"type": "string", "description": "使用者的問題原文"},
            "terms": {"type": "array", "items": {"type": "string"},
                      "description": "要找的詞（2 個字以上），含同義說法，3-10 個"},
            "folder": {"type": "string", "description": "文件所在資料夾的完整路徑（可省略）"},
            "max_passages": {"type": "integer", "description": "最多幾段（預設 8）"}}},
        handler=_search, capability=_available, payload_mapper=_map_search,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
]

for _spec in _SPECS:
    register(_spec)
