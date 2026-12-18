"""OpenAI Chat Completions adapter for the neutral Xiaoyan agent loop."""

from __future__ import annotations

import json
from typing import Optional

from app.agent import model_facts, model_router
from app.agent.providers.base import (
    STREAM_INCOMPLETE,
    BaseAgentProvider,
    ProviderResponse,
    ToolCall,
    stream_error,
    to_openai_tools,
    usable_history,
)


class _ToolsNeedReasoningOff(RuntimeError):
    """The provider refused tools because reasoning is on; it names the fix."""


_NO_CREDIT_CODES = {"insufficient_quota", "billing_not_active", "billing_hard_limit_reached"}


def _error_field(detail: str, field: str):
    """One field of the error object in a refusal's body ({"error": {field: …}}), or None."""
    try:
        err = json.loads(detail).get("error")
    except (ValueError, AttributeError):
        return None
    return err.get(field) if isinstance(err, dict) else None


def _names_reasoning_effort(detail: str) -> bool:
    """Does this 400 name `reasoning_effort` as the parameter at fault? Read from the
    error's own `param` field ({"error": {"param": "reasoning_effort", …}}); the words of
    the message only when the body names no parameter."""
    param = _error_field(detail, "param")
    if param is not None:
        return "reasoning_effort" in str(param)
    return "reasoning_effort" in (detail or "")


