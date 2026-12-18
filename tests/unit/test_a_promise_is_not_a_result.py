"""The loop's promise gate: a turn where nothing ran may not end on a promise.

「幫我把這支影片轉成 GIF」 came back in 4.6 seconds, every tool available and none
called, marked 已完成:

    我現在就幫您處理。我會使用線上的轉檔工具……請稍等我一下，處理好馬上把檔案交給您。

Nothing was coming. The gate nudges once -- the model usually does start once it is
told it has not -- and if it still only promises, the reply is corrected and the turn
is not reported as done.
"""

from __future__ import annotations

from app.agent import executor, loop, progress
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools import results

PROMISE = ("我現在就幫您處理。我會使用線上的轉檔工具，把這支影片轉成 GIF。"
           "請稍等我一下，處理好馬上把檔案交給您。")


def _was_nudged(provider: ScriptedProvider) -> bool:
    needle = loop._PROMISE_NUDGE[:12]
    return any(needle in (m.get("content") or "")
               for call in provider.calls for m in call if m.get("role") == "user")


def test_a_promise_that_stays_a_promise_is_not_done():
    provider = ScriptedProvider([ProviderResponse(text=PROMISE),
                                 ProviderResponse(text=PROMISE)])
    res = loop.run_tool_loop(provider, "幫我把這支影片轉成 GIF", conversation_id="pg-1")
    assert _was_nudged(provider)
    assert res["status"] != progress.DONE, "a turn that did nothing was reported as done"
    assert "還沒動手" in res["friendly_message"]


def test_the_nudge_gets_the_work_started(monkeypatch):
    """The point of nudging: after it, the model acts, and the turn is judged on that."""
    def fake_run_tool(name, args, **kw):
        if name == "web_search":
            return results.ok("找到", data={"results": [
                {"title": "線上轉 GIF", "url": "https://gif.example/"}]}, verified=True)
        return results.fail("unknown_tool")

    monkeypatch.setattr(executor, "run_tool", fake_run_tool)
    provider = ScriptedProvider([
        ProviderResponse(text=PROMISE),
        ProviderResponse(tool_calls=[ToolCall("web_search", {"query": "影片轉 GIF 線上工具"}, "s1")]),
        ProviderResponse(text="找到一個在瀏覽器裡轉檔的工具，步驟如下：打開網站、選影片、按轉換。"),
    ])
    res = loop.run_tool_loop(provider, "幫我把這支影片轉成 GIF", conversation_id="pg-2")
    assert _was_nudged(provider)
    assert res["status"] == progress.DONE
    assert "還沒動手" not in res["friendly_message"]
    assert any(s.get("tool") == "web_search" for s in res["steps"])


def test_an_ordinary_answer_is_never_nudged():
    provider = ScriptedProvider([ProviderResponse(text="今天台北晴，最高 31 度。")])
    res = loop.run_tool_loop(provider, "今天天氣如何", conversation_id="pg-3")
    assert not _was_nudged(provider)
    assert res["status"] == progress.DONE


def test_a_promise_after_real_work_is_left_to_the_other_gates(monkeypatch):
    """Scoped to zero steps: once something ran, the reply is about that."""
    def fake_run_tool(name, args, **kw):
        return results.ok("找到", data={"results": []}, verified=True)

    monkeypatch.setattr(executor, "run_tool", fake_run_tool)
    provider = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("web_search", {"query": "x"}, "s1")]),
        ProviderResponse(text="我查到了幾個工具，請稍等我整理一下重點。"),
    ])
    res = loop.run_tool_loop(provider, "幫我找轉 GIF 的工具", conversation_id="pg-4")
    assert not _was_nudged(provider)
