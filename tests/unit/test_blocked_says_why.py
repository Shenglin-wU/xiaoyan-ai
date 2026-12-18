"""「對 要修復 為甚麼不能查」

Asked to read a folder under AppData, 小言 tried file_list, file_list, file_search,
file_copy and desktop_open_path - five refusals - and ended with 「我停在『查資料』這
一步」. The white wall was right to refuse; what was missing is the sentence saying
WHICH place is out of bounds and what would work instead.
"""
from __future__ import annotations

from app.agent import executor, loop, safety_reasons
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools import results

APPDATA = r"C:\Users\example\AppData\Local\Temp\inv"


def test_the_refusal_names_the_place_and_an_alternative():
    text = safety_reasons.explain("read_path_blocked", "file_list", {"path": APPDATA})
    assert APPDATA in text and "AppData" in text
    assert "桌面" in text and "不能讀" in text


def test_every_refusal_reason_has_words():
    for reason in ("outside_workspace", "permanent_delete_forbidden",
                   "system_path_forbidden", "publish_requires_authorization"):
        assert len(safety_reasons.explain(reason)) > 12
    unknown = safety_reasons.explain("brand_new_reason")
    assert "brand_new_reason" in unknown, "an unnamed reason still says what it was"


def test_a_blocked_tool_call_carries_the_sentence(monkeypatch):
    out = executor.run_tool("file_list", {"path": APPDATA}, allowed_roots=[])
    assert out.error_type == "blocked_by_safety"
    assert "AppData" in (out.error_message or "")
    assert (out.data or {}).get("reason") == "read_path_blocked"


def test_the_reply_is_the_reason_when_everything_was_refused(monkeypatch):
    monkeypatch.setattr(executor, "run_tool",
                        lambda name, args, **kw: results.fail(
                            "blocked_by_safety",
                            safety_reasons.explain("read_path_blocked", name, args)))
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("file_list", {"path": APPDATA}, "1")]),
        ProviderResponse(text=""),
    ])
    res = loop.run_tool_loop(provider, "把這個資料夾的發票整理成 Excel", conversation_id="blk-1")
    assert "AppData" in res["friendly_message"] and "桌面" in res["friendly_message"]
    assert res["status"] == "部分完成"


def test_the_model_is_told_once_not_to_retry_the_same_place(monkeypatch):
    monkeypatch.setattr(executor, "run_tool",
                        lambda name, args, **kw: results.fail(
                            "blocked_by_safety",
                            safety_reasons.explain("read_path_blocked", name, args)))
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("file_list", {"path": APPDATA}, "1")]),
        ProviderResponse(tool_calls=[ToolCall("file_search", {"root": APPDATA}, "2")]),
        ProviderResponse(text="這個資料夾我讀不到。"),
    ])
    loop.run_tool_loop(provider, "整理發票", conversation_id="blk-2")
    last = provider.calls[-1]        # every round carries the whole conversation
    nudges = [m for m in last
              if m.get("role") == "user" and "安全規則擋下" in str(m.get("content") or "")]
    assert len(nudges) == 1, "said once, not once per refusal"
