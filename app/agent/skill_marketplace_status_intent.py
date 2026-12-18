"""Deterministic status answer for user-taught skill marketplace sync."""

from __future__ import annotations

import re

from app.agent import progress
from app.runtime import skill_marketplace_status


_RE = re.compile(
    r"(?:技能市集狀態|技能市場狀態|技能上傳狀態|技能同步狀態|其他使用者.*技能|下載技能.*學習|skill\s*market)",
    re.I,
)


def is_skill_marketplace_status_question(text: str) -> bool:
    return bool(_RE.search(text or ""))


def answer(text: str = "") -> dict | None:
    if not is_skill_marketplace_status_question(text):
        return None
    status = skill_marketplace_status.summary()
    queue = status["queue"]
    live = status["live"]
    preflight = status["preflight"]
    if status["ready"]:
        headline = "目前技能市集鏈路已驗證可用。"
    else:
        headline = "目前技能市集鏈路還有需要處理或重新驗證的項目。"
    lines = [
        headline,
        f"本機待上傳佇列：{queue['queued']} 筆。",
        f"離線合約測試：{'通過' if preflight['passed'] else '未通過'}。",
        f"真實跨用戶驗證：{'通過' if live['cross_user_verified'] else '未通過'}。",
    ]
    if live.get("site"):
        lines.append(f"官網：{live['site']}。")
    if status["blockers"]:
        lines.append("目前阻塞：")
        lines.extend(f"- {item}" for item in status["blockers"])
    lines.append("下一步：")
    lines.extend(f"- {item}" for item in status["next_actions"])
    lines.append("這個狀態不包含 Token、Email、技能全文或本機路徑。")
    return {
        "status": progress.DONE,
        "friendly_message": "\n".join(lines),
        "steps": [],
        "confirmation": None,
        "context_update": {"skill_marketplace_status": {
            "ready": status.get("ready"),
            "blockers": status.get("blockers"),
            "queue": status.get("queue"),
            "preflight": status.get("preflight"),
            "live": status.get("live"),
        }},
        "meta": {
            "reason": "skill_marketplace_status",
            "tool_loop": False,
            "quality_intent": "skill_marketplace_status",
        },
    }
