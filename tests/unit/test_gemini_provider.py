"""Gemini as a full provider: brain (function calling) + eyes (vision) over the same
urllib/TLS path, selectable in settings, with the other providers KEPT as fallbacks."""

from __future__ import annotations

import json
import urllib.error

import pytest

from app.agent.providers import base, gemini, select
from app.agent.providers.gemini import GeminiAgentProvider, to_gemini_tools
from app.browser import vision_observer as vo


def _fake_stream_client(captured, *, status=200, lines=None, body_bytes=b""):
    """A fake make_httpx_client() result that mimics httpx streaming for the Gemini
    provider: `with client.stream(...) as resp:` → resp.status_code / iter_lines / read."""
    class _Resp:
        status_code = status

        def __enter__(self): return self
        def __exit__(self, *a): return False
        def iter_lines(self): return iter(lines or [])
        def read(self): return body_bytes

    class _Client:
        def __enter__(self): return self
        def __exit__(self, *a): return False

        def stream(self, method, url, json=None, headers=None):
            captured["url"] = url
            captured["body"] = json
            captured["headers"] = headers or {}
            return _Resp()

    return _Client()


def _gemini_schema_issues(sch, path="parameters"):
    """Mirror Gemini's rejected shapes: OBJECT w/o properties, ARRAY w/o items."""
    issues = []
    if not isinstance(sch, dict):
        return issues
    t = sch.get("type")
    if t == "object":
        props = sch.get("properties")
        if not props:
            issues.append(f"{path}: OBJECT no properties")
        else:
            for k, v in props.items():
                issues += _gemini_schema_issues(v, f"{path}.{k}")
    if t == "array":
        items = sch.get("items")
        if not items:
            issues.append(f"{path}: ARRAY no items")
        else:
            issues += _gemini_schema_issues(items, f"{path}.items")
    # Gemini accepts only STRING enums, and one non-string enum makes it reject the
    # WHOLE request -- every declaration, every turn that offers tools. An integer
    # enum on desktop_click.clicks did exactly that; this check did not look for it.
    if "enum" in sch and not all(isinstance(v, str) for v in (sch.get("enum") or [])):
        issues.append(f"{path}: NON-STRING ENUM {sch.get('enum')!r}")
    return issues


