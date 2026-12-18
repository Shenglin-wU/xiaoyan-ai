"""conversation_start_fresh — clear this conversation from the screen and start again.

Owner, 2026-11-09, right after updating to 0.1.89: 「把我們的對話清空 但保留log」. 小言 had
nothing to do it with and answered that the owner should press 「開啟新對話」 - a button
the orb does not have. Now the conversation starts again from here: the chat panel
empties, the model's context and every follow-up read only what comes after, and nothing
is deleted - every message stays in the database (recall_conversation still finds it)
and every log stays as it was. 「把剛剛清掉的對話拿回來」 undoes it.

Which conversation: the one the loop is working on (`cancellation.active()`), never one
the model names.
"""

from __future__ import annotations

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

# The reply meta key the orb / web page clears its panel on.
META_KEY = "start_fresh"


def _available() -> bool:
    return True


def _conversation(payload: dict) -> str:
    cid = str(payload.get("conversation_id") or "").strip()
    if cid:
        return cid
    try:
        from app.agent import cancellation

        return str(cancellation.active() or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _fresh(payload: dict) -> ToolResult:
    from app.db import database

    cid = _conversation(payload)
    if not cid:
        return results.fail("no_conversation", "不知道是哪一段對話，沒有清空任何東西。")
    if str(payload.get("action") or "clear") == "undo":
        out = database.undo_conversation_fresh(cid)
        if not out.get("restored"):
            return results.fail("nothing_to_undo", "這段對話沒有被清空過，沒有東西可以拿回來。")
        back = len(database.recent_messages(cid, limit=30))
        return results.ok(f"已把清空前的對話拿回來（畫面重新載入後會看到最近 {back} 則）。",
                          {META_KEY: "undo"}, executed=True, verified=True,
                          verification_evidence=[f"{META_KEY}:undo", f"history_back:{back}"])
    out = database.start_conversation_fresh(cid)
    left = database.recent_messages(cid, limit=5)
    if left:
        return results.fail("verification_failed", "清空後的對話紀錄還讀得到舊訊息，沒有清乾淨。")
    return results.ok(
        f"這段對話已從畫面和接下來的對話中清空（{out['hidden']} 則）。紀錄和 log 都還在，"
        "之後問以前聊過什麼還查得到；要拿回來就說「把清掉的對話拿回來」。",
        {META_KEY: "clear", "hidden": out["hidden"]}, executed=True, verified=True,
        verification_evidence=[f"{META_KEY}:clear", "history_after_clear:0"])


def _map(args: dict) -> dict:
    action = str(args.get("action") or "clear").strip().lower()
    return {"action": "undo" if action == "undo" else "clear"}


def meta_from_steps(steps) -> dict:
    """The panel action a turn's conversation_start_fresh step asks the client for."""
    for step in reversed(list(steps or ())):
        if str(step.get("tool") or "") != "conversation_start_fresh" or not step.get("success", True):
            continue
        for ev in step.get("verification_evidence") or ():
            key, _, value = str(ev).partition(":")
            if key == META_KEY and value in ("clear", "undo"):
                return {META_KEY: value}
    return {}


_SPECS = [
    ToolSpec(
        name="conversation_start_fresh",
        description=("清空這段對話、重新開始：對話視窗清乾淨，之後的對話不再接著以前的內容。"
                     "什麼都不刪：訊息紀錄和 log 都保留（recall_conversation 還查得到），"
                     "也隨時能用 action=undo 拿回來，所以使用者說清空對話、清掉／清空聊天紀錄、"
                     "開新對話、從頭開始聊時直接用，不用先問、不要說「無法復原」。"
                     "只在使用者要求時使用，不要叫使用者自己去按按鈕。"),
        parameters_schema={"type": "object", "properties": {
            "action": {"type": "string", "enum": ["clear", "undo"],
                       "description": "clear 清空並重新開始（預設）；undo 拿回上一次清掉的對話"}}},
        handler=_fresh, capability=_available, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="system",
        capability_category="system",
    ),
]

for _spec in _SPECS:
    register(_spec)
