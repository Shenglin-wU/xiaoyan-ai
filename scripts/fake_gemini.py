"""A local stand-in for Gemini's generateContent that refuses what Google refuses (M10-J repair).

The M10-J rehearsal's stand-in accepted any request body, so the plan schema's empty enum value
passed the rehearsal and was refused by Google on the one real request (HTTP 400,
`...properties[location].enum[2]: cannot be empty`). This stand-in reads the request body the
way Google's front end does BEFORE a model sees it, and answers with Google's own error shape:

  - generationConfig.responseSchema: an empty enum value, an enum on a non-string, an object
    with no properties, a `required` name that is not a property, an array with no `items`, a
    field the Schema object does not have - each refused with HTTP 400 INVALID_ARGUMENT and the
    message path Google uses;
  - a response schema without responseMimeType application/json is refused;
  - generationConfig.thinkingConfig.thinkingBudget on a model this stand-in is told refuses it.

It is written APART from the product's own check (app/agent/providers/gemini_schema.py) on
purpose: a rehearsal that used the product's check to judge the product would prove nothing.
Only the rules below are Google's as observed or documented; anything else is answered as a
success. No network is involved: `handler` is an httpx.MockTransport handler.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Optional

_PATH = "GenerateContentRequest.generation_config.response_schema"
_KNOWN = {"type", "format", "title", "description", "nullable", "enum", "maxItems", "minItems", "properties",
          "required", "propertyOrdering", "items", "anyOf", "minimum", "maximum", "minLength", "maxLength",
          "pattern", "example", "default", "minProperties", "maxProperties"}


def _refusals(node: Any, path: str, out: list[str]) -> None:
    if not isinstance(node, dict):
        out.append(f"{path}: invalid value")
        return
    for k in node:
        if k not in _KNOWN:
            out.append(f'{path}: unknown name "{k}"')
    kind = str(node.get("type") or "").upper()
    enum = node.get("enum")
    if enum is not None:
        if kind != "STRING":
            out.append(f"{path}.enum: only allowed for STRING type")
        for i, v in enumerate(enum if isinstance(enum, list) else []):
            if v == "":
                out.append(f"{path}.enum[{i}]: cannot be empty")
    props = node.get("properties")
    if kind == "OBJECT" and not props:
        out.append(f"{path}.properties: should be non-empty for OBJECT type")
    for name, sub in (props or {}).items():
        _refusals(sub, f"{path}.properties[{name}]", out)
    for i, r in enumerate(node.get("required") or []):
        if r not in (props or {}):
            out.append(f"{path}.required[{i}]: property is not defined")
    if kind == "ARRAY":
        if "items" not in node:
            out.append(f"{path}.items: missing field")
        else:
            _refusals(node["items"], f"{path}.items", out)


def refusal(body: dict, *, refuses_thinking_budget: bool = False) -> Optional[dict]:
    """Google's error object for this request body, or None when it would be accepted."""
    cfg = (body or {}).get("generationConfig") or {}
    found: list[str] = []
    if "responseSchema" in cfg:
        _refusals(cfg["responseSchema"], _PATH, found)
        if cfg.get("responseMimeType") != "application/json":
            found.append("GenerateContentRequest.generation_config.response_mime_type: response_schema requires "
                         "application/json")
    if refuses_thinking_budget and "thinkingBudget" in (cfg.get("thinkingConfig") or {}):
        return {"code": 400, "status": "INVALID_ARGUMENT", "message": "Thinking budget is not supported for this model."}
    if not found:
        return None
    return {"code": 400, "status": "INVALID_ARGUMENT", "message": "".join(f"* {m}\n" for m in found)}


def handler(answer: Callable[[dict], str], *, refuses_thinking_budget: bool = False, seen: Optional[list] = None):
    """An httpx.MockTransport handler. `answer(body)` gives the model's text for an accepted
    request; every request is appended to `seen` (body + whether it was refused)."""
    import httpx

    def handle(request: "httpx.Request") -> "httpx.Response":
        body = json.loads(request.content or b"{}")
        err = refusal(body, refuses_thinking_budget=refuses_thinking_budget)
        if seen is not None:
            seen.append({"body": body, "refused": err})
        if err is not None:
            return httpx.Response(400, json={"error": err})
        chunk = {"candidates": [{"content": {"parts": [{"text": answer(body)}]}, "finishReason": "STOP"}],
                 "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 20}}
        return httpx.Response(200, text="data: " + json.dumps(chunk) + "\n\n", headers={"content-type": "text/event-stream"})
    return handle
