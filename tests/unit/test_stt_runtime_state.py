import json

from app.voice.stt import runtime_state


def test_runtime_state_reports_active_route_fallback_and_latency_without_content():
    runtime_state.reset()
    runtime_state.record(provider="xiaoyan_stt_relay", ok=False, latency_ms=220.4,
                         reason="rate_limited", route="commercial_relay")
    runtime_state.record(provider="local_stt", ok=True, latency_ms=490.2,
                         reason="ok", route="warmed_local")
    state = runtime_state.status()
    assert state["active_provider"] == "local_stt"
    assert state["fallback_reason"] == "rate_limited"
    assert state["last_latency_ms"] == 490.2
    assert state["last_route"] == "warmed_local"
    dumped = json.dumps(state, ensure_ascii=False)
    assert "transcript" not in dumped
    assert "audio" not in dumped


def test_provider_status_is_not_verified_until_a_real_attempt():
    runtime_state.reset()
    assert runtime_state.provider_status("relay")["state"] == "not_tested"
    runtime_state.record(provider="relay", ok=False, latency_ms=12, reason="timeout")
    assert runtime_state.provider_status("relay") == {
        "state": "unavailable", "reason": "timeout", "latency_ms": 12.0,
        "route": "",
    }
