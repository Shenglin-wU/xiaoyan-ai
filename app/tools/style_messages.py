"""Style-learning user-facing messages + the vision-unavailable reporter.

Split out of style.py (S1 pure move): pure presentation — maps a vision-unavailable
reason to a specific human message and builds the honest failure ToolResult. No
behavior change; style.py re-exports these so existing call sites are unchanged.
"""

from __future__ import annotations

from app.tools import results
from app.tools.results import ToolResult

_NO_VISION_MSG = ("目前沒有可用的視覺模型可以讀畫面上的貼文。可以改設定支援視覺的 AI，"
                  "或直接貼上 5~10 篇你的代表貼文，我就能學你的風格。")

# Specific, human messages per vision-unavailable reason (Module C) — so the user
# sees the REAL cause, not a generic needs_vision_model.
_VISION_REASON_MSG = {
    "no_api_key": "目前選的 AI 服務商沒有設定金鑰，無法讀圖；請到設定頁輸入該服務商的金鑰。",
    "provider_no_vision": "目前選的 AI 服務商不支援讀圖（vision）；請改用支援視覺的服務商（例如 OpenAI 或 Claude）。",
    "insufficient_balance": "讀圖失敗：餘額不足或額度用罄，請到該服務商後台儲值或確認額度。",
    "quota": "讀圖失敗：請求過多或額度受限，請稍後再試或確認額度。",
    "invalid_key": "讀圖失敗：該服務商的金鑰無效或權限不足，請到設定頁重新輸入金鑰。",
    "vision_sdk_or_transport_error": "讀圖失敗：視覺讀取管道發生問題，請稍後再試。",
}


def _vision_unavailable(res: dict) -> ToolResult:
    """Report the SPECIFIC vision-unavailable reason (not a blanket needs_vision_model)."""
    reason = res.get("reason") or "needs_vision_model"
    msg = res.get("detail") or _VISION_REASON_MSG.get(reason) or _NO_VISION_MSG
    return results.fail(reason, msg)
