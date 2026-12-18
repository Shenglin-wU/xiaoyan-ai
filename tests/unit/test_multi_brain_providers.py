"""Offline contracts for OpenAI and Claude brain adapters."""

from __future__ import annotations

import json

from app.agent.providers.claude import ClaudeAgentProvider
from app.agent.providers.openai_compat import OpenAIAgentProvider


class _Response:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_lines(self):
        for event in self._data:
            yield "data: " + json.dumps(event, ensure_ascii=False)
        yield "data: [DONE]"


class _Client:
    def __init__(self, response, capture):
        self.response = response
        self.capture = capture

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, **kwargs):
        self.capture.update(url=url, **kwargs)
        return _Response(self.response)

    def stream(self, method, url, **kwargs):
        self.capture.update(method=method, url=url, **kwargs)
        return _Response(self.response)


def test_openai_tool_call_round_trip(monkeypatch):
    capture = {}
    data = [
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call-1",
          "function": {"name": "weather", "arguments": '{"city":'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0,
          "function": {"arguments": '"楊梅"}'}}]}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"total_tokens": 12}},
    ]
    monkeypatch.setattr("app.providers.http_client_factory.make_httpx_client",
                        lambda **kwargs: _Client(data, capture))
    provider = OpenAIAgentProvider("secret")
    messages = provider.build_initial_messages("system", "查天氣")
    response = provider.generate(messages, [{
        "name": "weather", "description": "查天氣",
        "parameters_schema": {"type": "object", "properties": {"city": {"type": "string"}}},
    }])
    assert response.tool_calls[0].arguments == {"city": "楊梅"}
    assert capture["headers"]["Authorization"] == "Bearer secret"
    provider.append_assistant(messages, response)
    provider.append_tool_results(messages, [{"call_id": "call-1", "content": "晴", "success": True}])
    assert messages[-1] == {"role": "tool", "tool_call_id": "call-1", "content": "晴"}


def test_claude_tool_call_round_trip(monkeypatch):
    capture = {}
    data = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 3}}},
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "tool_use", "id": "tool-1", "name": "open_app"}},
        {"type": "content_block_delta", "index": 0,
         "delta": {"type": "input_json_delta", "partial_json": '{"name":'}},
        {"type": "content_block_delta", "index": 0,
         "delta": {"type": "input_json_delta", "partial_json": '"LINE"}'}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"},
         "usage": {"output_tokens": 4}},
    ]
    monkeypatch.setattr("app.providers.http_client_factory.make_httpx_client",
                        lambda **kwargs: _Client(data, capture))
    provider = ClaudeAgentProvider("secret")
    messages = provider.build_initial_messages("system", "開 LINE")
    response = provider.generate(messages, [{
        "name": "open_app", "description": "開程式",
        "parameters_schema": {"type": "object", "properties": {"name": {"type": "string"}}},
    }])
    assert response.tool_calls[0].arguments == {"name": "LINE"}
    assert capture["headers"]["x-api-key"] == "secret"
    provider.append_assistant(messages, response)
    provider.append_tool_results(messages, [{"call_id": "tool-1", "content": "ok", "success": True}])
    assert messages[-1]["content"][0]["type"] == "tool_result"


def test_claude_thinking_block_is_sent_back_unchanged(monkeypatch):
    # Sonnet 5 / Opus 5 think by default. The tool-loop continuation used to keep only
    # text and tool_use blocks; dropping a thinking block can be rejected by the API.
    data = [
        {"type": "message_start", "message": {"usage": {}}},
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "thinking", "thinking": ""}},
        {"type": "content_block_delta", "index": 0,
         "delta": {"type": "thinking_delta", "thinking": "先開程式"}},
        {"type": "content_block_delta", "index": 0,
         "delta": {"type": "signature_delta", "signature": "sig-abc"}},
        {"type": "content_block_start", "index": 1,
         "content_block": {"type": "redacted_thinking", "data": "blob"}},
        {"type": "content_block_start", "index": 2,
         "content_block": {"type": "tool_use", "id": "tool-1", "name": "open_app"}},
        {"type": "content_block_delta", "index": 2,
         "delta": {"type": "input_json_delta", "partial_json": '{"name":"LINE"}'}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
    ]
    monkeypatch.setattr("app.providers.http_client_factory.make_httpx_client",
                        lambda **kwargs: _Client(data, {}))
    beats = []
    provider = ClaudeAgentProvider("secret")
    messages = provider.build_initial_messages("system", "開 LINE")
    response = provider.generate(messages, [], on_activity=lambda: beats.append(1))
    provider.append_assistant(messages, response)
    assert messages[-1]["content"] == [
        {"type": "thinking", "thinking": "先開程式", "signature": "sig-abc"},
        {"type": "redacted_thinking", "data": "blob"},
        {"type": "tool_use", "id": "tool-1", "name": "open_app", "input": {"name": "LINE"}},
    ]
    assert response.text == ""
    # Thinking produced no text but still counts as activity for the stall timer.
    assert len(beats) >= 3


def test_stt_hint_names_everyday_taiwan_terms_and_cities():
    # The product list alone filled the cap: 「繳健保費」 came back 「繳交保費」 and the
    # city names were never sent.
    from app.voice import voice_lexicon

    snippet = voice_lexicon.stt_entity_prompt_snippet()
    for word in ("健保費", "統一編號", "電子發票", "台北市", "高雄市", "YouTube"):
        assert word in snippet
    assert len(snippet.split("、")) <= 100
