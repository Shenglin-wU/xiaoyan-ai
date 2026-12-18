"""Router must never crash on a provider/network exception (e.g. TLS failure
from the LLM SDK) — it returns an honest failed envelope instead."""

from app.agent import router
from app.agent.providers.base import BaseAgentProvider


class _BoomProvider(BaseAgentProvider):
    name = "claude"
    model = "test"

    @property
    def supports_tools(self) -> bool:
        return True

    def build_initial_messages(self, system, user, history=None):
        return [{"role": "user", "content": user}]

    def generate(self, messages, tools, on_delta=None, on_activity=None):
        raise ConnectionError("SSL: CERTIFICATE_VERIFY_FAILED")

    def append_assistant(self, messages, resp):
        pass

    def append_tool_results(self, messages, outcomes):
        pass


def test_handle_chat_survives_provider_exception(monkeypatch):
    monkeypatch.setattr(router, "select_provider", lambda: (_BoomProvider(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)  # exercise the loop path
    res = router.handle_chat("幫我分析這段文字的情緒")  # must NOT raise
    # §三: a provider blow-up no longer dead-ends; it degrades gracefully and never
    # fakes a completion or leaks a stack trace.
    assert res["status"] != "已完成"
    assert res.get("display_text") and "Traceback" not in res["display_text"]
    assert "無法連線" not in res["display_text"] or res["meta"].get("reason", "").startswith("ai_offline")


def test_stream_survives_provider_exception(monkeypatch):
    import json
    monkeypatch.setattr(router, "select_provider", lambda: (_BoomProvider(), ""))
    monkeypatch.setattr(router, "_ai_brain_reachable", lambda: True)
    frames = list(router.handle_chat_stream("幫我分析這段文字的情緒"))
    events = [json.loads(f[6:].strip()) for f in frames]
    assert events[-1]["event"] == "result"
    assert events[-1]["result"]["status"] != "已完成"
    assert "Traceback" not in (events[-1]["result"].get("display_text") or "")
