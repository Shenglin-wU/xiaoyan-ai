"""SKILL: read_document — read a Word/Excel/PDF/CSV/text file the user named by
path and show its content (Phase 4, general tool-type skill).

General capability (anyone can use), tool-type: it runs the qualified
`file_read_document` tool through the ONE executor (safety gate + workspace
permission enforced there) — NOT hand-rolled parsing at the skill layer. It does
not seize the computer and needs no API key.

Scope (conservative, documented): a PURE read — 「讀出 / 打開 / 看內容」 of a file
the user gave by an explicit local path. A request that needs the model
(摘要 / 分析 / 整理成… / 翻譯) or a calculation is deliberately NOT claimed here —
it excludes those verbs (and the calculate skill) so such tasks fall to the
general tool loop, which uses the SAME exposed tool plus the model. So this skill
is the deterministic fast-path for "讀給我看"; richer asks stay on the loop.

Mutual exclusivity: the precondition needs an explicit document path, excludes a
paste/routine message and a calculate request, and the require-a-read-verb /
exclude-analysis-verb gate keeps it disjoint from draft/profile/real-price (none
of which carry a local document path). It is tier-2 (after the conversation-control
interceptors), so a pending confirmation / interrupt is never preempted.
"""

from __future__ import annotations

import re
from typing import Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_read_document"

# A local document path: drive-letter (C:\…) or UNC (\\server\…), ending in a
# supported extension. A bare filename or a URL is intentionally NOT matched — the
# tool needs a resolvable local path inside an authorized workspace.
_DOC_EXT = r"(?:docx|docm|doc|rtf|xlsx|xlsm|xls|pptx|pptm|ppsx|ppt|pps|odt|ods|odp|pdf|csv|txt|md)"
# The drive letter must not be preceded by another letter, so a URL scheme like
# "https://" (…p-s-:-/-/) is never mistaken for a "s:\" drive path.
from app.files import path_text  # noqa: E402

_PATH_RE = path_text.document_path_re(_DOC_EXT)
_READ_VERBS = ("讀", "打開", "開啟", "讀取", "看一下", "看看", "顯示", "幫我看",
               "內容", "開檔", "open", "read")
# Verbs that mean "do more than read" — those need the model, so leave them to the
# general loop (which uses the same exposed tool).
_ANALYZE_VERBS = ("摘要", "總結", "重點", "分析", "整理成", "改寫", "翻譯", "比較",
                  "回答", "查", "找出")


_SAVES_THERE_RE = re.compile(
    r"存到|存成|存進|存入|另存|儲存[到成]|檔名|"         # (not 存在: 「不存在的報表.xlsx」)
    r"(?:做|製作|產生|生成|設計)(?:一份|一個|成|出|個|份)?[^，,。\n]{0,30}(?:簡報|ppt|投影片|報告|文件|表格|試算表)", re.I)


def _extract_doc_path(message: str) -> Optional[str]:
    m = _PATH_RE.search(message or "")
    return m.group(1) if m else None


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    from app.agent.skills import calculate as calc
    from app.agent.skills import routine_reminder as routine
    from app.agent.skills import style_learning_from_paste as paste

    msg = message or ""
    if paste._eligible(msg, context) or routine._eligible(msg, context):
        return False
    if calc._eligible(msg, context):           # a calc request owns the numbers, not this
        return False
    # Asking what the DATES in a contract are is an analysis of the file, not a request
    # to have it read out. Both claimed 「看一下 …合約.pdf 的重要日期」, and this
    # project settles that at the precondition layer so the router never breaks a tie.
    from app.agent.skills import contract_watch

    if contract_watch._eligible(msg, context):
        return False
    if _extract_doc_path(msg) is None:
        return False
    if _SAVES_THERE_RE.search(msg):
        # The path is where something is to be SAVED, not a file to read: 「我的PPT內容…
        # 用某某風格來做，存到 …\趨勢.pptx」 was answered 「我找不到這個檔案」 (live, 2026-11-15).
        return False
    if any(v in msg for v in _ANALYZE_VERBS):  # needs the model -> general loop
        return False
    return any(v in msg for v in _READ_VERBS)


_BLOCKED_MSG = ("這個位置是系統或敏感資料夾（例如系統、AppData、回收桶、憑證），為了安全我不能讀取。"
                "你指定一般的檔案（桌面、文件、下載、其他磁碟）就可以。")


