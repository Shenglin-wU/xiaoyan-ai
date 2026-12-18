"""Is a response schema one Gemini will accept? Checked here, before anything is sent (M10-J repair).

The one approved M10-J request (2026-11-27) went out with the product's plan schema and came
back HTTP 400 before the model read a word:

    * GenerateContentRequest.generation_config.response_schema.properties[steps].items
      .properties[location].enum[2]: cannot be empty

An empty string had been used as an enum value for 「not applicable」. Nothing on this computer
looked at the schema the way Google does: the rehearsal's stand-in server took any schema, and
`countTokens` would not have helped either - it does not validate a response schema.

This module reads the EXACT `generationConfig.responseSchema` that would be sent against the
rules of Gemini's Schema object (the OpenAPI subset in the API reference):

  - only the Schema object's own fields (an unknown field is refused as an unknown name);
  - `type` one of string / number / integer / boolean / array / object / null (any case);
  - `enum` a non-empty list of non-empty, distinct strings, only on a string;
  - an object has non-empty `properties`; every `required` name is one of them;
  - `propertyOrdering` names only properties; an array has `items`;
  - `minItems <= maxItems`, `minLength <= maxLength`, `minimum <= maximum`, counts are >= 0;
  - `anyOf` a non-empty list of schemas; `nullable` a boolean.

Problems are written with the path Google itself uses (`properties[steps].items.properties[...]`),
so a recorded refusal can be compared with this check word for word. A schema with any problem
is never sent: the reasoning engine refuses the request locally, and the Gemini provider raises
before opening a connection.
"""

from __future__ import annotations

from typing import Any

PREFIX = "GenerateContentRequest.generation_config.response_schema"
TYPES = frozenset({"string", "number", "integer", "boolean", "array", "object", "null"})
FIELDS = frozenset({"type", "format", "title", "description", "nullable", "enum", "maxItems", "minItems",
                    "properties", "required", "propertyOrdering", "items", "anyOf", "minimum", "maximum",
                    "minLength", "maxLength", "pattern", "example", "default", "minProperties", "maxProperties"})
_COUNTS = ("maxItems", "minItems", "minLength", "maxLength", "minProperties", "maxProperties")


class ResponseSchemaInvalid(ValueError):
    """A response schema Gemini would refuse. Raised before any request is sent."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems[:5]))
        self.problems = list(problems)


def _type_of(node: dict) -> str:
    t = node.get("type")
    return str(t).lower() if isinstance(t, str) else ""


def _walk(node: Any, path: str, out: list[str]) -> None:
    if not isinstance(node, dict):
        out.append(f"{path}: must be a schema object")
        return
    for k in node:
        if k not in FIELDS:
            out.append(f"{path}: unknown field \"{k}\"")
    t = node.get("type")
    if "type" in node and (not isinstance(t, str) or t.lower() not in TYPES):
        out.append(f"{path}.type: not a schema type: {t!r}")
    tt = _type_of(node)
    if "nullable" in node and not isinstance(node["nullable"], bool):
        out.append(f"{path}.nullable: must be a boolean")
    for k in _COUNTS:
        if k in node and (isinstance(node[k], bool) or not isinstance(node[k], int) or node[k] < 0):
            out.append(f"{path}.{k}: must be a whole number, 0 or more")
    for lo, hi in (("minItems", "maxItems"), ("minLength", "maxLength"), ("minimum", "maximum"),
                   ("minProperties", "maxProperties")):
        a, b = node.get(lo), node.get(hi)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and a > b:
            out.append(f"{path}.{lo}: larger than {hi}")
    if "enum" in node:
        e = node["enum"]
        if tt != "string":
            out.append(f"{path}.enum: only allowed on a string")
        if not isinstance(e, list) or not e:
            out.append(f"{path}.enum: must be a non-empty list")
        else:
            seen: set = set()
            for i, v in enumerate(e):
                if not isinstance(v, str):
                    out.append(f"{path}.enum[{i}]: must be a string")
                elif not v:
                    out.append(f"{path}.enum[{i}]: cannot be empty")
                elif v in seen:
                    out.append(f"{path}.enum[{i}]: duplicate value {v!r}")
                seen.add(v)
    props = node.get("properties")
    if "properties" in node and not isinstance(props, dict):
        out.append(f"{path}.properties: must be an object")
        props = None
    if tt == "object" and not props:
        out.append(f"{path}.properties: should be non-empty for OBJECT type")
    if props:
        if tt and tt != "object":
            out.append(f"{path}.properties: only allowed on an object")
        for name, sub in props.items():
            if not str(name):
                out.append(f"{path}.properties: a property name cannot be empty")
            _walk(sub, f"{path}.properties[{name}]", out)
    req = node.get("required")
    if "required" in node:
        if not isinstance(req, list) or not all(isinstance(x, str) and x for x in req):
            out.append(f"{path}.required: must be a list of property names")
        else:
            for i, r in enumerate(req):
                if r not in (props or {}):
                    out.append(f"{path}.required[{i}]: property is not defined: {r}")
            if len(set(req)) != len(req):
                out.append(f"{path}.required: a name is listed twice")
    order = node.get("propertyOrdering")
    if "propertyOrdering" in node:
        if not isinstance(order, list):
            out.append(f"{path}.propertyOrdering: must be a list")
        else:
            for i, r in enumerate(order):
                if r not in (props or {}):
                    out.append(f"{path}.propertyOrdering[{i}]: property is not defined: {r}")
    if tt == "array" and "items" not in node:
        out.append(f"{path}.items: missing field")
    if "items" in node:
        if tt and tt != "array":
            out.append(f"{path}.items: only allowed on an array")
        _walk(node["items"], f"{path}.items", out)
    if "anyOf" in node:
        alts = node["anyOf"]
        if not isinstance(alts, list) or not alts:
            out.append(f"{path}.anyOf: must be a non-empty list")
        else:
            for i, sub in enumerate(alts):
                _walk(sub, f"{path}.anyOf[{i}]", out)
    if "type" not in node and "anyOf" not in node:
        out.append(f"{path}.type: missing field")


def problems(schema: Any) -> list[str]:
    """Every reason Gemini would refuse this response schema, each with Google's own path
    (`GenerateContentRequest.generation_config.response_schema...`). Empty = acceptable."""
    out: list[str] = []
    _walk(schema, PREFIX, out)
    return out


def problems_in_body(body: dict) -> list[str]:
    """The response schema of an exact request body, as it would leave this computer."""
    cfg = (body or {}).get("generationConfig") or {}
    if "responseSchema" not in cfg:
        return []
    out = problems(cfg["responseSchema"])
    if cfg.get("responseMimeType") != "application/json":
        out.append("GenerateContentRequest.generation_config.response_mime_type: a response schema needs "
                   "application/json")
    return out


def check(schema: Any) -> None:
    """Raise ResponseSchemaInvalid when Gemini would refuse this schema."""
    found = problems(schema)
    if found:
        raise ResponseSchemaInvalid(found)