def test_429_honors_retry_after_then_succeeds(monkeypatch):
    """免費層 per-minute 429 帶「retry in Xs」→ 等一次(尊重秒數)再重試,任務不斷。
    (With another free model available the brain walks there first - see
    test_a_free_key_lasts_the_day; this is the wait when none is left.)"""
    import time as _time

    monkeypatch.setattr("app.agent.providers.gemini._next_free_model", lambda *a, **k: "")

    from app.providers import http_client_factory

    calls = {"n": 0}
    slept = {"s": 0.0}

    def fake_client(timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return _fake_stream_client({}, status=429,
                                       body_bytes=b'{"error":{"message":"Please retry in 3s"}}')
        return _fake_stream_client({}, status=200,
                                   lines=['data: {"candidates":[{"content":{"parts":[{"text":"好"}]}}]}'])

    monkeypatch.setattr(http_client_factory, "make_httpx_client", fake_client)
    monkeypatch.setattr(_time, "sleep", lambda s: slept.__setitem__("s", slept["s"] + s))
    p = GeminiAgentProvider("k", "gemini-3.5-flash")   # already on flash → no flash-fallback branch
    resp = p.generate([{"role": "user", "parts": [{"text": "hi"}]}], [])
    assert calls["n"] == 2                 # retried once
    assert slept["s"] >= 3.0               # waited ~ the server-suggested seconds
    assert "好" in (resp.text or "")


def test_429_ignores_absurd_retry_after(monkeypatch):
    """建議等待過久(> 上限)就不傻等,直接以 429 誠實失敗(讓上層降級)。"""
    import time as _time

    from app.providers import http_client_factory
    import urllib.error

    monkeypatch.setattr(http_client_factory, "make_httpx_client",
                        lambda timeout=None: _fake_stream_client(
                            {}, status=429, body_bytes=b'{"error":{"message":"Please retry in 600s"}}'))
    monkeypatch.setattr(_time, "sleep", lambda s: None)
    p = GeminiAgentProvider("k", "gemini-3.5-flash")
    import pytest as _pytest
    with _pytest.raises(urllib.error.HTTPError):
        p.generate([{"role": "user", "parts": [{"text": "hi"}]}], [])


# ── capability table + selection ─────────────────────────────────────────────
def test_capabilities_and_models():
    caps = base.capabilities("gemini")
    assert caps["tool_use"] is True and caps["vision"] is True and caps["text_generation"] is True
    from app.agent import model_router as m
    assert m.default_model("gemini") and m.select_model("gemini", m.VISION)


def test_brain_providers_are_supported_with_honest_capabilities():
    assert base.tool_use_supported("gemini") and base.capabilities("gemini")["vision"]
    assert base.tool_use_supported("claude") and base.tool_use_supported("openai")
    assert not base.capabilities("claude")["vision"]
    assert not base.capabilities("openai")["vision"]
    from app.api.settings import SUPPORTED_PROVIDERS
    assert set(SUPPORTED_PROVIDERS) == {"gemini", "openai", "claude"}
    import importlib
    for mod in ("app.agent.providers.claude", "app.agent.providers.openai_compat"):
        assert importlib.import_module(mod) is not None


def test_select_provider_builds_gemini_when_chosen(monkeypatch):
    monkeypatch.setattr("app.providers.provider_config.active_provider", lambda: "gemini")
    monkeypatch.setattr("app.providers.provider_config.get_active_key", lambda p=None: "k-gem")
    monkeypatch.setattr("app.providers.provider_config.active_model", lambda p=None: None)
    prov, reason = select.select_provider()
    assert reason == "" and isinstance(prov, GeminiAgentProvider) and prov.name == "gemini"


def test_select_uses_explicit_provider(monkeypatch):
    monkeypatch.setattr("app.providers.provider_config.active_provider", lambda: "openai")
    monkeypatch.setattr("app.providers.provider_config.get_active_key", lambda p=None: "k-gem")
    monkeypatch.setattr("app.providers.provider_config.active_model", lambda p=None: None)
    prov, reason = select.select_provider()
    assert reason == "" and prov.name == "openai"


# ── (a) brain: Gemini function-calling format, via urllib ────────────────────
def test_a_brain_uses_gemini_function_calling(monkeypatch):
    captured = {}

    chunk = {"candidates": [{"content": {"role": "model", "parts": [
        {"functionCall": {"name": "browser_click", "args": {"target": "x"}}}]},
        "finishReason": "STOP"}]}
    monkeypatch.setattr("app.providers.http_client_factory.make_httpx_client",
                        lambda **k: _fake_stream_client(captured, lines=["data: " + json.dumps(chunk)]))
    p = GeminiAgentProvider("k-gem", model="gemini-2.5-pro")
    msgs = p.build_initial_messages("SYS", "做點事")
    resp = p.generate(msgs, [{"name": "browser_click", "description": "d",
                              "parameters_schema": {"type": "object"}}])
    # request used Gemini's STREAMING shape;金鑰走 x-goog-api-key header,絕不在 URL
    assert ":streamGenerateContent?alt=sse" in captured["url"]
    assert "k-gem" not in captured["url"]
    assert captured["headers"].get("x-goog-api-key") == "k-gem"
    assert captured["body"]["tools"][0]["function_declarations"][0]["name"] == "browser_click"
    assert captured["body"]["system_instruction"]["parts"][0]["text"] == "SYS"
    # function call parsed into the neutral ToolCall
    assert resp.has_tool_calls and resp.tool_calls[0].name == "browser_click"
    assert resp.tool_calls[0].arguments == {"target": "x"}


def test_a_tool_results_use_gemini_function_response(monkeypatch):
    p = GeminiAgentProvider("k")
    p._call_names = {"call_0_browser_click": "browser_click"}
    msgs = []
    p.append_tool_results(msgs, [{"call_id": "call_0_browser_click",
                                  "content": '{"success": true}'}])
    part = msgs[0]["parts"][0]["functionResponse"]
    assert part["name"] == "browser_click" and part["response"] == {"success": True}


# ── eyes: Gemini vision via urllib, native inline_data shape ─────────────────
def test_eyes_gemini_vision_via_urllib(monkeypatch):
    monkeypatch.setattr("app.agent.providers.select.get_selected_provider", lambda: "gemini")
    monkeypatch.setattr("app.security.keystore.get_api_key", lambda p: "k-gem")
    captured = {}

    def fake_urlopen(req, *a, **k):
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data.decode("utf-8"))
        captured["headers"] = dict(req.header_items())

        class _R:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self):
                return json.dumps({"candidates": [{"content": {"parts": [
                    {"text": "貼文內容"}]}}]}).encode()
        return _R()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    text = vo._vision_call("B64", "image/png", "讀貼文")
    assert text == "貼文內容"
    # 金鑰走 x-goog-api-key header,絕不在 URL
    assert ":generateContent" in captured["url"] and "k-gem" not in captured["url"]
    hdrs = {k.lower(): v for k, v in captured["headers"].items()}
    assert hdrs.get("x-goog-api-key") == "k-gem"
    # native Gemini image shape (inline_data), NOT OpenAI image_url
    parts = captured["body"]["contents"][0]["parts"]
    assert any("inline_data" in p for p in parts)
    assert vo.available()["provider"] == "gemini" and vo.available()["reason"] == "ok"


