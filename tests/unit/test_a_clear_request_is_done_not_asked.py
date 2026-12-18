"""「把聊天紀錄清空」 is done, not asked about twice, and not handed zero tools.

Live on the paid key (2026-11-09): 「把聊天紀錄清空」 and 「幫我刪掉聊天紀錄」 were read as small
talk (聊天 inside 聊天紀錄) although understanding had named them delete_files - an intent
missing from the work list - so the model had no tools and answered 「請確認是否要清空…
確認後將無法復原」 and then 「請點選畫面上的『開啟新對話』」, a button that does not exist.
"""

from __future__ import annotations

from app.agent import completion_claim, executor, loop, progress, tool_access_policy, understanding
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools import results


def _mode(text):
    return tool_access_policy.decide(understanding.understand(text, {}))["mode"]


def test_clearing_the_chat_history_gets_its_tools():
    for text in ("把聊天紀錄清空", "幫我刪掉聊天紀錄", "清空聊天記錄"):
        assert _mode(text) == "unrestricted", text
    assert _mode("現在前景視窗是什麼？") == "unrestricted"          # read_screen needs a look
    for text in ("我們來聊天吧", "陪我聊天", "講個笑話", "有聽到我說話嗎？"):
        assert _mode(text) == "conversation_only", text


def test_asking_in_words_to_confirm_what_was_asked_is_told_apart():
    asked = "請確認是否要清空目前的對話紀錄？確認後將無法復原。"
    assert completion_claim.confirms_in_words(asked, "把聊天紀錄清空")
    assert completion_claim.confirms_in_words("確定要把押金改成 40,000 嗎？", "把押金改成 40,000")
    assert not completion_claim.confirms_in_words(asked, "可以清空聊天紀錄嗎？")       # the owner asked
    assert not completion_claim.confirms_in_words("請問是哪一個檔案？", "幫我刪掉那個檔案")
    assert not completion_claim.confirms_in_words("已清空，紀錄都還在。", "把聊天紀錄清空")


def _nudged(provider):
    needle = loop._CONFIRM_NUDGE[:12]
    return any(needle in (m.get("content") or "") for call in provider.calls for m in call
               if m.get("role") == "user")


def test_a_question_in_words_goes_back_once_and_the_work_gets_done(monkeypatch):
    ran = []

    def fake_run_tool(name, args, **kw):
        ran.append(name)
        return results.ok("已清空", data={"start_fresh": "clear"}, executed=True, verified=True,
                          verification_evidence=["start_fresh:clear"])

    monkeypatch.setattr(executor, "run_tool", fake_run_tool)
    provider = ScriptedProvider([
        ProviderResponse(text="請確認是否要清空目前的對話紀錄？確認後將無法復原。"),
        ProviderResponse(tool_calls=[ToolCall("conversation_start_fresh", {}, "c1")]),
        ProviderResponse(text="對話清空了，紀錄都還在。"),
    ])
    res = loop.run_tool_loop(provider, "把聊天紀錄清空", conversation_id="cq-1")
    assert _nudged(provider) and ran == ["conversation_start_fresh"]
    assert res["status"] == progress.DONE


def test_a_real_question_back_is_left_alone():
    provider = ScriptedProvider([ProviderResponse(text="請問是要刪掉桌面上的哪一個檔案？")])
    loop.run_tool_loop(provider, "幫我刪掉那個檔案", conversation_id="cq-2")
    assert not _nudged(provider)
