"""Deterministic answer for the full product-goal status."""

from __future__ import annotations

import re

from app.agent import progress
from app.runtime import goal_status


_RE = re.compile(
    r"(?:整體進度|目標進度|目前完成到哪|基本功能.*可以使用|台灣.*賈維斯.*進度|goal\s*status|正式目標)",
    re.I,
)


_ABOUT_SELF_RE = re.compile(r"小言|你(?:的|現在|目前)|賈維斯", re.I)


def is_goal_status_question(text: str) -> bool:
    """About 小言's own progress: 「幫我整理專案整體進度寫成週報」 is the owner's project.
    Said with no subject (「整體進度」) it is about 小言."""
    t = text or ""
    if not _RE.search(t):
        return False
    if _ABOUT_SELF_RE.search(t):
        return True
    rest = re.sub(r"[\s，,。.！!？?]|現在|目前|你|的|了|嗎|呢|吧|怎麼樣|如何|多少|到哪", "", _RE.sub("", t))
    return not rest


def answer(text: str = "") -> dict | None:
    if not is_goal_status_question(text):
        return None
    status = goal_status.summary()
    lines = [
        "目前整體目標還沒有全部完成。",
        f"已通過：{status['passed_count']}/{status['total_count']} 項。",
    ]
    if status.get("all_passed"):
        lines[0] = "目前整體目標矩陣已全部通過。"
    next_focus = status.get("next_focus")
    if next_focus:
        lines.append(f"下一個最重要缺口：{next_focus['label']}。")
        if next_focus.get("blockers"):
            lines.append("主要原因：")
            lines.extend(f"- {item}" for item in next_focus["blockers"][:5])
    failed = status.get("failed_items") or []
    if failed:
        lines.append("尚未完成項目：")
        lines.extend(f"- {item['label']}" for item in failed[:8])
    if status.get("next_actions"):
        lines.append("建議下一步：")
        lines.extend(f"- {item}" for item in status["next_actions"][:6])
    lines.append("這份狀態只根據本機報告與驗收證據，不會讀取私人對話、帳號或檔案內容。")
    return {
        "status": progress.DONE,
        "friendly_message": "\n".join(lines),
        "steps": [],
        "confirmation": None,
        "context_update": {"goal_status": {
            "all_passed": status.get("all_passed"),
            "passed_count": status.get("passed_count"),
            "total_count": status.get("total_count"),
            "next_focus": next_focus,
            "failed_items": failed,
        }},
        "meta": {
            "reason": "goal_status",
            "tool_loop": False,
            "quality_intent": "goal_status",
        },
    }
