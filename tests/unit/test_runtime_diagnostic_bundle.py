from __future__ import annotations

import json


def test_runtime_diagnostic_bundle_redacts_auth(monkeypatch, tmp_path):
    from app.runtime import diagnostic_bundle as db

    monkeypatch.setattr(db.paths, "LOGS_PATH", tmp_path)
    monkeypatch.setattr(db.paths, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(db.startup_diagnostics, "run",
                        lambda: {"ok": True, "checks": [], "issues": [], "summary": "ok"})
    monkeypatch.setattr(db, "_auth_summary",
                        lambda: {"site": "https://twfzai.com", "has_token": True,
                                 "email": "se***0@example.com", "has_key_marker": True})
    monkeypatch.setattr(db, "_voice_summary",
                        lambda: {"overall": "good", "issues": [], "advice": []})
    monkeypatch.setattr(db, "_update_summary",
                        lambda: {"current_version": "0.0.1", "latest_version": "0.0.1"})
    monkeypatch.setattr(db, "_network_summary",
                        lambda: {"site": "https://twfzai.com/", "reachable": True})
    monkeypatch.setattr(db, "_tts_summary",
                        lambda: {"available": True, "selected": "edge_tts",
                                 "output_enabled": True,
                                 "recent_response": {"response_count": 1},
                                 "evidence_hint": "ok"})
    monkeypatch.setattr(db, "_environment_summary",
                        lambda: {"privacy": {"reads_passwords_or_cookies": False},
                                 "browser_available": True, "browser_domains": ["twfzai.com"]})
    monkeypatch.setattr(db, "_relay_summary",
                        lambda: {"poll_interval_s": 5.0, "max_file_mb": 4.0})
    monkeypatch.setattr(db, "_skill_marketplace_summary",
                        lambda: {"upload_queue": {"queued": 0, "reasons": []},
                                 "privacy": "counts_and_reason_codes_only_no_token_no_skill_content"})
    monkeypatch.setattr("app.runtime.field_acceptance.plan",
                        lambda: {"next_check": {"check_id": "windows_10_clean_install"},
                                 "privacy": "check_ids_only"})
    monkeypatch.setattr("app.runtime.skill_marketplace_status.summary",
                        lambda: {"ready": True, "queue": {"queued": 0},
                                 "privacy": "booleans_counts_only"})
    monkeypatch.setattr("app.runtime.goal_status.summary",
                        lambda: {"all_passed": False, "passed_count": 6, "total_count": 9})

    res = db.write_bundle(tmp_path)

    assert res["ok"] is True
    payload = json.loads((tmp_path / res["path"].split("\\")[-1]).read_text(encoding="utf-8"))
    assert payload["auth"]["has_token"] is True
    assert payload["network"]["reachable"] is True
    assert payload["tts"]["available"] is True
    assert payload["tts"]["recent_response"]["response_count"] == 1
    assert payload["environment"]["browser_domains"] == ["twfzai.com"]
    assert payload["mobile_relay"]["max_file_mb"] == 4.0
    assert payload["skill_marketplace"]["upload_queue"]["queued"] == 0
    assert payload["field_acceptance"]["next_check"]["check_id"] == "windows_10_clean_install"
    assert payload["skill_marketplace_status"]["ready"] is True
    assert payload["goal_status"]["passed_count"] == 6
    assert "voice_latency" in payload
    assert "update_preservation" in payload
    dumped = json.dumps(payload, ensure_ascii=False).lower()
    assert "raw-token" not in dumped
    assert "secret" not in dumped


def test_runtime_diagnostic_bundle_flags_missing_tts_samples(monkeypatch, tmp_path):
    from app.runtime import diagnostic_bundle as db

    monkeypatch.setattr(db.paths, "LOGS_PATH", tmp_path)
    monkeypatch.setattr(db.paths, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(db.startup_diagnostics, "run",
                        lambda: {"ok": True, "checks": [], "issues": [], "summary": "ok"})
    monkeypatch.setattr(db, "_auth_summary",
                        lambda: {"site": "https://twfzai.com", "has_token": True,
                                 "email": "se***0@example.com", "has_key_marker": True})
    monkeypatch.setattr(db, "_voice_summary",
                        lambda: {"overall": "good", "issues": [], "advice": []})
    monkeypatch.setattr(db, "_update_summary",
                        lambda: {"current_version": "0.0.1", "latest_version": "0.0.1"})
    monkeypatch.setattr(db, "_network_summary",
                        lambda: {"site": "https://twfzai.com/", "reachable": True})
    monkeypatch.setattr(db, "_tts_summary",
                        lambda: {"available": True, "selected": "edge_tts",
                                 "output_enabled": True,
                                 "recent_response": {"response_count": 0},
                                 "evidence_hint": "no_tts_start_samples_yet"})
    monkeypatch.setattr(db, "_environment_summary",
                        lambda: {"privacy": {"reads_passwords_or_cookies": False}})
    monkeypatch.setattr(db, "_relay_summary",
                        lambda: {"poll_interval_s": 5.0})
    monkeypatch.setattr(db, "_skill_marketplace_summary",
                        lambda: {"upload_queue": {"queued": 0, "reasons": []},
                                 "privacy": "counts_and_reason_codes_only_no_token_no_skill_content"})

    res = db.write_bundle(tmp_path)

    assert "no_tts_start_samples_yet" in res["issues"]
    assert res["payload"]["tts"]["recent_response"]["response_count"] == 0


def test_runtime_diagnostic_bundle_flags_pending_skill_upload_queue(monkeypatch, tmp_path):
    from app.runtime import diagnostic_bundle as db

    monkeypatch.setattr(db.paths, "LOGS_PATH", tmp_path)
    monkeypatch.setattr(db.paths, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(db.startup_diagnostics, "run",
                        lambda: {"ok": True, "checks": [], "issues": [], "summary": "ok"})
    monkeypatch.setattr(db, "_auth_summary",
                        lambda: {"site": "https://twfzai.com", "has_token": True,
                                 "email": "se***0@example.com", "has_key_marker": True})
    monkeypatch.setattr(db, "_voice_summary",
                        lambda: {"overall": "good", "issues": [], "advice": []})
    monkeypatch.setattr(db, "_update_summary",
                        lambda: {"current_version": "0.0.1", "latest_version": "0.0.1"})
    monkeypatch.setattr(db, "_network_summary",
                        lambda: {"site": "https://twfzai.com/", "reachable": True})
    monkeypatch.setattr(db, "_tts_summary",
                        lambda: {"available": True, "selected": "edge_tts",
                                 "output_enabled": True,
                                 "recent_response": {"response_count": 1},
                                 "evidence_hint": "ok"})
    monkeypatch.setattr(db, "_environment_summary",
                        lambda: {"privacy": {"reads_passwords_or_cookies": False}})
    monkeypatch.setattr(db, "_relay_summary",
                        lambda: {"poll_interval_s": 5.0})
    monkeypatch.setattr(db, "_skill_marketplace_summary",
                        lambda: {"upload_queue": {
                            "queued": 2,
                            "reasons": ["upload_unreachable:TimeoutError"],
                            "privacy": "counts_and_reason_codes_only_no_token_no_skill_content",
                        }})

    res = db.write_bundle(tmp_path)
    dumped = json.dumps(res["payload"], ensure_ascii=False)

    assert "skill_upload_queue_pending" in res["issues"]
    assert res["payload"]["skill_marketplace"]["upload_queue"]["queued"] == 2
    assert "SECRET_TOKEN" not in dumped
    assert "user@example.com" not in dumped


def test_runtime_diagnostic_bundle_flags_release_gate_gaps(monkeypatch, tmp_path):
    from app.runtime import diagnostic_bundle as db

    monkeypatch.setattr(db.paths, "LOGS_PATH", tmp_path)
    monkeypatch.setattr(db.paths, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(db.startup_diagnostics, "run",
                        lambda: {"ok": True, "checks": [], "issues": [], "summary": "ok"})
    monkeypatch.setattr(db, "_auth_summary",
                        lambda: {"site": "https://twfzai.com", "has_token": True,
                                 "email": "se***0@example.com", "has_key_marker": True})
    monkeypatch.setattr(db, "_voice_summary",
                        lambda: {"overall": "good", "issues": [], "advice": []})
    monkeypatch.setattr(db, "_update_summary",
                        lambda: {"current_version": "0.0.1", "latest_version": "0.0.1"})
    monkeypatch.setattr(db, "_network_summary",
                        lambda: {"site": "https://twfzai.com/", "reachable": True})
    monkeypatch.setattr(db, "_tts_summary",
                        lambda: {"available": True, "selected": "edge_tts",
                                 "output_enabled": True,
                                 "recent_response": {"response_count": 1},
                                 "evidence_hint": "ok"})
    monkeypatch.setattr(db, "_environment_summary",
                        lambda: {"privacy": {"reads_passwords_or_cookies": False}})
    monkeypatch.setattr(db, "_relay_summary",
                        lambda: {"poll_interval_s": 5.0})
    monkeypatch.setattr(db, "_skill_marketplace_summary",
                        lambda: {"upload_queue": {"queued": 0, "reasons": []},
                                 "privacy": "counts_and_reason_codes_only_no_token_no_skill_content"})
    monkeypatch.setattr("app.runtime.release_status.summary",
                        lambda: {"formal": {
                            "release_gate_passed": False,
                            "missing_required_gates": ["live_task_and_voice_quality"],
                        }})
    monkeypatch.setattr("app.db.database.get_setting", lambda key, default=None: "Friday")

    def fake_voice_acceptance_plan(*, assistant_name="小言", **_kwargs):
        return {"next_prompt": f"{assistant_name}，早安",
                "progress": {"voice_recognitions": {"missing": 18}}}
    monkeypatch.setattr("app.runtime.voice_acceptance.plan", fake_voice_acceptance_plan)

    res = db.write_bundle(tmp_path)

    assert "release_gate_missing:live_task_and_voice_quality" in res["issues"]
    assert res["payload"]["release_status"]["formal"]["release_gate_passed"] is False
    assert res["payload"]["voice_acceptance"]["next_prompt"] == "Friday，早安"


def test_runtime_diagnostic_bundle_redacts_skill_retry_result(monkeypatch):
    from app.agent import skill_share
    from app.runtime import diagnostic_bundle as db
    from app.runtime import keepalive

    monkeypatch.setattr(skill_share, "queued_upload_status",
                        lambda: {"queued": 1,
                                 "reasons": ["upload_unreachable:TimeoutError"],
                                 "privacy": "counts_and_reason_codes_only_no_token_no_skill_content"})
    monkeypatch.setattr(keepalive, "status",
                        lambda: {"last_skill_queue_retry_at": 1234.0,
                                 "last_skill_queue_retry_result": {
                                     "ok": False,
                                     "queued": 1,
                                     "processed": 0,
                                     "reasons": [
                                         "upload_unreachable Bearer SECRET_TOKEN user@example.com C:\\Users\\otheruser\\AppData\\file.txt",
                                         "market_unreachable https://twfzai.com/api/skills?token=abc123",
                                     ],
                                     "raw_error": "should_not_be_included",
                                 }})

    summary = db._skill_marketplace_summary()
    dumped = json.dumps(summary, ensure_ascii=False)

    assert summary["auto_retry"]["last_result"]["queued"] == 1
    assert summary["auto_retry"]["last_result"]["processed"] == 0
    assert "raw_error" not in dumped
    assert "SECRET_TOKEN" not in dumped
    assert "user@example.com" not in dumped
    assert "C:\\Users\\otheruser" not in dumped
    assert "token=abc123" not in dumped
    assert "Bearer <redacted>" in dumped
    assert "<email>" in dumped
    assert "<path>" in dumped
    assert "token=<redacted>" in dumped


def test_runtime_diagnostic_bundle_endpoint(monkeypatch, tmp_path):
    from app.api import runtime

    monkeypatch.setattr("app.runtime.diagnostic_bundle.write_bundle",
                        lambda: {"ok": True, "path": str(tmp_path / "bundle.json"),
                                 "issues": [], "payload": {"secret": "not returned"}})

    out = runtime.runtime_diagnostic_bundle()

    assert out["ok"] is True
    assert out["bundle"]["path"].endswith("bundle.json")
    assert "payload" not in out["bundle"]


def test_tts_summary_explains_no_start_samples(monkeypatch):
    from app.runtime import diagnostic_bundle as db

    monkeypatch.setattr("app.orb.voice_out.is_enabled", lambda: True)
    monkeypatch.setattr("app.voice.tts_provider_registry.status",
                        lambda: {"available": True, "selected": "edge_tts",
                                 "providers": [{"name": "edge_tts", "available": True}]})
    monkeypatch.setattr("app.voice.latency_metrics.response_summary",
                        lambda: {"response_count": 0, "failure_count": 0})

    out = db._tts_summary()

    assert out["available"] is True
    assert out["output_enabled"] is True
    assert out["evidence_hint"] == "no_tts_start_samples_yet"
    assert "real voice command" in out["next_check"]
    assert any("real microphone command" in item for item in out["next_actions"])
    assert any("orb_voice.log" in item for item in out["next_actions"])


def test_tts_summary_explains_disabled_output(monkeypatch):
    from app.runtime import diagnostic_bundle as db

    monkeypatch.setattr("app.orb.voice_out.is_enabled", lambda: False)
    monkeypatch.setattr("app.voice.tts_provider_registry.status",
                        lambda: {"available": True, "selected": "edge_tts",
                                 "providers": [{"name": "edge_tts", "available": True}]})
    monkeypatch.setattr("app.voice.latency_metrics.response_summary",
                        lambda: {"response_count": 4, "failure_count": 0})

    out = db._tts_summary()

    assert out["evidence_hint"] == "voice_output_disabled"
    assert any("Enable Xiaoyan spoken replies" in item for item in out["next_actions"])


def test_tts_summary_reports_provider_unavailable(monkeypatch):
    from app.runtime import diagnostic_bundle as db

    monkeypatch.setattr("app.orb.voice_out.is_enabled", lambda: True)
    monkeypatch.setattr("app.voice.tts_provider_registry.status",
                        lambda: {"available": False, "selected": "",
                                 "providers": [{"name": "edge_tts", "available": False,
                                                "reason": "missing_dependency"}]})
    monkeypatch.setattr("app.voice.latency_metrics.response_summary",
                        lambda: {"response_count": 0, "failure_count": 0})

    out = db._tts_summary()

    assert out["available"] is False
    assert any("voice engine installer" in item for item in out["next_actions"])


def test_tts_summary_accepts_legacy_provider_key(monkeypatch):
    from app.runtime import diagnostic_bundle as db

    monkeypatch.setattr("app.orb.voice_out.is_enabled", lambda: True)
    monkeypatch.setattr("app.voice.tts_provider_registry.status",
                        lambda: {"available": True, "selected": "windows_sapi",
                                 "providers": [{"provider": "windows_sapi",
                                                "available": True,
                                                "reason": "ok"}]})
    monkeypatch.setattr("app.voice.latency_metrics.response_summary",
                        lambda: {"response_count": 1, "failure_count": 0})

    out = db._tts_summary()

    assert out["available"] is True
    assert out["providers"][0]["name"] == "windows_sapi"
    assert out["evidence_hint"] == "ok"


def test_runtime_latency_and_update_preservation_endpoints(monkeypatch):
    from app.api import runtime

    monkeypatch.setattr("app.voice.latency_metrics.summary",
                        lambda: {"recognition_count": 3, "metrics": {}})
    monkeypatch.setattr("app.runtime.upgrade_guard.verify_after_update",
                        lambda: {"ok": True, "available": True, "checks": []})
    monkeypatch.setattr("app.runtime.quality_metrics.scorecard",
                        lambda: {"target_score": 90, "measured_score": None})

    latency = runtime.runtime_voice_latency()
    quality = runtime.runtime_quality_scorecard()
    preservation = runtime.runtime_update_preservation()

    assert latency["voice_latency"]["recognition_count"] == 3
    assert quality["quality_scorecard"]["target_score"] == 90
    assert preservation["update_preservation"]["ok"] is True


def test_voice_diagnostics_endpoint_includes_tts_response_summary(monkeypatch):
    from app.api import voice as voice_api

    monkeypatch.setattr("app.interfaces.input.voice_input.stt_status",
                        lambda: {"server_stt_available": True})
    monkeypatch.setattr("app.voice.tts_manager.diagnose",
                        lambda: {"available": True, "selected": "edge_tts"})
    monkeypatch.setattr("app.voice.latency_metrics.response_summary",
                        lambda: {"response_count": 2, "failure_count": 1})
    monkeypatch.setattr("app.runtime.keepalive.status",
                        lambda: {"running": True})
    monkeypatch.setattr("app.voice.runtime.status",
                        lambda: {"server_stt_enabled": True,
                                 "settings": {"voice_reply": True}})

    out = voice_api.voice_diagnostics()

    assert out["tts"]["available"] is True
    assert out["tts_latency"]["response_count"] == 2
    assert out["checks"]["voice_reply_enabled"] is True
