"""Pure, deterministic specialist assignment for the existing agent core."""

from __future__ import annotations

import re


_SOCIAL = re.compile(r"(?:FB|Facebook|臉書|IG|Instagram|貼文|發文|文案|591)", re.I)
_COMMUNICATION = re.compile(r"(?:LINE|留言|私訊|訊息|回覆|回復|客服)", re.I)
_DOCUMENT = re.compile(r"(?:PDF|Word|DOCX|簡報|PPT|試算表|Excel|XLSX|報告|文件)", re.I)
_RESEARCH = re.compile(
    r"(?:查|搜尋|研究|新聞|行情|實價登錄|房市|市場|比較|分析|資料|天氣)", re.I
)
_WEB = re.compile(
    r"(?:網站|網頁|瀏覽器|Chrome|YouTube|Google|FB|Facebook|591|上架|表單|登入)", re.I
)
_DESKTOP = re.compile(
    r"(?:電腦|桌面|資料夾|檔案|軟體|程式|開啟|打開|截圖|桌布|LINE)", re.I
)
_EXTERNAL = re.compile(
    r"(?:發布|發文|發到|貼到|送出|提交|上架|回覆|回復|私訊|留言|付款|刪除|改系統設定)",
    re.I,
)
_NON_TASK = re.compile(
    r"^\s*(?:你好|嗨|早安|午安|晚安|謝謝|有聽到嗎|聽得到嗎|你在嗎|取消|停止|停|OK|好|確認)\s*[!！?？。]*\s*$",
    re.I,
)


def should_track(message: str) -> bool:
    text = (message or "").strip()
    return bool(text) and not _NON_TASK.fullmatch(text)


def _append_once(items: list[str], role_id: str) -> None:
    if role_id not in items:
        items.append(role_id)


def assign(message: str, understanding: dict | None = None) -> dict:
    """Return responsibility metadata without deciding or executing the task."""
    text = (message or "").strip()
    understanding = understanding or {}
    supporting: list[str] = []

    if _SOCIAL.search(text):
        primary = "content_editor"
        _append_once(supporting, "web_operator")
    elif _COMMUNICATION.search(text):
        primary = "communications"
        _append_once(supporting, "web_operator")
    elif _DOCUMENT.search(text):
        primary = "document_producer"
    elif _RESEARCH.search(text):
        primary = "research_analyst"
    elif _WEB.search(text):
        primary = "web_operator"
    elif _DESKTOP.search(text):
        primary = "desktop_operator"
    else:
        primary = "chief_of_staff"

    if _RESEARCH.search(text) and primary != "research_analyst":
        _append_once(supporting, "research_analyst")
    if _DOCUMENT.search(text) and primary != "document_producer":
        _append_once(supporting, "document_producer")
    if _WEB.search(text) and primary not in {"web_operator"}:
        _append_once(supporting, "web_operator")
    if _DESKTOP.search(text) and primary not in {"desktop_operator"}:
        _append_once(supporting, "desktop_operator")

    requested = set(understanding.get("requested_actions") or [])
    requires_approval = bool(_EXTERNAL.search(text)) or bool(
        requested.intersection({"publish", "submit", "send", "delete", "payment"})
    )
    if requires_approval:
        _append_once(supporting, "quality_reviewer")
    elif primary != "chief_of_staff":
        _append_once(supporting, "quality_reviewer")

    return {
        "primary_role": primary,
        "supporting_roles": supporting,
        "requires_approval": requires_approval,
    }


def context_note(plan: dict) -> str:
    primary = str(plan.get("primary_role") or "chief_of_staff")
    supporting = ", ".join(plan.get("supporting_roles") or []) or "none"
    return (
        "團隊責任分派（只影響規劃與回報，不建立第二個執行迴圈）："
        f"primary={primary}; supporting={supporting}。"
        "所有工具仍須走既有 safety、confirmation、executor 與 verification。"
    )
