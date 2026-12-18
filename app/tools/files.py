"""File system tools (開發指令 §4).

Each tool: schema + explicit payload mapper + real handler wired to
app.files.service + per-workspace permission enforcement (workspace_policy) +
post-execution verification + integration test. No permanent-delete tool is
exposed; removal is recycle-bin only and requires confirmation (safety high).
The global safety white-wall (app.agent.safety) blocks protected paths on top.
"""

from __future__ import annotations

from pathlib import Path

from app.files import service, workspace_policy
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _fs_available() -> bool:
    return True  # local file system is always present


# ---------------------------------------------------------------- downloads
# How a person picks up what an online tool made: the browser saves it, they go to
# Downloads. 小言 had no way to do that, so a web tool that cut a video, converted a
# file or exported a design produced something the agent could never hand back.

# What a browser writes WHILE saving. Reporting one of these would be handing over
# half a file; waiting for it to be renamed is the whole point.
_PARTIAL_SUFFIXES = (".crdownload", ".part", ".partial", ".download", ".opdownload",
                     ".tmp")


def downloads_folder():
    """The user's real Downloads folder, not the one it usually is.

    People move it -- to D:, into OneDrive -- and Windows knows where it went. Home
    plus 「Downloads」 is only the fallback for a machine that will not say.
    """
    from app.files import known_folders

    return known_folders.real("Downloads")


def _artifact_kind(name: str) -> tuple[str, str]:
    import mimetypes

    from app.artifacts import model

    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    if mime.startswith("video/"):
        return model.VIDEO, mime
    if mime.startswith("audio/"):
        return model.AUDIO, mime
    if mime.startswith("image/"):
        return model.IMAGE, mime
    if mime == "application/pdf":
        return model.PDF, mime
    return model.FILE, mime


def _finished_downloads(folder, since: float, name_contains: str,
                        extensions: tuple[str, ...]) -> list:
    found = []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return found
    for entry in entries:
        try:
            if not entry.is_file():
                continue
            name = entry.name.lower()
            if name.endswith(_PARTIAL_SUFFIXES):
                continue
            if name_contains and name_contains.lower() not in name:
                continue
            if extensions and not name.endswith(extensions):
                continue
            stat = entry.stat()
            if stat.st_mtime < since or stat.st_size <= 0:
                continue
            found.append((stat.st_mtime, entry, stat.st_size))
        except OSError:
            continue
    return sorted(found, key=lambda row: row[0], reverse=True)


def _in_progress(folder, since: float) -> bool:
    try:
        return any(e.name.lower().endswith(_PARTIAL_SUFFIXES) and e.stat().st_mtime >= since
                   for e in folder.iterdir() if e.is_file())
    except OSError:
        return False


def _deliver(payload: dict, entry, kind: str, mime: str):
    """Make the finished download something the user can be handed.

    In place when its folder is one 小言 may index; otherwise a copy in 小言's own
    store. The first version relied on the loop indexing ``local_path`` afterwards,
    which refused a Downloads folder the user had never registered -- logged a
    warning, returned None, and the one thing the whole task was for never reached
    the user. Returns (artifact, how) or None.
    """
    from app.artifacts import store

    task_id = str(payload.get("task_id") or "")
    ttl = 7 * 86400
    art = store.register_existing(task_id, str(entry), type=kind, mime_type=mime, ttl_s=ttl)
    if art is not None:
        return art, "indexed_in_place"
    try:
        art = store.create_from_path(task_id, str(entry), type=kind, mime_type=mime, ttl_s=ttl)
    except OSError:
        return None
    return (art, "copied_to_store") if art is not None else None


