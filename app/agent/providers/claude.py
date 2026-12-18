"""Anthropic Messages API adapter for the neutral Xiaoyan agent loop."""

from __future__ import annotations

import json
from typing import Optional

from app.agent import model_router
from app.agent.providers.base import (
    STREAM_INCOMPLETE,
    BaseAgentProvider,
    ProviderResponse,
    ToolCall,
    stream_error,
    to_claude_tools,
    usable_history,
)


class ClaudeAgentProvider(BaseAgentProvider):
    name = "claude"
    URL = "https://api.anthropic.com/v1/messages"
    TIMEOUT = 30.0
    # Sonnet 5 and Opus 5 think by default, and the thinking is billed against this
    # budget; 8192 left a long document body little room after the reasoning.
    MAX_TOKENS = 16000

    def __init__(self, api_key: str, model: Optional[str] = None) -> None:
        self._key = api_key
        self.model = model or model_router.default_model("claude")
        self._system = ""

    def build_initial_messages(self, system: str, user: str, history=None) -> list[dict]:
        self._system = system or ""
        messages: list[dict] = usable_history(history)
        messages.append({"role": "user", "content": user})
        return messages

    def generate(self, messages: list[dict], tools: list[dict], on_delta=None,
                 on_activity=None) -> ProviderResponse:
        from app.agent.providers import retry
        from app.providers import http_client_factory

        body: dict = {
            "model": self.model,
            "max_tokens": self.MAX_TOKENS,
            "system": self._system or "You are a universal computer-operation assistant.",
            "messages": messages,
        }
        converted = to_claude_tools(tools)
        if converted:
            body["tools"] = converted
            if self.tool_calls_forbidden():
                # A wrap-up over a history that holds tool_use/tool_result blocks must
                # still declare the tools (Anthropic rejects the request otherwise);
                # tool_choice none makes the model answer in words.
                body["tool_choice"] = {"type": "none"}
        body["stream"] = True

        started = {"value": False}

        def call() -> ProviderResponse:
            started["value"] = False
            if self.request_cancelled():
                # The turn this request belonged to is already over: never send it.
                raise TimeoutError("provider request cancelled")
            text_parts: list[str] = []
            blocks: dict[int, dict] = {}
            stop_reason = ""
            usage: dict = {}
            with http_client_factory.make_httpx_client(
                    timeout=self.request_timeout_s(self.TIMEOUT)) as client:
                with client.stream(
                    "POST",
                    self.URL,
                    json=body,
                    headers={
                        "x-api-key": self._key,
                        "anthropic-version": "2023-06-01",
                        "Content-Type": "application/json",
                    },
                ) as response:
                    response.raise_for_status()
                    for line in response.iter_lines():
                        if self.request_cancelled():
                            raise TimeoutError("provider request cancelled")
                        if not line or not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if not payload or payload == "[DONE]":
                            continue
                        event = json.loads(payload)
                        event_type = event.get("type")
                        if event_type == "error":
                            # An HTTP-200 stream can still fail (overloaded_error,
                            # rate_limit_error, api_error). What streamed so far is
                            # not an answer; say what happened instead.
                            raise stream_error("claude", event.get("error") or event)
                        if event_type == "message_start":
                            usage.update((event.get("message") or {}).get("usage") or {})
                        elif event_type == "content_block_start":
                            index = int(event.get("index") or 0)
                            block = dict(event.get("content_block") or {})
                            if block.get("type") == "tool_use":
                                block["_json"] = ""
                            elif block.get("type") == "thinking":
                                block.setdefault("thinking", "")
                                block.setdefault("signature", "")
                            blocks[index] = block
                        elif event_type == "content_block_delta":
                            index = int(event.get("index") or 0)
                            delta = event.get("delta") or {}
                            if delta.get("type") == "text_delta":
                                piece = str(delta.get("text") or "")
                                if piece:
                                    started["value"] = True
                                    text_parts.append(piece)
                                    block = blocks.setdefault(index, {"type": "text", "text": ""})
                                    block["text"] = str(block.get("text") or "") + piece
                                    if on_delta is not None:
                                        on_delta(piece)
                                    if on_activity is not None:
                                        on_activity()
                            elif delta.get("type") == "input_json_delta":
                                started["value"] = True
                                # A long tool argument streams here and produces no
                                # text, so without this the stall timeout would kill a
                                # provider that is busy writing a document body.
                                if on_activity is not None:
                                    on_activity()
                                block = blocks.setdefault(index, {"type": "tool_use"})
                                block["_json"] = str(block.get("_json") or "") + str(
                                    delta.get("partial_json") or "")
                            elif delta.get("type") in {"thinking_delta", "signature_delta"}:
                                # Sonnet 5 / Opus 5 think by default. Thinking writes no
                                # text, so it must still count as activity, and the block
                                # is kept whole so it can be sent back unchanged.
                                if on_activity is not None:
                                    on_activity()
                                block = blocks.setdefault(
                                    index, {"type": "thinking", "thinking": "", "signature": ""})
                                if delta.get("type") == "thinking_delta":
                                    block["thinking"] = str(block.get("thinking") or "") + str(
                                        delta.get("thinking") or "")
                                else:
                                    block["signature"] = str(block.get("signature") or "") + str(
                                        delta.get("signature") or "")
                        elif event_type == "message_delta":
                            stop_reason = str((event.get("delta") or {}).get("stop_reason") or "")
                            usage.update(event.get("usage") or {})

            raw_blocks: list[dict] = []
            calls: list[ToolCall] = []
            for index in sorted(blocks):
                block = blocks[index]
                if block.get("type") == "text":
                    raw_blocks.append({"type": "text", "text": block.get("text") or ""})
                elif block.get("type") == "thinking":
                    # Dropping a thinking block from the tool-loop continuation can be
                    # rejected by the API (ordering / signature checks); pass it back as is.
                    raw_blocks.append({"type": "thinking",
                                       "thinking": block.get("thinking") or "",
                                       "signature": block.get("signature") or ""})
                elif block.get("type") == "redacted_thinking":
                    raw_blocks.append({"type": "redacted_thinking",
                                       "data": block.get("data") or ""})
                elif block.get("type") == "tool_use":
                    raw_json = str(block.pop("_json", "") or "")
                    invalid = False
                    try:
                        tool_input = json.loads(raw_json) if raw_json else (block.get("input") or {})
                    except (TypeError, ValueError):
                        # Cut off mid-argument (max_tokens) - the call is marked so
                        # the loop never runs it with {} in place of real arguments.
                        tool_input, invalid = {}, True
                    if not isinstance(tool_input, dict):
                        tool_input, invalid = {}, True
                    raw = {"type": "tool_use", "id": block.get("id", ""),
                           "name": block.get("name", ""), "input": tool_input}
                    raw_blocks.append(raw)
                    calls.append(ToolCall(raw["name"], tool_input, raw["id"],
                                          arguments_invalid=invalid))
            # No stop_reason means the stream ended before Claude finished the
            # message: a dropped connection, not a finished answer.
            return ProviderResponse(text="".join(text_parts), tool_calls=calls,
                                    raw=raw_blocks, stop_reason=stop_reason or STREAM_INCOMPLETE,
                                    usage=usage)

        # A streamed request is never replayed once anything has streamed: even a small
        # text/tool fragment could otherwise be emitted twice. Before that, a rate limit,
        # 「overloaded」 or a dropped connection is retried under the one policy
        # (providers/retry.py) - it used to fail the round outright. Provider fallback is
        # owned by the router and is allowed only before a tool executes.
        return retry.run(call, provider=self, started=lambda: started["value"],
                         on_activity=on_activity)

    def append_assistant(self, messages: list[dict], resp: ProviderResponse) -> None:
        blocks = [dict(b) for b in (resp.raw or []) if isinstance(b, dict)]
        if not blocks:
            if resp.text:
                blocks.append({"type": "text", "text": resp.text})
            blocks.extend({"type": "tool_use", "id": call.id, "name": call.name,
                           "input": call.arguments} for call in resp.tool_calls)
        # The API rejects an empty text block, and an assistant turn with nothing
        # to say (no text, no tool call) is not appended at all.
        blocks = [b for b in blocks
                  if not (b.get("type") == "text" and not str(b.get("text") or "").strip())]
        if not any(b.get("type") in ("text", "tool_use") for b in blocks):
            return
        messages.append({"role": "assistant", "content": blocks})

    def append_tool_results(self, messages: list[dict], outcomes: list[dict]) -> None:
        messages.append({
            "role": "user",
            "content": [{
                "type": "tool_result",
                "tool_use_id": outcome.get("call_id") or "",
                "content": outcome.get("content", ""),
                "is_error": not bool(outcome.get("success")),
            } for outcome in outcomes],
        })
