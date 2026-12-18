"""Deterministic document-output shortcut.

Handles low-risk document export requests without asking the model to choose a
tool.  Self-contained content is used directly; contextual requests such as
"把剛剛查到的整理成 PDF" use the latest substantive assistant result from the
same conversation.  This prevents an export request from becoming a web search
or a generic run_python confirmation.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from app.agent import ai_tool_router, language, progress
from app.db import database
from app.tools import registry

_DOCX_HINTS = ("docx", "word", "Word", "文件檔", "word檔", "Word檔")
# Prefer the explicit separator before generic lead-ins. For example,
# 「把以下內容整理成 PDF：摘要」 must start the document at 「摘要」,
# not at 「整理成 PDF：摘要」.
_CONTENT_MARKERS = ("內容如下", "文字如下", "資料如下", "：", ":", "以下內容")
_CONTEXTUAL = ("剛剛", "剛才", "上面", "前面", "查到", "搜尋結果", "這些資料", "這份資料", "這個資料")
_OUTPUT_ACTIONS = ("整理成", "做成", "轉成", "存成", "匯出", "輸出", "製作", "生成", "建立")
_DESKTOP_HINTS = ("存桌面", "存到桌面", "放桌面", "放到桌面", "儲存桌面", "儲存到桌面",
                  "在桌面", "到桌面")
# Asking for something to be WRITTEN is not the same as asking for something to be
# exported. This route owns 「把剛剛那些存成 PDF」 — content that already exists. When
# the user wants it composed first, the content being absent is normal, not a gap in
# what they told us, and saying 「我找不到要放進文件的內容」 blames them for the
# route being the wrong owner. 寫成/做成 stay out: those are output verbs.
_PRECEDING_WORK_RE = re.compile(
    # composing it
    r"(?:寫|撰寫|擬|草擬|想|編)\s*(?:一)?\s*(?:份|篇|封|則|段|個)"
    r"|幫我(?:寫|擬|草擬|想)(?!成)"
    # or finding it first — 看看/查/找 name a lookup that must precede the export
    r"|(?:看看|看一下|查一下|查詢|查|找出|找找|搜尋|列出|統計)\s*[^，。,]{0,20}"
    r"(?:有哪些|有沒有|資料夾|檔案|新聞|價格|行情|清單|結果)",
    re.I)

# A file named BEFORE the output verb is where the content comes from: 「把 report.docx
# 轉成 PDF」. This route exports what is in the conversation, so it answered 「我找不到這次
# 要放進文件的內容，請貼上內容」 to someone who had named the file. A name AFTER the verb
# (「存成 PDF，檔名 夜市.pdf」) is the output's name and stays here.
# Pictures too: 「把 照片.jpg 轉成 PDF」 (2026-10-25) made a PDF whose text was the
# request itself and called it converted - convert_to_pdf is the tool for a file.
_FILE_NAME_RE = re.compile(
    r"[^\s/\\:：「」]+\.(?:xlsx?|docx?|pptx?|pdf|csv|txt|md|rtf|odt|"
    r"jpe?g|png|heic|heif|gif|bmp|webp|tiff?)\b", re.I)


def _names_a_source_file(message: str) -> bool:
    text = message or ""
    m = _FILE_NAME_RE.search(text)
    if not m:
        return False
    verbs = [text.find(v) for v in _OUTPUT_ACTIONS if v in text]
    return not verbs or m.start() < min(verbs)


# 「把會議紀錄轉成 PDF」 names its object, with no extension, and the conversation had
# never mentioned a 會議紀錄: the route exported the previous reply as 「會議紀錄」. An
# object named before the verb is this route's only when it is a pointer (剛剛/這些…)
# or a generic word, or when the conversation actually holds it.
_OBJECT_RE = re.compile(r"把\s*(?P<obj>[^，,。：:]{1,20}?)\s*(?:轉成|存成|做成|整理成|匯出|輸出成)")
_GENERIC_OBJECT_RE = re.compile(
    r"^(?:它|這|那|這個|那個|這些|那些|這份|那份|以上|上面|前面|剛剛|剛才|以下|下面|內容|資料|結果|"
    r"清單|重點|摘要|答案|回答|你說的|你寫的|你查的|查到的|搜尋結果)"
    r"|剛剛|剛才|上面|前面|查到|你(?:說|寫|查|整理)的")


def _names_something_not_in_the_conversation(message: str, context: str) -> bool:
    m = _OBJECT_RE.search(message or "")
    if not m:
        return False
    obj = m.group("obj").strip()
    if _GENERIC_OBJECT_RE.search(obj):
        return False
    core = re.sub(r"^(?:今天|今日|這週|本週|最新)?的?", "", obj).strip()
    return bool(core) and core not in (context or "")


_SKIP_CONTEXT = (
    "等待確認", "請回覆確認或取消", "已取消", "沒有繼續執行", "已收到，我來處理",
    "產品版本是", "目前還有一個動作", "目前有一個動作",
)


def _strip_request_prefix(text: str) -> str:
    t = (text or "").strip()
    for marker in _CONTENT_MARKERS:
        if marker in t:
            tail = t.split(marker, 1)[1].strip()
            if len(tail) >= 12:
                return tail
    return ""


def _title_from_body(body: str, *, default: str) -> str:
    first = next((ln.strip() for ln in body.splitlines() if ln.strip()), default)
    first = re.sub(r"\s+", " ", first)
    first = re.sub(r'[\\/:*?"<>|]+', "_", first)
    return first[:36] or default


def _blocks(body: str) -> list[dict]:
    out: list[dict] = []
    for raw in body.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(("#", "##")):
            out.append({"type": "heading", "text": line.lstrip("#").strip(), "level": 2})
        elif line.startswith(("- ", "* ", "• ")):
            out.append({"type": "bullet", "text": line[2:].strip()})
        else:
            out.append({"type": "paragraph", "text": line})
    return out


def _artifact_for_result(result, conversation_id: str, *, local_path: str = "") -> str:
    local_path = local_path or result.data.get("local_path")
    if not local_path:
        return ""
    from app.artifacts import service as artifact_service

    art = artifact_service.register_existing(
        conversation_id or "task",
        str(Path(local_path)),
        name=result.data.get("filename") or Path(local_path).name,
        mime_type=result.data.get("mime_type") or "application/octet-stream",
        type=result.data.get("artifact_type") or "file",
    )
    return art.artifact_id if art is not None else ""


def _is_output_request(message: str, tool: str | None) -> bool:
    if tool not in {"create_pdf", "create_document"}:
        return False
    lowered = str(message or "").lower()
    return any(action.lower() in lowered for action in _OUTPUT_ACTIONS)


def _wants_desktop(message: str) -> bool:
    return "桌面" in str(message or "")


def _candidate_context(conversation_id: str) -> str:
    """Latest useful result in this conversation, never another task or raw trace."""
    history = database.recent_messages(conversation_id, limit=16)
    for item in reversed(history):
        if item.get("role") != "assistant":
            continue
        content = str(item.get("content") or "").strip()
        if len(content) < 24 or any(marker in content for marker in _SKIP_CONTEXT):
            continue
        return content

    state = database.get_task_state(conversation_id) or {}
    candidates = [c for c in (state.get("last_candidates") or []) if isinstance(c, dict)]
    rows = []
    for idx, candidate in enumerate(candidates[:12], 1):
        title = str(candidate.get("title") or candidate.get("headline") or "").strip()
        detail = str(candidate.get("snippet") or candidate.get("summary") or "").strip()
        if title:
            rows.append(f"{idx}. {title}" + (f"\n{detail}" if detail else ""))
    if rows:
        return "\n\n".join(rows)
    return str(state.get("last_summary") or "").strip()


def _desktop_path() -> Path:
    """Resolve the current user's real Desktop, including OneDrive redirection."""
    from app.files import known_folders

    found = known_folders.real("Desktop")
    if found.is_dir():
        return found
    try:
        import os
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            raw = winreg.QueryValueEx(key, "Desktop")[0]
        resolved = Path(os.path.expandvars(str(raw))).expanduser()
        if resolved.exists():
            return resolved
    except Exception:  # noqa: BLE001
        pass
    return Path.home() / "Desktop"


