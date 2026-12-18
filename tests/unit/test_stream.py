"""SSE streaming path (§11) — offline, scripted provider injected via monkeypatch."""

import json

from app.agent import router
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools.results import ToolResult


def _events(frames):
    out = []
    for f in frames:
        assert f.startswith("data: ") and f.endswith("\n\n")
        out.append(json.loads(f[6:].strip()))
    return out


def test_stream_emits_progress_then_result(monkeypatch):
    sp = ScriptedProvider([ProviderResponse(text="好了，已完成。")])
    monkeypatch.setattr(router, "select_provider", lambda: (sp, ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)  # injected provider, no real key
    events = _events(list(router.handle_chat_stream("幫我做一件普通任務")))
    types = [e["event"] for e in events]
    assert types[0] == "accepted"
    assert "understanding" in types and "understood" in types
    assert types[-1] == "result"
    # the very first frame arrives before any model call (immediate ack)
    assert events[0]["conversation_id"]

    final = events[-1]["result"]
    assert final["status"] == "已完成"
    assert final["display_text"] and final["speakable_text"]
    assert "metrics" in final and final["metrics"]["time_to_first_response_ms"] is not None


def test_stream_emits_executing_event_for_tool(monkeypatch):
    sp = ScriptedProvider([
        ProviderResponse(tool_calls=[ToolCall("web_search", {"query": "房仲免費推廣平台"}, "c1")]),
        ProviderResponse(text="完成。"),
    ])
    monkeypatch.setattr(router, "select_provider", lambda: (sp, ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)  # injected provider, no real key
    monkeypatch.setattr(
        "app.agent.loop.executor.run_tool",
        lambda *args, **kwargs: ToolResult(
            success=True,
            summary="找到可用資料。",
            data={"results": []},
            executed=True,
            verified=True,
        ),
    )
    events = _events(list(router.handle_chat_stream(
        "我是房仲，FB 已經做了，還有哪些免費、人流多的推廣平台？"
    )))
    types = [e["event"] for e in events]
    assert "executing" in types
    assert types[-1] == "result"


def test_stream_no_provider_yields_honest_result(monkeypatch):
    # §三: with no API key, a non-task chat must yield an HONEST result (not a fake
    # completion, not a crash) -- the brain gate explains the key is not set rather
    # than dead-ending. (Behaviour intentionally changed from the old generic "失敗".)
    monkeypatch.setattr(router, "select_provider", lambda: (None, "no_api_key"))
    # 用真正需要大腦的任務(招呼語現在本地秒回、不需 provider,不適合當「缺 key」測例)
    events = _events(list(router.handle_chat_stream("幫我查台積電今天股價")))
    types = [e["event"] for e in events]
    assert types[-1] == "result"
    res = events[-1]["result"]
    assert res["status"] != "已完成"                      # never a fake completion
    blob = (res.get("display_text", "") or "") + (res.get("friendly_message", "") or "")
    assert ("API Key" in blob or "連" in blob
            or res.get("meta", {}).get("reason", "").startswith("ai_offline"))


def test_stream_no_provider_low_risk_play_falls_back(monkeypatch):
    # §三: a low-risk YouTube task with no provider must NOT dead-end -> local fallback.
    monkeypatch.setattr(router, "select_provider", lambda: (None, "no_api_key"))
    monkeypatch.setattr("app.browser.media_entry.play",
                        lambda q, **k: {"result": "success", "search_count": 1,
                                        "candidate_count": 8, "click_method": "uia_invoke",
                                        "verification_evidence": ["window_title_changed"]})
    monkeypatch.setattr("app.agent.skills.youtube_play.run", lambda *a, **k: None)   # the fallback itself
    events = _events(list(router.handle_chat_stream("我想看 YouTube 抖音音樂")))
    res = events[-1]["result"]
    assert events[-1]["event"] == "result"
    assert (res.get("context_update") or {}).get("fallback_used") is True
    blob = (res.get("display_text", "") or "") + (res.get("friendly_message", "") or "")
    assert "無法連線" not in blob