# ── schema sanitizer: every registry tool becomes a shape Gemini accepts ─────
def test_sanitizer_makes_all_registry_schemas_gemini_valid():
    import copy

    from app.tools import registry
    registry.ensure_loaded()
    specs = list(registry._REGISTRY.values())
    schemas = [{"name": s.name, "description": s.description,
                "parameters_schema": s.parameters_schema} for s in specs]
    before = copy.deepcopy([s.parameters_schema for s in specs])

    decls = to_gemini_tools(schemas)[0]["function_declarations"]

    # (a) NONE of the converted declarations carry a Gemini-illegal shape.
    bad = {d["name"]: _gemini_schema_issues(d["parameters"])
           for d in decls if d.get("parameters") and _gemini_schema_issues(d["parameters"])}
    assert bad == {}, f"still-illegal after sanitize: {bad}"
    # (b) the conversion did NOT mutate the shared registry schemas (Claude/OpenAI
    #     keep using the originals untouched).
    assert [s.parameters_schema for s in specs] == before


def test_sanitizer_specific_repairs():
    schemas = [
        {"name": "noarg", "parameters_schema": {"type": "object", "properties": {}}},
        {"name": "freeobj", "parameters_schema": {"type": "object", "properties": {
            "groups": {"type": "object", "description": "free map"},
            "values": {"type": "array", "items": {"type": "string"}}}}},
        {"name": "grid", "parameters_schema": {"type": "object", "properties": {
            "rows": {"type": "array", "items": {"type": "array"}},
            "records": {"type": "array", "items": {"type": "object"}}}}},
    ]
    decls = {d["name"]: d for d in to_gemini_tools(schemas)[0]["function_declarations"]}
    # no-arg tool: parameters omitted entirely (valid no-arg function)
    assert "parameters" not in decls["noarg"]
    # free-form object property dropped; the well-typed sibling kept
    props = decls["freeobj"]["parameters"]["properties"]
    assert "groups" not in props and props["values"]["items"] == {"type": "string"}
    # nested array repaired (array<array<string>>); object-item array dropped
    gp = decls["grid"]["parameters"]["properties"]
    assert gp["rows"] == {"type": "array", "items": {"type": "array", "items": {"type": "string"}}}
    assert "records" not in gp


def test_other_providers_get_raw_schema_unchanged():
    # Claude/OpenAI send the registry's parameters_schema verbatim — the sanitizer is
    # gemini-only. A free-form object that gemini drops stays intact for them.
    raw = {"type": "object", "properties": {"groups": {"type": "object"}}}
    schemas = [{"name": "data_analyze", "parameters_schema": raw}]
    to_gemini_tools(schemas)  # gemini path runs
    assert raw == {"type": "object", "properties": {"groups": {"type": "object"}}}  # untouched


