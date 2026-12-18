"""ask_other_ai — give a question to ChatGPT / Gemini / Claude … in the owner's browser.

The owner is signed in to those sites in their everyday Chrome; the tool opens a new
chat, sends the question and reads the answer back (app.browser.ask_ai). The answer
is that AI's words: the summary says so, and the reply must not present it as
something 小言 checked.
"""

from __future__ import annotations

from app.agent import site_catalog
from app.browser import ask_ai
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    from app.tools import browser

    return browser._browser_available()


def _ask(payload: dict) -> ToolResult:
    from app.agent import progress_bus

    name = ask_ai.resolve(payload.get("ai", ""), payload.get("url", ""))[0] or "那個 AI"
    progress_bus.report(f"把問題交給 {name}，等它回答")
    r = ask_ai.ask(payload.get("ai", ""), payload.get("question", ""), url=payload.get("url", ""),
                   wait_s=float(payload.get("wait_seconds") or 120))
    data = {"ai": r.get("ai"), "answer": r.get("answer", ""), "complete": r.get("complete", False),
            "sent": r.get("sent", False)}
    if not r.get("success"):
        if r.get("error_type") == "login_required":
            data["next"] = "browser_wait_for_signin"   # the owner signs in, then ask again
        return ToolResult(success=False, summary=r.get("error_message") or "沒能問到。",
                          executed=bool(r.get("sent")), verified=False,
                          error_type=r.get("error_type") or "ask_failed", data=data)
    answer = r["answer"]
    tail = "" if r.get("complete") else "（它還在寫，這是目前的部分）"
    return results.ok(
        f"已在 {r['ai']} 送出問題並讀回它的回答（約 {len(answer)} 字）{tail}。"
        f"這是 {r['ai']} 的說法，轉告時要說是它說的，不是你查證過的。",
        data, executed=True, verified=True,
        verification_evidence=["question_sent", f"answer_read:{len(answer)}"])


def _map(args: dict) -> dict:
    return {"ai": str(args.get("ai") or ""), "question": str(args.get("question") or ""),
            "url": str(args.get("url") or ""), "wait_seconds": args.get("wait_seconds") or 120}


_NAMES = "、".join(e["name"] for e in site_catalog.AI_CHATS.values())

_SPECS = [
    ToolSpec(
        name="ask_other_ai",
        description=(f"到使用者瀏覽器裡已登入的其他 AI（{_NAMES}，或給網址的其他聊天 AI）開新對話、"
                     "送出問題、等它回答完，把回答讀回來。使用者說「去問 ChatGPT…」「叫 Gemini 幫我…」"
                     "「把這個丟給 Claude」時用；question 寫成要給那個 AI 的完整指令（帶上使用者給的內容）。"
                     "回覆時說明是那個 AI 的回答，必要時再幫使用者整理。"),
        parameters_schema={"type": "object", "required": ["question"], "properties": {
            "ai": {"type": "string", "description": f"{_NAMES} 其中之一"},
            "question": {"type": "string", "description": "要交給那個 AI 的完整問題或指令"},
            "url": {"type": "string", "description": "清單以外的聊天 AI 網址（選填）"},
            "wait_seconds": {"type": "integer", "description": "最多等幾秒（預設 120，最多 300）"}}},
        handler=_ask, capability=_available, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="browser",
        capability_category="browser",
    ),
]

for _spec in _SPECS:
    register(_spec)
