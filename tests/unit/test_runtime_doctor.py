from __future__ import annotations

import json


def test_doctor_has_cause_impact_fix_and_no_private_data(monkeypatch):
    from app.runtime import doctor

    monkeypatch.setattr("app.runtime.service_manager.read_state", lambda: {"state": "ready"})
    monkeypatch.setattr("app.runtime.service_manager.is_running", lambda: True)
    monkeypatch.setattr("app.runtime.session_state.detect", lambda: {"interactive": True})
    monkeypatch.setattr("app.orb.auth.stored_token", lambda: "SECRET_TOKEN")
    monkeypatch.setattr("app.orb.auth.latest_version", lambda: {"version": "1.0.0"})
    monkeypatch.setattr("app.orb.updater.update_plan", lambda info: {"reason": "ok"})
    monkeypatch.setattr("app.orb.voice_out.is_enabled", lambda: True)
    monkeypatch.setattr("app.runtime.upgrade_guard.verify_after_update", lambda: {"available": True, "ok": True})
    monkeypatch.setattr("app.voice.tts_provider_registry.status", lambda: {"available": True})
    monkeypatch.setattr("app.voice.stt.registry.status", lambda: {
        "providers": [{"provider": "local_stt", "available": True}],
        "runtime": {
            "active_provider": "xiaoyan_stt_relay",
            "fallback_reason": "rate_limited",
            "last_latency_ms": 183.2,
            "last_route": "commercial_relay",
        },
    })
    monkeypatch.setattr("app.providers.provider_config.active_provider", lambda: "gemini")
    monkeypatch.setattr("app.providers.provider_config.get_active_key", lambda name: "PRIVATE_KEY")
    monkeypatch.setattr("app.browser.runtime_router.runtime_mode", lambda: "normal_browser")
    monkeypatch.setattr(doctor, "_native_health", lambda: {})
    monkeypatch.setattr("app.voice.diagnostics.summarize_native_health", lambda value: {
        "overall": "good", "issues": [],
    })

    result = doctor.run()
    assert result["ok"] is True
    assert all({"cause", "impact", "fix"} <= set(item) for item in result["checks"])
    dumped = json.dumps(result, ensure_ascii=False)
    assert "SECRET_TOKEN" not in dumped
    assert "PRIVATE_KEY" not in dumped
    stt = next(item for item in result["checks"] if item["id"] == "stt")
    assert stt["details"]["active_provider"] == "xiaoyan_stt_relay"
    assert stt["details"]["fallback_reason"] == "rate_limited"
    assert stt["details"]["last_latency_ms"] == 183.2


def test_doctor_only_runs_allowlisted_repairs():
    from app.runtime import doctor

    assert doctor.repair("delete_everything") == {
        "ok": False, "reason": "unsupported_or_unsafe_repair",
    }