def _copy_to_desktop(source: Path) -> Path:
    desktop = _desktop_path()
    desktop.mkdir(parents=True, exist_ok=True)
    target = desktop / source.name
    counter = 2
    while target.exists():
        target = desktop / f"{source.stem}_{counter}{source.suffix}"
        counter += 1
    shutil.copy2(source, target)
    if not target.exists() or target.stat().st_size != source.stat().st_size:
        raise OSError("desktop_copy_verification_failed")
    return target


def _context_title(message: str, body: str, *, default: str) -> str:
    cleaned = str(message or "")
    for token in (*_OUTPUT_ACTIONS, *_DESKTOP_HINTS, "幫我", "請", "把", "將", "檔案", "給我下載", "PDF", "pdf", "Word", "word"):
        cleaned = cleaned.replace(token, " ")
    cleaned = re.sub(r"(剛剛|剛才|上面|前面|查到|這些|這份|這個|的)", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ，。:：")
    if len(cleaned) >= 2:
        return cleaned[:36]
    return _title_from_body(body, default=default)


_TITLE_IN_BRACKETS = re.compile(r"【\s*([^】]{2,24})\s*】")
_TITLE_SEARCH_LINES = 3
_EMOJI_RE = re.compile(
    "[🌀-🫿☀-➿️⬀-⯿]")
_ADDRESS_PREFIX = re.compile(r"^\s*(?:BOSS|boss|老闆|老大)[，,]\s*")


_HANDOUT_NOUNS = ("講義", "文宣", "傳單", "單張", "海報", "手冊", "說明書",
                  "公告", "簡章", "小冊子", "卡片", "圖卡", "講座", "DM")


def _title_from_request(message: str) -> str:
    """What the owner CALLED it. 「幫我做一份給長輩看的防詐講義」 -> 防詐講義.

    The most reliable name is in the request, not in the answer: a composed handout
    opens with a lead-in sentence, and the file came out called
    「這是一份適合長輩閱讀的單頁防詐講義，字體已放大，.docx」.
    """
    text = (message or "")
    for noun in _HANDOUT_NOUNS:
        index = text.find(noun)
        if index < 0:
            continue
        lead = text[max(0, index - 8):index]
        lead = re.split(r"[\s，,。的]", lead)[-1]
        lead = re.sub(r"^(?:幫我|請|麻煩|我要|我想)?"
                      r"(?:做|寫|製作|弄|來|整理|生成|給我)?"
                      r"(?:一份|一張|一個|一篇|份|張|個)?", "", lead)
        return (lead + noun).strip()[:24] or noun
    return ""


def _handout_title(body: str) -> str:
    """A filename, not the first sentence.

    _title_from_body takes the opening line, and a composed handout opens with a
    lead-in: the file came out called 「BOSS，這是一份適合印出來或用手機傳給長輩看的
    「大字版防詐一頁講義」：.docx」. The real title is usually already in the text,
    inside 【】 or 「」.
    """
    text = (body or "").strip()
    head = chr(10).join(text.splitlines()[:_TITLE_SEARCH_LINES])
    quoted = _TITLE_IN_BRACKETS.search(head)
    if quoted:
        name = _EMOJI_RE.sub("", quoted.group(1)).strip(" ，,。.!！")
        if len(name) >= 2:
            return re.sub(r'[\/:*?"<>|]+', "_", name)[:36]
    first = _ADDRESS_PREFIX.sub("", text.splitlines()[0] if text else "")
    first = first.split("：")[0].split(":")[0].strip(" 。，,.")
    return (re.sub(r'[\/:*?"<>|]+', "_", first)[:24] or "講義")


def make_handout(body: str, conversation_id: str, *, title: str = "",
                 request: str = "") -> dict:
    """Turn text that has just been composed into a Word file, and hand it over.

    A prompt nudge is not a guarantee. Asked for 「給長輩看的防詐講義，字要大、
    一頁就好」 the model wrote a good handout and then said 「您可以直接複製列印出來」
    — asking the owner to do the last step by hand with create_document exposed the
    whole time. Telling it more firmly helps sometimes; doing it is reliable.

    Returns {"ok", "artifact_id", "filename"}. Never raises: a missing file at the
    end of a good answer is a disappointment, not a reason to lose the answer.
    """
    from app.agent import executor

    text = (body or "").strip()
    if not text:
        return {"ok": False, "reason": "empty_body"}
    heading = title or _title_from_request(request) or _handout_title(text)
    try:
        result = executor.run_tool("create_document",
                                   {"title": heading, "blocks": _blocks(text)},
                                   confirmed=True)
    except Exception:  # noqa: BLE001 - the answer stands even if the file does not
        return {"ok": False, "reason": "tool_error"}
    if not getattr(result, "success", False):
        return {"ok": False, "reason": getattr(result, "error_type", "") or "failed"}
    artifact_id = _artifact_for_result(result, conversation_id)
    return {"ok": True, "artifact_id": artifact_id,
            "filename": (result.data or {}).get("filename") or f"{heading}.docx"}


def maybe_handle(message: str, conversation_id: str) -> dict | None:
    route = ai_tool_router.route(message)
    tool = route.get("native_tool")
    if not _is_output_request(message, tool):
        return None
    if _names_a_source_file(message):
        return None
    body = _strip_request_prefix(message)
    inline_body = bool(body)
    # 「幫我寫一份履歷，做成 Word：我叫王小明，3年行銷經驗…」: what follows the colon is
    # what to write FROM, not the finished text. Exported as it stood, the facts became
    # the title, the one paragraph was dropped as a copy of it, and an empty Word file
    # was handed over as the résumé. Asked to write, the loop writes.
    if inline_body and body in (message or ""):
        before = message[:message.find(body)]
        if _PRECEDING_WORK_RE.search(before):
            return None
    points_at_earlier = any(k in message for k in _CONTEXTUAL)
    if not inline_body and not points_at_earlier and _PRECEDING_WORK_RE.search(message or ""):
        # This route EXPORTS content that already exists. 「幫我整理成PDF存桌面」 names no
        # object, so the object is what we just did and this route is right. But when
        # the message states work that has to happen FIRST — writing it (「幫我寫一份公告，
        # 做成 Word」) or looking it up (「看看下載資料夾有哪些 pdf，整理成一份清單文件」) —
        # the loop owns the turn. Claiming it here only to answer 「我找不到這次要放進文件
        # 的內容」 blames the user for the route being the wrong owner. Checked BEFORE any
        # conversation lookup, or the previous answer gets exported as this request's
        # body. Pointing at an earlier result wins: 「把剛剛查到的新聞整理成 PDF」 contains
        # a lookup verb but is asking to export what was ALREADY found, and refusing it
        # sent an offline-capable export back through the model to search again.
        return None
    contextual = points_at_earlier or not body
    if contextual:
        body = _candidate_context(conversation_id)
        if not inline_body and _names_something_not_in_the_conversation(message, body):
            return None
    if not body:
        return {
            "status": progress.NEEDS_USER_ATTENTION,
            "friendly_message": "我找不到這次要放進文件的內容。請貼上內容，或先讓我完成資料整理後再說「存成 PDF」。",
            "steps": [], "confirmation": None, "context_update": {},
            "meta": {"reason": "document_output_missing_context", "tool_loop": False},
        }
    if len(body) < 12:
        return {
            "status": progress.NEEDS_USER_ATTENTION,
            "friendly_message": "目前可整理的內容太少，請再告訴我要放進文件的完整內容。",
            "steps": [], "confirmation": None, "context_update": {},
            "meta": {"reason": "document_output_insufficient_context", "tool_loop": False},
        }
    if tool == "create_document" and not any(h in message for h in _DOCX_HINTS):
        return None

    body = language.to_zh_hant(body)
    title = (_title_from_body(body, default="小言整理文件") if inline_body
             else _context_title(message, body, default="小言整理文件"))
    result = registry.dispatch(tool, {"title": title, "blocks": _blocks(body)})
    if not result.success:
        return {
            "status": progress.FAILED,
            "friendly_message": result.error_message or "文件產生失敗，沒有假裝完成。",
            "steps": [{"tool": tool, "success": False, "error_type": result.error_type}],
            "confirmation": None,
            "context_update": {},
            "meta": {"reason": "document_output_failed", "tool_loop": False},
        }

    registered_path = str(result.data.get("local_path") or "")
    saved_to_desktop = False
    if _wants_desktop(message) and registered_path:
        try:
            registered_path = str(_copy_to_desktop(Path(registered_path)))
            saved_to_desktop = True
        except Exception as exc:  # noqa: BLE001
            return {
                "status": progress.FAILED,
                "friendly_message": f"PDF 已建立，但存到桌面時失敗：{type(exc).__name__}。檔案沒有假裝存到桌面。",
                "steps": [{"tool": tool, "success": False, "error_type": "desktop_copy_failed"}],
                "confirmation": None, "context_update": {},
                "meta": {"reason": "document_output_desktop_copy_failed", "tool_loop": False},
            }
    aid = (_artifact_for_result(result, conversation_id, local_path=registered_path)
           if saved_to_desktop else _artifact_for_result(result, conversation_id))
    label = "PDF" if tool == "create_pdf" else "Word 文件"
    destination = "並存到桌面" if saved_to_desktop else ""
    return {
        "status": progress.DONE,
        "friendly_message": f"已幫你整理成 {label}{destination}，畫面上的檔案可以直接下載。",
        "steps": [{"tool": tool, "success": True, "verified": result.verified,
                   "summary": result.summary}],
        "confirmation": None,
        "context_update": {"artifacts": [aid] if aid else [],
                           "saved_to_desktop": saved_to_desktop},
        "meta": {"reason": "document_output_direct", "tool_loop": False,
                 "native_tool": tool},
    }