def _wait_for_download(payload: dict) -> ToolResult:
    import time

    try:
        timeout = max(1.0, min(600.0, float(payload.get("timeout_seconds") or 90)))
    except (TypeError, ValueError):
        timeout = 90.0
    try:
        since_seconds = max(5.0, float(payload.get("since_seconds") or 300))
    except (TypeError, ValueError):
        since_seconds = 300.0
    name_contains = str(payload.get("name_contains") or "").strip()
    extensions = tuple("." + str(e).lower().lstrip(".")
                       for e in (payload.get("extensions") or []) if str(e).strip())
    folder = downloads_folder()
    if not folder.is_dir():
        return results.fail("downloads_folder_missing", "找不到這台電腦的「下載」資料夾。")

    since = time.time() - since_seconds
    deadline = time.time() + timeout
    while True:
        candidates = _finished_downloads(folder, since, name_contains, extensions)
        if candidates:
            _mtime, entry, size = candidates[0]
            # A file the browser has only just renamed can still be growing on a slow
            # disk. Same size twice, a moment apart, or it is not finished.
            time.sleep(0.6)
            try:
                settled = entry.stat().st_size
            except OSError:
                settled = -1
            if settled == size and size > 0:
                from app.system import defender

                scanned = defender.check_before_opening(str(entry), downloaded=True)
                if scanned.get("threats"):
                    return results.fail(
                        "download_has_threat",
                        f"「{entry.name}」下載好了，但 Windows 防毒掃到裡面有病毒，已經把它隔離。"
                        "不要打開，也不要再從同一個地方下載。",
                        data={"name": entry.name, "threats": scanned["threats"]})
                kind, mime = _artifact_kind(entry.name)
                delivered = _deliver(payload, entry, kind, mime)
                evidence = ["file_present", "size_stable", "not_a_partial_download"]
                if delivered is None:
                    # Found and finished, but it could not be offered back. Saying
                    # 「下載好了」 here would describe the file, not the task.
                    return ToolResult(
                        success=True,
                        summary=f"檔案下載好了（{entry.name}），但我沒辦法把它變成可以給你的成品。",
                        data={"found": True, "downloaded_to": str(entry), "name": entry.name,
                              "size_bytes": size, "delivered": False},
                        executed=True, verified=False,
                        verification_evidence=evidence + ["not_delivered"])
                art, how = delivered
                return results.ok(
                    f"下載好了：{entry.name}（{round(size / 1024 / 1024, 2)} MB）"
                    + ("，已用 Windows 防毒掃過，沒有病毒。" if scanned.get("scanned") else "。"),
                    {"artifact_id": art.artifact_id, "local_path": art.local_path,
                     "downloaded_to": str(entry), "name": entry.name, "size_bytes": size,
                     "mime_type": mime, "artifact_type": kind, "folder": str(folder),
                     "delivered": True},
                    executed=True, verified=True,
                    verification_evidence=evidence + [how])
        if time.time() >= deadline:
            still = _in_progress(folder, since)
            # A timeout is an answer about the world, and it has two different shapes:
            # still downloading is 「wait longer」, nothing started is 「it never began」.
            message = ("檔案還在下載中，還沒存完。" if still
                       else "等了這麼久，下載資料夾裡沒有出現新的檔案——網站可能還沒開始下載，"
                            "或下載要按確認。")
            return ToolResult(
                success=True, summary=message,
                data={"found": False, "still_downloading": still, "folder": str(folder),
                      "waited_seconds": round(timeout, 1)},
                executed=True, verified=False,
                verification_evidence=["waited", "still_downloading" if still
                                       else "no_new_file"])
        time.sleep(0.5)


def _m_wait_download(args: dict) -> dict:
    out = {"timeout_seconds": args.get("timeout_seconds", 90),
           "since_seconds": args.get("since_seconds", 300)}
    if args.get("name_contains"):
        out["name_contains"] = args["name_contains"]
    if args.get("extensions"):
        out["extensions"] = list(args["extensions"])
    return out


def _denied(path: str, need: str) -> ToolResult:
    reason = workspace_policy.deny_reason(path, need)
    if reason == "read_path_blocked":
        msg = ("這個位置是系統或敏感資料夾（例如系統、AppData、回收桶、憑證），為了安全我不能讀取。"
               "你指定一般的檔案（桌面、文件、下載、其他磁碟）就可以。")
    elif reason == "path_not_in_authorized_workspace":
        # No settings page is left to add it (2026-10-22); the yes in the conversation is
        # how a folder is authorized (safety.evaluate asks it).
        msg = "這個資料夾還沒讓我整理。跟我說要整理它，我會先問你一次，同意後就能處理。"
    else:
        msg = "這個工作區的權限不允許這個操作。"
    return results.fail(reason, msg, data={"path": path})


def _op_result(op: service.FileOp, summary_ok: str, *, verified: bool = True) -> ToolResult:
    if op.ok:
        # Text decoded with a guessed encoding may be garbled; it is not verified
        # content, and the summary says so instead of presenting it as read.
        if (op.data or {}).get("encoding_uncertain"):
            verified = False
            summary_ok += "（這個檔案的文字編碼無法確定，內容可能有亂碼。）"
        return results.ok(summary_ok, op.data, executed=True, verified=verified,
                          verification_evidence=op.evidence)
    return results.fail(op.error_type or "file_error", op.error_message or "", data=op.data)


