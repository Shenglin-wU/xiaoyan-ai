"""Deterministic field-acceptance guidance for formal release testing."""

from __future__ import annotations

import re

from app.agent import progress
from app.runtime import field_acceptance


_RE = re.compile(
    r"(?:開始實機驗收|實機驗收|乾淨電腦測試|正式上線實機|field\s*acceptance|clean\s*install)",
    re.I,
)


def is_field_acceptance_question(text: str) -> bool:
    return bool(_RE.search(text or ""))


def answer(text: str = "") -> dict | None:
    if not is_field_acceptance_question(text):
        return None
    plan = field_acceptance.plan()
    lines = [
        "可以，現在進入正式上線前的實機驗收。",
        f"目前實機驗收：{plan['passed_count']}/{plan['total_count']}，還缺 {plan['missing_count']} 項。",
    ]
    next_check = plan.get("next_check")
    if next_check:
        lines.append(f"下一項建議先測：{next_check['label']}。")
        lines.append("測試步驟：")
        lines.extend(f"{idx}. {step}" for idx, step in enumerate(next_check["steps"], start=1))
        lines.append("記錄方式：")
        lines.append(next_check["record_command"])
    else:
        lines.append("目前沒有缺少的實機驗收項目。正式發布前仍建議再跑一次 formal release gate。")
    lines.append("注意：這個流程只會引導測試，不會自己把未測項目記成通過。")
    return {
        "status": progress.DONE,
        "friendly_message": "\n".join(lines),
        "steps": [],
        "confirmation": None,
        "context_update": {"field_acceptance": {
            "ready": plan.get("ready"),
            "passed_count": plan.get("passed_count"),
            "total_count": plan.get("total_count"),
            "missing_count": plan.get("missing_count"),
            "next_check": next_check,
        }},
        "meta": {
            "reason": "field_acceptance_session",
            "tool_loop": False,
            "quality_intent": "field_acceptance_session",
        },
    }
