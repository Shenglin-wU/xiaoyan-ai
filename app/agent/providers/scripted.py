"""ScriptedProvider — deterministic, offline provider for unit/integration tests.

NEVER used as evidence of a real-machine run. Real Claude/OpenAI runs are gated
behind environment variables in tests/real.
"""

from __future__ import annotations

import json
from typing import Any

from app.agent.providers.base import BaseAgentProvider, ProviderResponse


class ScriptedProvider(BaseAgentProvider):
    name = "scripted"
    model = "scripted"

    def __init__(self, steps: list[Any]) -> None:
        self._steps = list(steps)
        self._i = 0
        self.calls: list[list[dict]] = []
        # Which tool definitions each request carried, so a test can see the surface.
        self.schema_names_per_call: list[list[str]] = []

    @property
    def supports_tools(self) -> bool:
        return True

    def build_initial_messages(self, system: str, user: str, history=None) -> list[dict]:
        msgs = [{"role": "system", "content": system}]
        for h in (history or []):
            if h.get("role") in ("user", "assistant") and h.get("content"):
                msgs.append({"role": h["role"], "content": h["content"]})
        msgs.append({"role": "user", "content": user})
        return msgs

    def generate(self, messages: list[dict], tools: list[dict],
                 on_delta=None, on_activity=None) -> ProviderResponse:
        self.calls.append([dict(m) for m in messages])
        self.schema_names_per_call.append([str((t or {}).get("name") or "") for t in (tools or [])])
        if self._i >= len(self._steps):
            return ProviderResponse(text="(done)")
        step = self._steps[self._i]
        self._i += 1
        if isinstance(step, ProviderResponse):
            return step
        if callable(step):
            return step(messages)
        return ProviderResponse(text=str(step))

    def append_assistant(self, messages: list[dict], resp: ProviderResponse) -> None:
        msg: dict[str, Any] = {"role": "assistant", "content": resp.text or ""}
        if resp.tool_calls:
            msg["tool_calls"] = [
                {"id": tc.id or f"call_{i}", "type": "function",
                 "function": {"name": tc.name, "arguments": json.dumps(tc.arguments, ensure_ascii=False)}}
                for i, tc in enumerate(resp.tool_calls)
            ]
        messages.append(msg)

    def append_tool_results(self, messages: list[dict], outcomes: list[dict]) -> None:
        for o in outcomes:
            messages.append({"role": "tool", "tool_call_id": o.get("call_id") or "call_0",
                             "content": o.get("content", "")})