def _says(op: service.FileOp, words: str) -> None:
    """What the owner is told when this one action was the whole request (the loop then
    answers with it instead of a model round that only rewords it)."""
    op.data = dict(op.data or {})
    op.data["answer_ready"] = True
    op.data["answer_text"] = words


# --- handlers ---
def _list(payload: dict) -> ToolResult:
    path = payload["path"]
    if not workspace_policy.can_read(path):
        return _denied(path, "read")
    op = service.list_dir(path, payload.get("max_entries", 500))
    said = f"已列出資料夾內容，共 {op.data.get('count', 0)} 個項目。" if op.ok else ""
    if op.ok:
        from app.media import edit_history

        entries = [e for e in op.data.get("entries") or [] if isinstance(e, dict)]
        ours = edit_history.made_here([e.get("path") for e in entries if e.get("path")])
        for e in entries:
            if e.get("path") in ours:
                e["made_by_xiaoyan"] = True
        if ours:
            said += ("其中這些是小言剪好的成品（畫面上已經有字幕／標題），剪片時不要當素材，除非使用者指定："
                     + "、".join(Path(p).name for p in sorted(ours)) + "。")
    return _op_result(op, said)


def _read(payload: dict) -> ToolResult:
    path = payload["path"]
    if not workspace_policy.can_read(path):
        return _denied(path, "read")
    op = service.read_text(path)
    return _op_result(op, "已讀取檔案內容。" if op.ok else "")


_OFFICE_FILES = {".xlsx": "spreadsheet_edit（改既有的）或 create_spreadsheet（新做）",
                 ".xls": "create_spreadsheet", ".docx": "document_edit（改既有的）或 create_document（新做）",
                 ".doc": "create_document", ".pptx": "create_presentation", ".pdf": "create_pdf 或 convert_to_pdf"}


def _write(payload: dict) -> ToolResult:
    path = payload["path"]
    # Plain text written under an Excel / Word name is not that file: asked to add a row to
    # 記帳.xlsx, the model wrote 記帳_1.xlsx full of text, which nothing could open
    # (accuracy benchmark, 2026-11-07).
    import os

    proper = _OFFICE_FILES.get(os.path.splitext(str(path))[1].lower())
    if proper:
        return results.fail("wrong_tool_for_file_type",
                            f"file_write 只寫純文字，寫不出這種檔案。請改用 {proper}。")
    if not workspace_policy.can_write(path):
        return _denied(path, "write")
    op = service.write_text(path, payload.get("content", ""), payload.get("overwrite", False))
    if op.ok:
        loc = op.data.get("path")
        # A file the user asked for should be downloadable like every other produced
        # file. Artifact tracking is generic — it registers any result carrying
        # local_path — and this one simply never reported it, so 「幫我做成一個文字檔」
        # left the file on disk with no link back to it.
        op.data.setdefault("local_path", loc)
        op.data.setdefault("mime_type", "text/plain; charset=utf-8")
        if op.data.get("versioned"):
            return results.ok(f"已建立新版本檔案：{loc}（原檔案保留未覆蓋）。", op.data,
                              executed=True, verified=True, verification_evidence=op.evidence)
        return results.ok(f"已寫入檔案：{loc}", op.data, executed=True, verified=True,
                          verification_evidence=op.evidence)
    return _op_result(op, "")


def _mkdir(payload: dict) -> ToolResult:
    path = payload["path"]
    if not workspace_policy.can_write(path):
        return _denied(path, "create")
    op = service.make_dir(path)
    if op.ok:
        _says(op, f"已建立資料夾「{Path(path).name}」（在 {Path(path).parent}）。")
    return _op_result(op, f"已建立資料夾：{path}" if op.ok else "")


def _copy(payload: dict) -> ToolResult:
    src, dst = payload["src"], payload["dst"]
    if not workspace_policy.can_read(src):
        return _denied(src, "read")
    if not workspace_policy.can_organize(dst):
        return _denied(dst, "write")
    op = service.copy(src, dst, payload.get("overwrite", False))
    if op.ok:
        to = Path(str(op.data.get("dst") or dst))
        _says(op, f"已把「{Path(src).name}」複製一份到「{to.parent}」，檔名「{to.name}」。")
    return _op_result(op, f"已複製到：{op.data.get('dst')}" if op.ok else "")


