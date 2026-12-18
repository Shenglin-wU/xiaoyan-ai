"""Gemini streaming SSE accumulation (offline — canned chunks, no network).

Locks the chunk→ProviderResponse assembly used by streamGenerateContent: text fragments
fire on_delta as they arrive, function calls are collected with synthesized ids, and the
final response carries text + tool_calls + finishReason + usage. The live network call is
exercised by the real-machine end-to-end runs; this proves the parsing offline.
"""

from __future__ import annotations

from app.agent.providers import gemini


def _text_chunk(t, finish=None):
    c = {"candidates": [{"content": {"parts": [{"text": t}]}}]}
    if finish:
        c["candidates"][0]["finishReason"] = finish
    return c


def test_text_stream_accumulates_and_fires_deltas():
    deltas = []
    acc = gemini._new_acc()
    for ch in [_text_chunk("台北"), _text_chunk("101 是"), _text_chunk("地標。", finish="STOP")]:
        gemini._apply_chunk(ch, acc, on_delta=deltas.append)
    resp = gemini._finalize(acc)
    assert deltas == ["台北", "101 是", "地標。"]      # each fragment delivered live
    assert resp.text == "台北101 是地標。"
    assert resp.stop_reason == "STOP"
    assert not resp.has_tool_calls


def test_function_call_chunk_becomes_tool_call():
    acc = gemini._new_acc()
    chunk = {"candidates": [{"content": {"parts": [
        {"functionCall": {"name": "weather", "args": {"location": "楊梅"}}}]},
        "finishReason": "STOP"}]}
    gemini._apply_chunk(chunk, acc)
    resp = gemini._finalize(acc)
    assert resp.has_tool_calls
    tc = resp.tool_calls[0]
    assert tc.name == "weather" and tc.arguments == {"location": "楊梅"}
    # call id is synthesized + remembered so the tool result can be matched back
    assert acc["names"][tc.id] == "weather"
    # raw reconstructs a valid Gemini model turn (functionCall part present)
    assert any("functionCall" in p for p in resp.raw["parts"])


def test_usage_and_mixed_text_then_call():
    acc = gemini._new_acc()
    gemini._apply_chunk(_text_chunk("好的，"), acc)
    gemini._apply_chunk({"candidates": [{"content": {"parts": [
        {"functionCall": {"name": "web_search", "args": {"query": "新聞"}}}]}}],
        "usageMetadata": {"totalTokenCount": 42}}, acc)
    resp = gemini._finalize(acc)
    assert resp.text == "好的，" and resp.has_tool_calls
    assert resp.usage.get("totalTokenCount") == 42
    # raw keeps the text part BEFORE the functionCall part
    parts = resp.raw["parts"]
    assert parts[0].get("text") == "好的，" and "functionCall" in parts[1]


def test_empty_stream_is_safe():
    resp = gemini._finalize(gemini._new_acc())
    assert resp.text == "" and not resp.has_tool_calls
    assert resp.raw["parts"] == [{"text": ""}]