def _failure_message(res) -> str:
    """Honest Chinese for a failed read — never the raw machine reason. A safety
    block surfaces the reason in error_message; a direct handler denial in error_type."""
    et, em = res.error_type or "", res.error_message or ""
    # The safety gate now sends a whole sentence; the code itself rides in data.
    reason = str((getattr(res, "data", None) or {}).get("reason") or "")
    if "read_path_blocked" in (et, em, reason):
        return _BLOCKED_MSG
    if et == "not_found":
        return "我找不到這個檔案，請確認路徑對不對。"
    if et == "needs_office_suite":
        # The tool's own words are written for the model (they name tools).
        return ("這是舊格式的檔案，要靠辦公室軟體才打得開，這台電腦上沒有可以用的"
                "（Microsoft Office、WPS 或 LibreOffice）。要我幫你裝免費的 LibreOffice 嗎？")
    # handler denials already carry a friendly message; otherwise a safe default
    return em if (em and not em.islower()) else "這個檔案我讀不到。"


def _present(d: dict) -> str:
    kind = d.get("kind")
    if kind in ("excel", "csv"):
        rows = d.get("rows") or []
        preview = "\n".join(
            "、".join("" if c is None else str(c) for c in row) for row in rows[:30])
        tail = "\n（資料較多，僅顯示前面部分）" if d.get("truncated") or len(rows) > 30 else ""
        head = f"讀好了，這份檔案有 {d.get('row_count', 0)} 列、{d.get('col_count', 0)} 欄：\n"
        return head + preview + tail
    text = d.get("text") or ""
    pages = (f"（{d.get('page_count')} 頁）" if kind == "pdf"
             else f"（{d.get('page_count')} 張投影片）" if kind == "slides" else "")
    body = text[:1500]
    tail = "\n（內容較長，僅顯示前面部分）" if d.get("truncated") or len(text) > 1500 else ""
    return f"讀好了{pages}：\n{body}{tail}" if body else "檔案讀到了，但裡面沒有可顯示的文字內容。"


def run(message: str, conversation_id: str) -> Optional[dict]:
    """Read the named document through the qualified tool and present its content,
    or None to fall back (no path after all). Honest on denial / not-found."""
    from app.agent import executor, progress

    path = _extract_doc_path(message or "")
    if not path:
        return None
    res = executor.run_tool("file_read_document", {"path": path}, confirmed=False)
    if not res.success:
        return {"status": progress.PARTIAL, "friendly_message": _failure_message(res),
                "steps": [], "confirmation": None, "context_update": {},
                "metrics": {"llm_rounds": 0, "tool_calls": 1},
                "meta": {"reason": "read_document_failed", "error_type": res.error_type,
                         "error_detail": res.error_message}}
    from app.agent import persona

    return {
        "status": progress.DONE,
        "friendly_message": persona.current_address_prefix() + _present(res.data),
        "steps": [],
        "confirmation": None,
        "context_update": {},
        "metrics": {"llm_rounds": 0, "tool_calls": 1},
        "meta": {"reason": "read_document", "tool_loop": False,
                 "document": {k: res.data.get(k) for k in
                              ("kind", "char_count", "row_count", "page_count")}},
    }


SKILL = SkillSpec(
    name="read_document",
    intent_description=(
        "使用者要小言『讀出 / 打開一個檔案的內容給他看』(Word/Excel/PDF/CSV/文字),"
        "而且有給明確的檔案路徑。只把內容讀出來顯示,不做摘要、分析或計算"
        "(那些交給通用流程)。本機讀取、不搶電腦。"
    ),
    trigger_examples={
        "positive": ["幫我讀 C:\\Users\\me\\Desktop\\報表.xlsx",
                     "打開 D:\\客戶\\合約.pdf 看看內容",
                     "讀一下 C:\\temp\\名單.csv"],
        "negative": ["幫我摘要 C:\\report.pdf", "幫我寫一篇貼文", "幫我算這幾個的平均 35 42",
                     "讀我這些貼文的風格<貼了多篇>"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=("file_read_document",),
    steps=Steps.deterministic(HANDLER),
    output_contract="document_content",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=62,
    enabled=True,
    kind="tool",
    tier=2,
    intent_key="read_document",
    requested_actions=("read_file",),
)
# Eligibility + execution both here; the router calls `run` on a tier-2 gate.
# Registered by registry.ensure_loaded().