def _move(payload: dict) -> ToolResult:
    src, dst = payload["src"], payload["dst"]
    if not workspace_policy.can_organize(src):
        return _denied(src, "move")
    if not workspace_policy.can_organize(dst):
        return _denied(dst, "write")
    op = service.move(src, dst, payload.get("overwrite", False))
    if op.ok:
        to = Path(str(op.data.get("dst") or dst))
        _says(op, f"已把「{Path(src).name}」搬到「{to.parent}」" + ("。" if to.name == Path(src).name
                                                                  else f"，檔名「{to.name}」。"))
    return _op_result(op, f"已移動到：{op.data.get('dst')}" if op.ok else "")


def _rename(payload: dict) -> ToolResult:
    path = payload["path"]
    if not workspace_policy.can_organize(path):
        return _denied(path, "rename")
    op = service.rename(path, payload.get("new_name", ""))
    if op.ok:
        to = Path(str(op.data.get("dst") or ""))
        _says(op, f"已把「{Path(path).name}」改名成「{to.name}」（在 {to.parent}）。")
    return _op_result(op, f"已重新命名為：{op.data.get('dst')}" if op.ok else "")


def _info(payload: dict) -> ToolResult:
    path = payload["path"]
    if not workspace_policy.can_read(path):
        return _denied(path, "read")
    op = service.get_info(path)
    return _op_result(op, "已取得檔案資訊。" if op.ok else "")


def own_roots_under(root: str) -> list[str]:
    """小言's own readable folders (what the owner sent it, what it made) at or below
    `root`. They sit under the data root in AppData, which the read blacklist blocks
    as a whole: asked for 「小言測試_日常資料夾裡的英文合約」, a search from AppData was
    refused, a search from the home folder never went into AppData, and 小言 told the
    owner the file was in a protected system folder - the file they had sent it."""
    from app import paths

    try:
        base = Path(root).resolve()
        data_root = Path(paths.DATA_ROOT).resolve()
    except OSError:
        return []
    # A guessed folder INSIDE the data root (「…\XiaoyanAI\data\小言測試_日常」, which does
    # not exist) still means 小言's own files: look in all of them.
    inside_data = base == data_root or data_root in base.parents
    out = []
    for own in (paths.UPLOADS_PATH, paths.ARTIFACTS_PATH / "generated", paths.OUTPUT_WORKSPACE_PATH):
        try:
            r = Path(own).resolve()
        except OSError:
            continue
        if not r.is_dir():
            continue
        if r == base or base in r.parents or r in base.parents:
            out.append(str(base) if r in base.parents and base.is_dir() else str(r))
        elif inside_data:
            out.append(str(r))
    return list(dict.fromkeys(out))


def _named_folder(name: str) -> str:
    """A bare folder NAME the model passed as the root (「小言測試_日常」): the folder of
    that name among 小言's uploads and the owner's usual folders, else the home folder.
    Resolved against the app's own directory it was refused as a protected path."""
    from app import paths

    name = name.strip().strip("\\/")
    candidates = [Path(paths.UPLOADS_PATH) / name, Path(paths.ARTIFACTS_PATH) / "generated" / name]
    candidates += [f / name for f in workspace_policy.standard_user_folders()]
    hit = next((c for c in candidates if c.is_dir()), None)
    return str(hit) if hit else str(Path.home())


def _search(payload: dict) -> ToolResult:
    root = payload["root"]
    if root and not Path(root).is_absolute():
        root = _named_folder(root)
    roots = own_roots_under(root) + ([root] if workspace_policy.can_read(root) else [])
    if not roots:
        return _denied(root, "read")
    if roots == [root]:
        op = service.search(root, payload.get("query", ""), payload.get("max_results", 100))
    else:
        op = _search_many(roots, payload.get("query", ""), payload.get("max_results", 100))
    # A bounded search that stopped early has NOT searched everything; saying only
    # 「找到 N 個」 would let the model report a partial sweep as a complete one.
    summary = ""
    if op.ok:
        summary = f"找到 {op.data.get('count', 0)} 個符合的項目。"
        if op.data.get("truncated"):
            summary += (f"（只掃描了 {op.data.get('scanned', 0)} 個項目就停下，"
                        "不是整個資料夾都找過，可能還有其他符合的檔案。）")
    return _op_result(op, summary)


