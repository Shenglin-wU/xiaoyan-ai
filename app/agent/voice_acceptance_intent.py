"""Deterministic voice-acceptance guidance for formal release testing."""

from __future__ import annotations

import re

from app.agent import progress
from app.db import database
from app.runtime import voice_acceptance


_RE = re.compile(
    r"(?:開始語音驗收|語音驗收|語音樣本|實體麥克風.*(?:驗收|測試|樣本)|收集.*語音|voice\s*acceptance)",
    re.I,
)


def is_voice_acceptance_question(text: str) -> bool:
    return bool(_RE.search(text or ""))


def answer(text: str = "") -> dict | None:
    if not is_voice_acceptance_question(text):
        return None
    assistant_name = database.get_setting("assistant_nickname", "小言") or "小言"
    plan = voice_acceptance.plan(assistant_name=assistant_name, prompt_limit=6)
    rec = plan["progress"]["voice_recognitions"]
    tts = plan["progress"]["tts_start_latency_samples"]
    lines = [
        "可以，現在用桌面對話球做語音驗收。",
        f"目前語音辨識樣本：{rec['count']}/{rec['required']}，還缺 {rec['missing']} 筆。",
        f"開始朗讀延遲樣本：{tts['count']}/{tts['required']}，還缺 {tts['missing']} 筆。",
        "測試規則：",
    ]
    lines.extend(f"{idx}. {step}" for idx, step in enumerate(plan["steps"], start=1))
    lines.append("建議接著照這幾句說：")
    lines.extend(f"- {prompt}" for prompt in plan["prompts"])
    if plan.get("ready"):
        lines.append("目前語音樣本已達最低門檻，下一步請重跑正式上線狀態確認。")
    else:
        lines.append("測完後再問我「正式上線狀態」，我會直接告訴你缺口是否變少。")
    return {
        "status": progress.DONE,
        "friendly_message": "\n".join(lines),
        "steps": [],
        "confirmation": None,
        "context_update": {"voice_acceptance": {
            "ready": plan.get("ready"),
            "progress": plan.get("progress"),
            "next_prompt": plan.get("next_prompt"),
        }},
        "meta": {
            "reason": "voice_acceptance_session",
            "tool_loop": False,
            "quality_intent": "voice_acceptance_session",
        },
    }