# ── brain: a 400 surfaces Gemini's real reason (not a bare "Bad Request") ────
def test_brain_400_surfaces_response_body(monkeypatch):
    calls = {"n": 0}
    body = json.dumps({"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                 "message": "Invalid value at "
                                            "'tools[0].function_declarations[5].parameters'"}}).encode()
    captured = {}

    def factory(**k):
        calls["n"] += 1
        # a non-200 stream: status 400 + the real reason in the body (read() returns it)
        return _fake_stream_client(captured, status=400, body_bytes=body)

    monkeypatch.setattr("app.providers.http_client_factory.make_httpx_client", factory)
    p = GeminiAgentProvider("k-gem", model="gemini-2.5-pro")
    with pytest.raises(urllib.error.HTTPError) as ei:
        p.generate([{"role": "user", "parts": [{"text": "hi"}]}], [])
    err = ei.value
    assert err.code == 400               # .code preserved -> a 400 is NOT retried
    assert calls["n"] == 1               # so the failing call ran exactly once (no re-wait)
    # the real reason (which field/argument) is now in the message, not hidden
    assert "INVALID_ARGUMENT" in str(err) and "function_declarations" in str(err)


# ── (c) honest specific errors (no key / insufficient balance) ───────────────
def test_c_no_key_is_honest(monkeypatch):
    monkeypatch.setattr("app.security.keystore.get_api_key", lambda p: None)
    prov, reason = select.build_provider_for("gemini")
    assert prov is None and reason == "no_api_key"


def test_c_vision_error_classified(monkeypatch):
    monkeypatch.setattr("app.agent.providers.select.get_selected_provider", lambda: "gemini")
    monkeypatch.setattr("app.security.keystore.get_api_key", lambda p: "k-gem")

    class _Err(urllib.error.HTTPError):
        def __init__(self): super().__init__("u", 429, "Too Many Requests", {}, None)

    monkeypatch.setattr("urllib.request.urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(_Err()))
    assert vo._vision_call("B", "image/png", "p") is None
    assert vo.last_error()["reason"] == "quota"   # reuses the generic classifier (429)


def test_thought_signature_captured_and_echoed_back():
    """Gemini 3+ requires the functionCall thought_signature to be echoed on the next turn,
    else the follow-up call 400s. _apply_chunk must capture it and _finalize must re-emit it."""
    acc = gemini._new_acc()
    chunk = {"candidates": [{"content": {"parts": [
        {"functionCall": {"name": "weather", "args": {"city": "台北"}},
         "thoughtSignature": "SIG-abc-123"}]},
        "finishReason": "STOP"}]}
    gemini._apply_chunk(chunk, acc)
    resp = gemini._finalize(acc)
    parts = resp.raw["parts"]
    fc_parts = [p for p in parts if p.get("functionCall")]
    assert fc_parts, parts
    assert fc_parts[0]["thoughtSignature"] == "SIG-abc-123"   # echoed back for the next turn
    assert fc_parts[0]["functionCall"]["name"] == "weather"


def test_function_call_without_signature_still_works():
    """A 2.5-style functionCall with no thought_signature must not crash or inject an empty one."""
    acc = gemini._new_acc()
    gemini._apply_chunk({"candidates": [{"content": {"parts": [
        {"functionCall": {"name": "weather", "args": {}}}]}}]}, acc)
    resp = gemini._finalize(acc)
    fc = [p for p in resp.raw["parts"] if p.get("functionCall")][0]
    assert "thoughtSignature" not in fc      # absent, not a null/empty key



def test_a_non_string_enum_never_reaches_gemini():
    """One integer enum rejected every declaration in the request: HTTP 400 on every
    turn that offered tools. Dropped at conversion; the handler still validates."""
    schemas = [{"name": "clicky", "parameters_schema": {"type": "object", "properties": {
        "clicks": {"type": "integer", "enum": [1, 2]},
        "button": {"type": "string", "enum": ["left", "right"]}}}}]
    decl = to_gemini_tools(schemas)[0]["function_declarations"][0]
    props = decl["parameters"]["properties"]
    assert "enum" not in props["clicks"], "a non-string enum was sent to Gemini"
    assert props["clicks"]["type"] == "integer"
    assert props["button"]["enum"] == ["left", "right"], "string enums are kept"
    assert schemas[0]["parameters_schema"]["properties"]["clicks"]["enum"] == [1, 2], (
        "the shared registry schema must not be mutated")


def test_no_registered_tool_declares_a_non_string_enum_at_all():
    """Belt and braces: the raw registry is also clean, so a provider WITHOUT a
    sanitizer gets nothing it could choke on either."""
    from app.tools import registry
    registry.ensure_loaded()
    bad = {s.name: issue for s in registry._REGISTRY.values()
           for issue in _gemini_schema_issues(s.parameters_schema)
           if "NON-STRING ENUM" in issue}
    assert bad == {}, bad
