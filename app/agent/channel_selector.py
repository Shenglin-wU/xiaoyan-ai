"""Channel Selector (§7) — pick the fastest, most reliable execution channel for
a goal, site-agnostically.

This produces a RANKED preference list (with reasons) that is injected into the
agent loop as a hint. It never forces a fixed flow and never encodes per-site
logic — the LLM remains the decision maker and may choose otherwise based on
real tool results. It exists so the model is nudged to "read data directly"
rather than "simulate a mouse" when a cheaper channel exists.

Priority ladder (cheapest/most-reliable first):
  1. local_api      — read state directly on this machine
  2. official_api   — official API / open data
  3. web_research    — web search + web read (for data/research tasks)
  4. browser_dom     — foreground browser DOM/action layer
  5. desktop_uia     — visible desktop UI automation
  6. vision          — screen understanding when semantic layers miss
  7. coordinates     — raw coordinate clicks (verified last resort)
"""

from __future__ import annotations

from typing import Any

LOCAL_API = "local_api"
OFFICIAL_API = "official_api"
WEB_RESEARCH = "web_research"
BROWSER_DOM = "browser_dom"
DESKTOP_UIA = "desktop_uia"
VISION = "vision"
COORDINATES = "coordinates"

LADDER = [LOCAL_API, OFFICIAL_API, WEB_RESEARCH, BROWSER_DOM, DESKTOP_UIA, VISION, COORDINATES]

# Intent → the channels worth considering, best-first. Generic, not per-site.
_INTENT_CHANNELS: dict[str, list[str]] = {
    "research": [OFFICIAL_API, WEB_RESEARCH, BROWSER_DOM],
    "decision_support": [OFFICIAL_API, WEB_RESEARCH],
    "financial_guidance": [OFFICIAL_API, WEB_RESEARCH],
    "open_result": [WEB_RESEARCH, BROWSER_DOM],
    "play_media": [BROWSER_DOM],
    "open_url": [BROWSER_DOM],
    "social_post": [BROWSER_DOM, DESKTOP_UIA, VISION, COORDINATES],
    "form_fill": [BROWSER_DOM, DESKTOP_UIA, VISION, COORDINATES],
    "compose_email": [BROWSER_DOM, DESKTOP_UIA, VISION, COORDINATES],
    "send_message": [BROWSER_DOM, DESKTOP_UIA, VISION, COORDINATES],
    "browser_operation": [BROWSER_DOM, DESKTOP_UIA, VISION, COORDINATES],
    "open_app": [DESKTOP_UIA, LOCAL_API],
    # Open a program and do things in it: the program's own window is the channel.
    "operate_app": [DESKTOP_UIA],
    "file_op": [LOCAL_API],
    "organize": [LOCAL_API],
    "clipboard": [LOCAL_API],
    "compose_document": [LOCAL_API],
    "delete_files": [LOCAL_API],
    # Local work, named by understanding. Without an entry here the unknown-intent
    # default is [WEB_RESEARCH, BROWSER_DOM, LOCAL_API], so 「摘要這份合約」 and
    # 「這個估價單放到哪裡去了」 were hinted toward the web before the disk.
    "read_document": [LOCAL_API],
    "local_file_search": [LOCAL_API],
    "edit_image": [LOCAL_API],
    "edit_video": [LOCAL_API],
    "safety_check": [LOCAL_API],
    "schedule_task": [LOCAL_API],
    "save_result": [LOCAL_API],
    "transform_text": [LOCAL_API],
    "creative_generation": [LOCAL_API],
    # Reading the screen is a desktop capture + vision task, never a web lookup.
    "read_screen": [DESKTOP_UIA, VISION],
}

_HUMAN_TASK_TYPES = {"social_post", "form_fill", "compose_email", "send_message",
                     "maps_query", "real_price_query"}

_REASONS = {
    LOCAL_API: "可直接在本機讀取/操作，最快也最可靠",
    OFFICIAL_API: "官方資料來源最準確，且不需模擬點擊",
    WEB_RESEARCH: "用搜尋＋閱讀取得資料，比逐步操作網頁快",
    BROWSER_DOM: "需要實際操作前景網頁時可用 DOM，但必須對齊可見頁面",
    DESKTOP_UIA: "直接操作畫面上看得到的視窗、按鈕與輸入框",
    VISION: "當 DOM/UIA 看不清時，用畫面理解補上眼睛",
    COORDINATES: "最後手段：座標操作，且動作後要驗證",
}


def _looks_like_human_operation(u: dict[str, Any]) -> bool:
    intent = (u.get("intent") or "").lower()
    task_type = (u.get("task_type") or u.get("target_task_type") or "").lower()
    action = (u.get("action_stage") or "").lower()
    requested = " ".join(str(x).lower() for x in (u.get("requested_actions") or []))
    if intent in _INTENT_CHANNELS and intent in {"social_post", "form_fill",
                                                  "compose_email", "send_message",
                                                  "browser_operation"}:
        return True
    if task_type in _HUMAN_TASK_TYPES:
        return True
    if action in {"fill_editor_only", "publish_request", "submit", "send"}:
        return True
    return any(k in requested for k in ("publish", "post", "send", "submit", "fill"))


def select(understanding: dict[str, Any]) -> dict[str, Any]:
    """Return {ranked: [{channel, reason}], primary, principles}.

    The ranked list is intent-driven and always ordered by the global ladder so
    cheaper channels win ties. Principles are passed through to remind the model
    of the "read, don't puppeteer" rules.
    """
    intent = (understanding or {}).get("intent", "") or "general"
    candidates = _INTENT_CHANNELS.get(intent)
    if not candidates:
        if _looks_like_human_operation(understanding or {}):
            candidates = [BROWSER_DOM, DESKTOP_UIA, VISION, COORDINATES]
        else:
            # Unknown intent: offer the safe generic set, ladder-ordered.
            candidates = [WEB_RESEARCH, BROWSER_DOM, LOCAL_API]
    # Stable order by the global ladder (cheaper/more reliable first).
    ordered = [c for c in LADDER if c in candidates]
    ranked = [{"channel": c, "reason": _REASONS.get(c, "")} for c in ordered]
    return {
        "ranked": ranked,
        "primary": ranked[0]["channel"] if ranked else BROWSER_DOM,
        "principles": [
            "能直接讀資料就不要先模擬滑鼠",
            "能用檔案/試算表 API 就不要逐格點擊",
            "人類操作任務以可見前景畫面為準，DOM 只能在對齊前景頁面時使用",
            "DOM/UIA 看不清時主動用 Vision，再用滑鼠鍵盤完成並驗證",
            "不要把提示當硬限制；工具失敗時要換通道重試",
            "不得為單一網站寫固定流程",
        ],
    }
