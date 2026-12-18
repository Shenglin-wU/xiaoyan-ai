"""`social_assignment`: the owner hands a social account to 小言 once, in their own words.

The same commands as the /assignments page (app/assignments/commands): create, pause,
resume, change, approve automatic publishing, permanently stop, show the state.
Permanently stopping and approving automatic publishing are asked first by safety (the
owner's yes is the confirmation); everything else happens at once. Phase 1 publishes to
the local mock platform only.
"""

from __future__ import annotations

from app.assignments import commands, intent
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    return True


def _run(payload: dict) -> ToolResult:
    text = str(payload.get("command") or "").strip()
    if not text:
        return results.fail("missing_command", "要對長期任務做什麼？請把使用者的原話放在 command。")
    parsed = intent.parse(text)
    if not parsed.get("action"):
        return results.fail("not_an_assignment_command", commands.apply(parsed)["message"])
    if parsed["action"] == "create" and parsed.pop("authorize_publish", None):
        # Setting up is not asked by safety, so it authorises nothing here: the assignment is
        # made, and letting it publish by itself is the 「可以自動發」 command, which IS asked.
        parsed["publish_asked"] = True
    if parsed["action"] == "bind":
        # Binding is the owner's yes to what a look at the page showed. This tool runs with
        # the confirmation already taken (for stop / approve); a model calling it twice must
        # not stand in for that yes - so nothing is bound from here.
        return results.fail("bind_in_the_conversation", (
            "綁定頁面要由使用者本人在對話裡說「綁定「名稱」的網址」加上網址；小言會先看一次那個頁面，再問使用者一次。"
            "這個工具不替使用者綁定。"))
    # Stop and approve were asked by safety before this ran (their verdict is medium).
    out = commands.apply(parsed, confirm=True, simulate=False)       # the chat: the real kind
    if not out.get("ok"):
        return results.fail("assignment_not_changed", out.get("message") or "沒有變更")
    a = out.get("assignment") or {}
    return results.ok(out["message"], {"action": parsed["action"], "assignment_id": a.get("id"),
                                       "status": a.get("status"), "page": "http://127.0.0.1:8800/assignments"},
                      executed=True, verified=True, verification_evidence=[f"assignment:{parsed['action']}"])


register(ToolSpec(
    name="social_assignment", capability_category="system", domain="system",
    description=("把一個社群帳號交給小言長期經營（每天自動準備貼文、檢查、到時間發布），或暫停、恢復、修改、"
                 "核准自動發布、永久停止、查看狀況。command 放使用者的原話，例如「幫我經營 FB 粉專『好宅日常』，"
                 "每天早上九點發一篇看屋小技巧，語氣親切，不要提政治」「暫停好宅日常」「改成每天晚上八點」"
                 "「好宅日常可以自動發」「永久停止好宅日常」。目前只發到本機的模擬平台；撰寫預設是模擬 AI（不呼叫真的 AI、不花錢）。"),
    parameters_schema={"type": "object", "required": ["command"],
                       "properties": {"command": {"type": "string", "description": "使用者對長期任務說的原話"}}},
    handler=_run, capability=_available, payload_mapper=lambda a: {"command": a.get("command") or ""},
    risk_level="low", state=STABLE, has_integration_test=True))
