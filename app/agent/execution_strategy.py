"""Execution strategy (通用 Web Agent §一).

Decides HOW to execute a resolved target, enforcing the product rule: external website
tasks are WEB-FIRST (open / switch to the site, then observe) — never a backend
"fantasy" flow before the page is even open. A backend connector is used ONLY when it
genuinely exists, is authorized, and its result is verifiable.

Pure + offline-testable. Site-agnostic; the per-channel ranking inside the web path is
delegated to channel_selector (read-data-before-puppeteering), but the top-level
strategy never silently substitutes a guessed backend for an unopened site.
"""

from __future__ import annotations

from typing import Any

from app.agent import mode_policy
from app.agent import target_resolver as tr

WEB_FIRST = "web_first"
DRAFT_PREVIEW = "draft_preview"          # a web_app task that must NOT open the site yet
BACKEND_API = "backend_api"
DATA_SOURCE_FIRST = "data_source_first"
LOCAL_APP = "local_app"
PURE_CHAT = "pure_chat"


def decide(resolution: dict, *, connector_available: bool = False,
           connector_authorized: bool = False, result_verifiable: bool = False,
           understanding: dict | None = None) -> dict[str, Any]:
    """Return {strategy, web_first, open_target_first, reason, steps}.

    web_first is gated by action_stage, NOT just target_type (通用 Web Agent §一):
    a draft preview never opens the site; fill/publish/query do.
    """
    r = resolution or {}
    stage = r.get("action_stage", "")
    policy = mode_policy.decide(
        r, understanding,
        connector_available=connector_available,
        connector_authorized=connector_authorized,
        result_verifiable=result_verifiable,
    )

    if policy["mode"] == mode_policy.LOCAL_OPERATION:
        return _out(LOCAL_APP, web_first=False, reason=policy["reason"],
                    mode_policy=policy)
    if policy["mode"] == mode_policy.PURE_CHAT:
        return _out(PURE_CHAT, web_first=False, reason=policy["reason"],
                    mode_policy=policy)
    if policy["mode"] == mode_policy.DATA_SOURCE_FIRST:
        strategy = BACKEND_API if policy["reason"] == "authorized_verifiable_connector" \
            else DRAFT_PREVIEW if stage == tr.DRAFT_PREVIEW_ONLY else DATA_SOURCE_FIRST
        return _out(strategy, web_first=False, reason=policy["reason"],
                    mode_policy=policy)
    return _out(WEB_FIRST, web_first=True, reason=policy["reason"],
                target_url=r.get("target_url", ""), mode_policy=policy)


def _out(strategy: str, *, web_first: bool, reason: str, target_url: str = "",
         mode_policy: dict | None = None) -> dict[str, Any]:
    steps = []
    if web_first:
        steps = ["open_or_switch_target_site", "observe_page", "handle_obstructions",
                 "find_entry", "fill_or_search", "verify_result", "commit_gate"]
    return {"strategy": strategy, "web_first": web_first,
            "open_target_first": web_first, "reason": reason,
            "target_url": target_url, "steps": steps,
            "mode_policy": mode_policy or {}}


def directive(resolution: dict, strategy: dict) -> str:
    """A short loop-prompt directive enforcing web-first for this turn (a hint; the
    model still does the real work via browser tools)."""
    if not strategy.get("web_first"):
        return ""
    r = resolution or {}
    url = r.get("target_url") or "目標網站"
    plat = r.get("platform") or r.get("target_site") or "目標網站"
    return (
        "這是一個外部網站任務（web-first）。請務必先用瀏覽器打開或切換到目標網站本身，"
        f"再觀察頁面、處理彈窗、找入口、填入、查詢或送出——不要在還沒打開「{plat}」之前，"
        f"就用後端或抽象流程猜測完成。目標網站：{url}。"
        "若頁面有 Cookie／公告／同意視窗等阻擋物，先安全關閉或接受必要條款再繼續；"
        "找不到輸入框或按鈕時，改用視覺候選與安全試探，不要叫使用者自己貼或自己點，"
        "除非真的需要使用者處理（登入／驗證碼／兩步驟驗證／權限）。"
    )
