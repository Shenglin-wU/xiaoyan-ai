from __future__ import annotations


def _status():
    return {
        "formal": {
            "release_gate_passed": False,
            "evidence_score": 71.11,
            "missing_required_gates": [
                "live_task_and_voice_quality",
                "physical_field_matrix",
            ],
        },
        "beta": {
            "beta_ready": True,
            "production_ready": False,
        },
        "voice": {
            "recognition": {"count": 2, "required": 20},
            "tts": {"physical_start_samples": 0, "required": 10},
        },
        "field_acceptance": {
            "missing_count": 2,
            "missing_checks": [
                {"check_id": "windows_10_clean_install"},
                {"check_id": "physical_microphone_stt_tts"},
            ],
        },
        "next_actions": ["請用桌面對話球的實體麥克風再收集樣本。"],
    }


def test_release_status_intent_answers_without_sensitive_metadata(monkeypatch):
    from app.agent import release_status_intent

    monkeypatch.setattr(release_status_intent.release_status, "summary", _status)

    env = release_status_intent.answer("現在可以正式上線嗎？")
    text = env["friendly_message"]

    assert env["meta"]["reason"] == "release_status_inquiry"
    assert env["meta"]["tool_loop"] is False
    assert "有限 Beta 測試" in text
    assert "71.11/90" in text
    assert "真實任務與語音品質樣本" in text
    assert "實體麥克風辨識 2/20" in text
    assert "Windows 10 乾淨電腦安裝" in text
    assert "sha256" not in text.lower()
    assert "token" not in text.lower()


def test_router_release_status_uses_deterministic_path(monkeypatch):
    from app.agent import release_status_intent, router

    monkeypatch.setattr(release_status_intent.release_status, "summary", _status)
    monkeypatch.setattr(router, "select_provider",
                        lambda: (_ for _ in ()).throw(AssertionError("provider should not be selected")))

    out = router.handle_chat("幫我看正式上線狀態", "release-status-router")

    assert out["meta"]["reason"] == "release_status_inquiry"
    assert out["meta"]["tool_loop"] is False
    assert out["context_update"]["release_status"]["beta_ready"] is True
    assert "還不能宣稱正式版" in out["friendly_message"]
