"""Degraded-mode strategy (賈維斯化 §五) — keep small JARVIS-like even when the AI
brain (LLM) is temporarily unreachable.

Three tiers:
  A. AI planner available           → normal LLM-driven planning.
  B. AI down + known low-risk task  → deterministic local fallback plan (no LLM).
  C. AI down + semantic/external/destructive → STOP + confirm; never publish, delete,
     pay, or fake completion.

Task risk classes (explicit, per §五):
  low_risk_local_task   — play media / open site / screenshot / read screen / organize files
  semantic_task         — needs language understanding
  external_commit_task  — publish / send / post / upload-share / email-send
  destructive_task      — delete / move-to-trash / uninstall / pay / transfer / format

Pure + offline-testable; the loop/router consult it.
"""

from __future__ import annotations

import re

from typing import Any

LOW_RISK_LOCAL = "low_risk_local_task"
SEMANTIC = "semantic_task"
EXTERNAL_COMMIT = "external_commit_task"
DESTRUCTIVE = "destructive_task"

_DESTRUCTIVE = ("刪除", "刪掉", "移除", "解除安裝", "格式化", "清空", "付款", "支付", "購買",
                "下單", "轉帳", "匯款", "刷卡", "delete", "uninstall", "format", "pay", "purchase")
_EXTERNAL = ("發布", "發佈", "發文", "發出去", "送出去", "貼文", "貼出去", "公開分享", "上傳並發布",
             "寄出", "寄信", "寄送", "publish", "post出去", "send email", "上傳分享")
_LOW_RISK_LOCAL = ("播放", "播一", "放一首", "放首", "聽", "音樂", "歌", "影片", "打開", "開啟",
                   "開一下", "截圖", "截一張", "看畫面", "讀畫面", "整理檔案", "整理資料夾",
                   "列出檔案", "開網站", "開網頁", "play", "open", "screenshot", "youtube")
# Low-risk tasks that have a deterministic local template (executable without an LLM).
_LOCAL_TEMPLATES = ("play_media", "open_site", "screenshot", "read_screen", "organize_files")


def classify_risk(text: str) -> str:
    t = text or ""
    if any(w in t for w in _DESTRUCTIVE):
        return DESTRUCTIVE
    if any(w in t for w in _EXTERNAL):
        return EXTERNAL_COMMIT
    if any(w in t for w in _LOW_RISK_LOCAL):
        return LOW_RISK_LOCAL
    return SEMANTIC


def local_template_for(text: str) -> str:
    """The deterministic local template name for a low-risk task, or '' if none."""
    t = (text or "").lower()
    # A PLAY template needs a play verb. 音樂 / 歌 / 影片 are nouns, and the nouns alone
    # sent 「我有一支影片想轉成 GIF…幫我找一個免費的線上工具」 down this template when a
    # malformed request made the brain look offline -- which opened YouTube with an
    # empty search and let the local controller play a recommendation on an unattended
    # machine. Same rule as bare 停: an ambiguous word needs command shape.
    from app.agent import goal_normalizer

    # The one play predicate. This module had its own verb list, and understanding
    # had a noun list; both decided 「play」 for a question about converting a video.
    if goal_normalizer.asks_to_play(text or ""):
        return "play_media"
    if any(w in (text or "") for w in ("截圖", "截一張", "screenshot")):
        return "screenshot"
    if any(w in (text or "") for w in ("打開", "開啟", "開網站", "開網頁", "open")):
        return "open_site"
    if any(w in (text or "") for w in ("整理檔案", "整理資料夾", "列出檔案", "organize")):
        return "organize_files"
    if any(w in (text or "") for w in ("看畫面", "讀畫面", "read screen")):
        return "read_screen"
    return ""


def decide(*, ai_available: bool, text: str) -> dict[str, Any]:
    """Decide the execution mode given brain availability + the task.

    Returns {mode, allow, risk, template, message}. mode ∈ ai_planner |
    local_fallback | stop_confirm."""
    risk = classify_risk(text)
    if ai_available:
        return {"mode": "ai_planner", "allow": True, "risk": risk,
                "template": local_template_for(text), "message": ""}
    # AI brain down:
    if risk == LOW_RISK_LOCAL:
        tmpl = local_template_for(text)
        if tmpl:
            return {"mode": "local_fallback", "allow": True, "risk": risk, "template": tmpl,
                    "message": "AI 大腦剛剛連線不穩，我先用本機能力幫你完成這個低風險任務。"}
        return {"mode": "stop_confirm", "allow": False, "risk": risk, "template": "",
                "message": "AI 大腦現在連線異常，這個我先暫停，等連線恢復再幫你做。"}
    if risk in (EXTERNAL_COMMIT, DESTRUCTIVE):
        return {"mode": "stop_confirm", "allow": False, "risk": risk, "template": "",
                "message": "這件事會對外發布或有風險，我現在無法完成查證與確認，所以先不替你送出。"}
    # semantic
    return {"mode": "stop_confirm", "allow": False, "risk": risk, "template": "",
            "message": "這件事需要 AI 判斷，我現在連線異常，先不替你做高風險或需要思考的操作。"}