def _search_many(roots: list[str], query: str, max_results: int):
    """One search over several roots, 小言's own folders first, merged without repeats."""
    hits, seen, scanned, truncated = [], set(), 0, False
    last = None
    for r in roots:
        op = service.search(r, query, max_results)
        last = op
        if not op.ok:
            continue
        scanned += op.data.get("scanned", 0)
        truncated = truncated or bool(op.data.get("truncated"))
        for m in op.data.get("matches") or []:
            key = str(m.get("path") or m)
            if key not in seen:
                seen.add(key)
                hits.append(m)
        if len(hits) >= max_results:
            break
    if not hits and last is not None and not last.ok:
        return last
    return service.FileOp(True, data={"root": roots[-1], "query": query, "matches": hits[:max_results],
                                      "count": len(hits[:max_results]), "scanned": scanned,
                                      "truncated": truncated, "searched": roots},
                          evidence=["searched"])


def _recycle(payload: dict) -> ToolResult:
    path = payload["path"]
    if not workspace_policy.can_recycle(path):
        from app.system import security_audit

        # A connection-lending program's leftover folder in the owner's AppData: safety
        # asked the owner first (`remove_relay_leftover`), nothing else outside is taken.
        if not security_audit.relay_leftover(path):
            return _denied(path, "recycle")
    op = service.move_to_recycle_bin(path)
    return _op_result(op, "已將檔案移到回收站（可從回收站還原）。" if op.ok else "")


# --- explicit payload mappers ---
def _m_path(args: dict) -> dict:
    out = {"path": args.get("path", "")}
    for k in ("max_entries", "max_results"):
        if args.get(k) is not None:
            out[k] = args[k]
    return out


def _m_write(args: dict) -> dict:
    return {"path": args.get("path", ""), "content": args.get("content", ""),
            "overwrite": bool(args.get("overwrite", False))}


def _m_copy(args: dict) -> dict:
    return {"src": args.get("src", ""), "dst": args.get("dst", ""),
            "overwrite": bool(args.get("overwrite", False))}


def _m_rename(args: dict) -> dict:
    return {"path": args.get("path", ""), "new_name": args.get("new_name", "")}


def _m_search(args: dict) -> dict:
    return {"root": args.get("root", ""), "query": args.get("query", ""),
            "max_results": args.get("max_results", 100)}


# Reliability test, 2026-11-15, run 8: the copy was saved as 「…_8_1.xlsx」 because the asked
# name existed, and the model then moved it over the existing file to get the name.
_NO_OVERWRITE_TO_RENAME = ("是否覆蓋既有目的地。只有使用者明確要取代那個檔案時才用 true；"
                           "不要為了湊出使用者要的檔名去覆蓋一個不是這次做出來的檔案——"
                           "工具自動改的新檔名就保留，回覆時說明原本的同名檔還在。")