class OpenAIAgentProvider(BaseAgentProvider):
    name = "openai"
    URL = "https://api.openai.com/v1/chat/completions"
    TIMEOUT = 30.0

    def __init__(self, api_key: str, model: Optional[str] = None) -> None:
        self._key = api_key
        self.model = model or model_router.default_model("openai")

    def build_initial_messages(self, system: str, user: str, history=None) -> list[dict]:
        messages: list[dict] = [{"role": "system", "content": system or ""}]
        messages.extend(usable_history(history))
        messages.append({"role": "user", "content": user})
        return messages

    def generate(self, messages: list[dict], tools: list[dict], on_delta=None,
                 on_activity=None) -> ProviderResponse:
        from app.agent.providers import retry
        from app.providers import http_client_factory

        body: dict = {"model": self.model, "messages": messages}
        converted = to_openai_tools(tools)
        if converted:
            # A wrap-up keeps the tools declared (the history holds tool calls) but
            # tells the model to answer in words.
            body.update(tools=converted,
                        tool_choice="none" if self.tool_calls_forbidden() else "auto")
        body["stream"] = True
        body["stream_options"] = {"include_usage": True}
        if converted and model_facts.known(self.name, self.model, model_facts.TOOLS_NEED_REASONING_OFF):
            body["reasoning_effort"] = "none"       # learned from this model's own refusal

        started = {"value": False}     # has THIS attempt streamed anything (then never re-sent)

        def call() -> ProviderResponse:
            started["value"] = False
            if self.request_cancelled():
                # The turn this request belonged to is already over: never send it.
                raise TimeoutError("provider request cancelled")
            text_parts: list[str] = []
            streamed_calls: dict = {}
            last_key = None
            finish_reason = ""
            usage: dict = {}
            with http_client_factory.make_httpx_client(
                    timeout=self.request_timeout_s(self.TIMEOUT)) as client:
                with client.stream(
                    "POST",
                    self.URL,
                    json=body,
                    headers={
                        "Authorization": f"Bearer {self._key}",
                        "Content-Type": "application/json",
                    },
                ) as response:
                    try:
                        response.raise_for_status()
                    except Exception as exc:  # noqa: BLE001 - re-raised below unless it is the one we handle
                        # Only the ERROR path reads the body. A streamed error otherwise surfaces
                        # as a bare 400 Bad Request, which is how this refusal went unexplained
                        # until someone reproduced it by hand. The success path is untouched: it
                        # is still just raise_for_status then iter_lines, the contract it had.
                        status = getattr(getattr(exc, "response", None), "status_code", None)
                        try:
                            detail = response.read().decode("utf-8", "replace")
                        except Exception:  # noqa: BLE001 - the original error still stands
                            detail = ""
                        if (status == 400 and _names_reasoning_effort(detail)
                                and body.get("tools") and "reasoning_effort" not in body):
                            raise _ToolsNeedReasoningOff(detail) from exc
                        if status == 429 and _error_field(detail, "code") in _NO_CREDIT_CODES:
                            # No credit on the account is a 429 here, and no wait brings it
                            # back: said once, not asked three times.
                            exc.kind = retry.REFUSED
                        raise
                    for line in response.iter_lines():
                        if self.request_cancelled():
                            raise TimeoutError("provider request cancelled")
                        if not line or not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if not payload or payload == "[DONE]":
                            continue
                        chunk = json.loads(payload)
                        if chunk.get("error"):
                            # An error inside an HTTP-200 stream (OpenRouter relays the
                            # upstream's 429/5xx this way). Not an answer - say what it was.
                            raise stream_error(self.name, chunk.get("error"))
                        if chunk.get("usage"):
                            usage.update(chunk.get("usage") or {})
                        choice = (chunk.get("choices") or [{}])[0]
                        finish_reason = str(choice.get("finish_reason") or finish_reason)
                        delta = choice.get("delta") or {}
                        piece = str(delta.get("content") or "")
                        if piece:
                            started["value"] = True
                            text_parts.append(piece)
                            if on_delta is not None:
                                on_delta(piece)
                        for item in delta.get("tool_calls") or []:
                            started["value"] = True
                            # Parallel calls are told apart by `index`. Some compatible
                            # backends omit it; then the call id identifies a new call,
                            # and a fragment with neither continues the latest one.
                            if item.get("index") is not None:
                                key = ("index", int(item.get("index") or 0))
                            elif item.get("id"):
                                key = ("id", str(item["id"]))
                            else:
                                key = last_key or ("index", 0)
                            last_key = key
                            acc = streamed_calls.setdefault(
                                key, {"id": "", "name": "", "arguments": ""})
                            if item.get("id"):
                                acc["id"] = item["id"]
                            function = item.get("function") or {}
                            if function.get("name"):
                                acc["name"] += str(function["name"])
                            if function.get("arguments"):
                                acc["arguments"] += str(function["arguments"])

            calls: list[ToolCall] = []
            raw_calls: list[dict] = []
            for item in streamed_calls.values():   # insertion order = stream order
                invalid = False
                try:
                    arguments = json.loads(item["arguments"]) if item["arguments"] else {}
                except (TypeError, ValueError):
                    arguments, invalid = {}, True
                if not isinstance(arguments, dict):
                    arguments, invalid = {}, True
                calls.append(ToolCall(item["name"], arguments, item["id"],
                                      arguments_invalid=invalid))
                # History carries arguments that parse: an invalid JSON string sent
                # back is rejected on the next request.
                raw_calls.append({"id": item["id"], "type": "function",
                                  "function": {"name": item["name"],
                                               "arguments": "{}" if invalid
                                               else (item["arguments"] or "{}")}})
            text = "".join(text_parts)
            message: dict = {"role": "assistant", "content": text or None}
            if raw_calls:
                message["tool_calls"] = raw_calls
            # No finish_reason: the stream stopped before the model finished.
            return ProviderResponse(text=text, tool_calls=calls, raw=message,
                                    stop_reason=finish_reason or STREAM_INCOMPLETE,
                                    usage=usage)

        # A stream is never replayed once anything has streamed. Before that, a rate
        # limit, an overloaded server or a dropped connection is retried under the one
        # policy (providers/retry.py); it used to fail the round outright. The router may
        # switch provider only when no tool has executed, preserving task identity
        # without duplicate actions.
        def send() -> ProviderResponse:
            return retry.run(call, provider=self, started=lambda: started["value"],
                             on_activity=on_activity)

        try:
            return send()
        except _ToolsNeedReasoningOff:
            # Measured: gpt-5.6-luna rejects any request that offers function tools on
            # /v1/chat/completions unless reasoning_effort is explicitly 'none' -- even
            # a request that never set it. So every tool turn on that tier failed. The
            # provider says exactly what it wants; send it once. Nothing ran on the
            # refused attempt, so this is not a replay. No model id is named here:
            # the provider's own answer decides, which keeps model ids in model_router.
            # And it is REMEMBERED for this model (model_facts): the body is built anew
            # every round, so every tool round paid the refused request first.
            body["reasoning_effort"] = "none"
            answer = send()
            # Kept only now that the request went through this way.
            model_facts.learn(self.name, self.model, model_facts.TOOLS_NEED_REASONING_OFF)
            return answer

    def append_assistant(self, messages: list[dict], resp: ProviderResponse) -> None:
        message = resp.raw if isinstance(resp.raw, dict) else None
        if message is None:
            message = {"role": "assistant", "content": resp.text or None}
            if resp.tool_calls:
                message["tool_calls"] = [
                    {"id": call.id, "type": "function",
                     "function": {"name": call.name,
                                  "arguments": json.dumps(call.arguments, ensure_ascii=False)}}
                    for call in resp.tool_calls]
        # An assistant message with no content and no tool_calls is rejected; an
        # empty model turn is simply not part of the history.
        if not str(message.get("content") or "").strip() and not message.get("tool_calls"):
            return
        messages.append(message)

    def append_tool_results(self, messages: list[dict], outcomes: list[dict]) -> None:
        for outcome in outcomes:
            messages.append({
                "role": "tool",
                "tool_call_id": outcome.get("call_id") or "call_0",
                "content": outcome.get("content", ""),
            })
