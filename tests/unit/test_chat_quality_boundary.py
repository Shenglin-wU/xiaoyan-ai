from __future__ import annotations

import json

from app.agent import progress
from app.api import chat as chat_api
from app.api import quality as api_quality


def _result(intent: str = "direct_time") -> dict:
    return {
        "status": progress.DONE,
        "friendly_message": "完成",
        "steps": [],
        "meta": {"quality_intent": intent, "reason": intent},
    }


def test_non_stream_records_one_terminal_result(monkeypatch):
    recorded = []
    monkeypatch.setattr(chat_api.agent_router, "handle_chat", lambda *a, **k: _result())
    monkeypatch.setattr(api_quality.quality_metrics, "record_turn",
                        lambda result, understanding, **kwargs:
                        recorded.append((result, understanding, kwargs)))

    response = chat_api.chat(chat_api.ChatRequest(
        message="現在幾點", request_id="private-request-id"))

    assert response["ok"] is True
    assert response["metrics"]["total_elapsed_ms"] >= 0
    assert len(recorded) == 1
    assert recorded[0][1]["intent"] == "direct_time"
    assert recorded[0][2]["request_id"] == "private-request-id"
    assert "request_id" not in response.get("meta", {})


def test_stream_records_only_result_frame(monkeypatch):
    recorded = []
    frames = [
        "data: " + json.dumps({"event": "accepted"}) + "\n\n",
        "data: " + json.dumps({"event": "result", "result": _result("weather")}) + "\n\n",
    ]
    monkeypatch.setattr(api_quality.quality_metrics, "record_turn",
                        lambda result, understanding, **kwargs:
                        recorded.append((result, understanding, kwargs)))

    output = list(api_quality.stream_with_quality(
        iter(frames), source="local", client_mode="voice_direct",
        request_id="private-stream-id"))
    assert output[0] == frames[0]
    result_payload = json.loads(output[1].splitlines()[0][6:])
    assert result_payload["result"]["metrics"]["total_elapsed_ms"] >= 0
    assert len(recorded) == 1
    assert recorded[0][1]["intent"] == "weather"
    assert recorded[0][1]["quality_source"] == "local"
    assert recorded[0][1]["quality_client_mode"] == "voice_direct"
    assert recorded[0][2]["request_id"] == "private-stream-id"
    assert "request_id" not in result_payload["result"].get("meta", {})


def test_stream_forwards_remote_source_and_client_mode(monkeypatch):
    captured = {}

    def fake_stream(*args, **kwargs):
        captured.update(kwargs)
        return iter(["data: " + json.dumps(
            {"event": "result", "result": _result()}) + "\n\n"])

    monkeypatch.setattr(chat_api.agent_router, "handle_chat_stream", fake_stream)
    chat_api.chat_stream(chat_api.ChatRequest(
        message="確認", source="remote", client_mode="voice_direct"))

    assert captured["source"] == "remote"
    assert captured["client_mode"] == "voice_direct"
    assert callable(captured["_on_result"])


def test_existing_loop_elapsed_metric_is_not_overwritten(monkeypatch):
    result = _result()
    result["metrics"] = {"total_elapsed_ms": 123.0}
    monkeypatch.setattr(chat_api.agent_router, "handle_chat", lambda *a, **k: result)
    monkeypatch.setattr(api_quality.quality_metrics, "record_turn", lambda *a, **k: None)

    response = chat_api.chat(chat_api.ChatRequest(message="test"))

    assert response["metrics"]["total_elapsed_ms"] == 123.0


def test_early_direct_route_uses_internal_reason_as_quality_intent():
    envelope = chat_api.agent_router._with_conv({
        "status": progress.DONE,
        "friendly_message": "ok",
        "steps": [],
        "meta": {"reason": "wake_greeting", "tool_loop": False},
    }, "quality-direct-intent")

    assert envelope["meta"]["quality_intent"] == "wake_greeting"


def test_an_unlabeled_request_is_not_field_evidence(monkeypatch):
    """Scripts and developer checks against the local API sent no client_mode and were
    recorded as "web" - a real person on the web UI - for the release gate."""
    from app.api import quality as api_quality
    from app.runtime import quality_metrics

    seen = []
    monkeypatch.setattr(quality_metrics, "record_turn", lambda result, ctx, **kw: seen.append(ctx))
    api_quality.record_result({"meta": {}}, source="local", client_mode="")
    api_quality.record_result({"meta": {}}, source="remote", client_mode="")
    api_quality.record_result({"meta": {}}, source="local", client_mode="web")
    assert [c["quality_client_mode"] for c in seen] == ["unlabeled", "remote_relay", "web"]
    assert "unlabeled" not in quality_metrics._FIELD_EVIDENCE_MODES


def test_every_real_surface_names_itself():
    from pathlib import Path

    assert 'client_mode: "web"' in Path("app/static/hud.js").read_text(encoding="utf-8")
    assert '"client_mode": "remote_relay"' in Path("app/orb/relay_client.py").read_text(encoding="utf-8")
    assert Path("app/static/app.js").read_text(encoding="utf-8").count('client_mode: "web"') >= 2