_SPECS = [
    ToolSpec(
        name="file_list",
        description="列出指定資料夾的內容（檔案與子資料夾）。只能存取你已授權的工作區。",
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "資料夾完整路徑"},
            "max_entries": {"type": "integer", "description": "最多回傳幾個項目（預設 500）"}}},
        handler=_list, capability=_fs_available, payload_mapper=_m_path,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_read",
        description="讀取一個純文字檔的內容（最大約 200KB）。只能存取已授權的工作區。",
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "檔案完整路徑"}}},
        handler=_read, capability=_fs_available, payload_mapper=_m_path,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_write",
        description="把文字內容寫入檔案。**不要指定 overwrite**：同名檔案會自動存成新版本"
                    "（_1、_2），原檔不會被動到，所以建立新檔完全不需要覆蓋。"
                    "只能寫入 organize 或 output 權限的工作區。",
        parameters_schema={"type": "object", "required": ["path", "content"], "properties": {
            "path": {"type": "string", "description": "目標檔案完整路徑"},
            "content": {"type": "string", "description": "要寫入的文字內容"},
            # Left on for a new file, this turns 「幫我做成一個文字檔」 into 「要覆蓋嗎？」
            # — asking permission for the thing just requested. Overwriting really does
            # need confirmation, so the fix is to stop asking for it when it is not
            # wanted, not to weaken the gate.
            "overwrite": {"type": "boolean",
                          "description": "只有在使用者明確要求「取代／覆蓋某個既有檔案」時才設 true。"
                                         "設了就會停下來請使用者確認。建立新檔請省略此參數。"}}},
        handler=_write, capability=_fs_available, payload_mapper=_m_write,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_create_directory",
        description="建立資料夾（可一次建立多層）。只能在 organize 或 output 工作區建立。",
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "要建立的資料夾完整路徑"}}},
        handler=_mkdir, capability=_fs_available, payload_mapper=_m_path,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_copy",
        description="複製檔案或資料夾到目的地。目的地已存在且未指定覆蓋時自動建立新版本。",
        parameters_schema={"type": "object", "required": ["src", "dst"], "properties": {
            "src": {"type": "string", "description": "來源完整路徑"},
            "dst": {"type": "string", "description": "目的地完整路徑（資料夾或新檔名）"},
            "overwrite": {"type": "boolean", "description": _NO_OVERWRITE_TO_RENAME}}},
        handler=_copy, capability=_fs_available, payload_mapper=_m_copy,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_move",
        description="移動檔案或資料夾到目的地（限定在授權工作區內）。",
        parameters_schema={"type": "object", "required": ["src", "dst"], "properties": {
            "src": {"type": "string", "description": "來源完整路徑"},
            "dst": {"type": "string", "description": "目的地完整路徑"},
            "overwrite": {"type": "boolean", "description": _NO_OVERWRITE_TO_RENAME}}},
        handler=_move, capability=_fs_available, payload_mapper=_m_copy,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_rename",
        description="重新命名檔案或資料夾（只改名字，不移動位置）。",
        parameters_schema={"type": "object", "required": ["path", "new_name"], "properties": {
            "path": {"type": "string", "description": "原檔案完整路徑"},
            "new_name": {"type": "string", "description": "新名稱（只給檔名，不含路徑）"}}},
        handler=_rename, capability=_fs_available, payload_mapper=_m_rename,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_get_info",
        description="取得檔案或資料夾的資訊（大小、修改時間、是否可寫等）。",
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "完整路徑"}}},
        handler=_info, capability=_fs_available, payload_mapper=_m_path,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_wait_for_download",
        description="等瀏覽器把檔案下載完，然後拿到那個檔案。用在線上工具做完東西之後"
                    "（剪好的影片、轉好的檔、匯出的圖或文件）：先在網頁上按下載，再用這個等它"
                    "存進「下載」資料夾。只回報『已經下載完成』的檔案，不會把還在下載的半個檔交出去。"
                    "拿到的檔案會變成可以給使用者下載的成品。",
        parameters_schema={"type": "object", "properties": {
            "timeout_seconds": {"type": "number", "minimum": 1, "maximum": 600,
                                "description": "最多等幾秒（大檔案或影片給久一點，預設 90）"},
            "since_seconds": {"type": "number",
                              "description": "只看最近幾秒內出現的檔案（預設 300）"},
            "name_contains": {"type": "string", "description": "檔名要包含的字（知道的話）"},
            "extensions": {"type": "array", "items": {"type": "string"},
                           "description": "只要這些副檔名，例如 [\"mp4\"]"}}},
        handler=_wait_for_download, capability=_fs_available, payload_mapper=_m_wait_download,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_search",
        description="在指定資料夾（含子資料夾）中依檔名關鍵字搜尋檔案。",
        parameters_schema={"type": "object", "required": ["root", "query"], "properties": {
            "root": {"type": "string", "description": "搜尋起點資料夾"},
            "query": {"type": "string", "description": "檔名關鍵字"},
            "max_results": {"type": "integer", "description": "最多回傳幾筆（預設 100）"}}},
        handler=_search, capability=_fs_available, payload_mapper=_m_search,
        risk_level="low", state=STABLE, has_integration_test=True, domain="file",
    ),
    ToolSpec(
        name="file_move_to_recycle_bin",
        description="把檔案或資料夾移到 Windows 回收站（可還原，不是永久刪除）。"
                    "這個動作會先請使用者確認。小言沒有永久刪除的能力。",
        parameters_schema={"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string", "description": "要移到回收站的完整路徑"}}},
        handler=_recycle, capability=_fs_available, payload_mapper=_m_path,
        risk_level="high", state=STABLE, has_integration_test=True, domain="file",
    ),
]

for _spec in _SPECS:
    register(_spec)
