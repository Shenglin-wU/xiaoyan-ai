from __future__ import annotations


def _status():
    return {
        "voice": {
            "recognition": {"count": 2, "required": 20},
            "tts": {"physical_start_samples": 0, "required": 10},
        }
    }


def test_voice_acceptance_plan_uses_custom_assistant_name(monkeypatch):
    from app.runtime import voice_acceptance

    monkeypatch.setattr(voice_acceptance.release_status, "summary", _status)

    plan = voice_acceptance.plan(assistant_name="Friday", prompt_limit=3)

    assert plan["ready"] is False
    assert plan["progress"]["voice_recognitions"]["missing"] == 18
    assert plan["progress"]["tts_start_latency_samples"]["missing"] == 10
    assert plan["prompts"][0] == "Friday，早安"
    assert len(plan["prompts"]) == 3
    assert "audio" in plan["privacy"]


def test_runtime_voice_acceptance_endpoint(monkeypatch):
    from app.api import runtime

    monkeypatch.setattr("app.db.database.get_setting", lambda key, default=None: "Friday")
    monkeypatch.setattr("app.runtime.voice_acceptance.release_status.summary", _status)

    out = runtime.runtime_voice_acceptance_session()

    assert out["ok"] is True
    assert out["voice_acceptance"]["assistant_name"] == "Friday"
    assert out["voice_acceptance"]["next_prompt"] == "Friday，早安"


def test_voice_acceptance_intent_answers_without_llm(monkeypatch):
    from app.agent import router
    from app.runtime import voice_acceptance

    monkeypatch.setattr("app.db.database.get_setting", lambda key, default=None: "Friday")
    monkeypatch.setattr(voice_acceptance.release_status, "summary", _status)
    monkeypatch.setattr(router, "select_provider",
                        lambda: (_ for _ in ()).throw(AssertionError("provider should not be selected")))

    out = router.handle_chat("開始語音驗收", "voice-acceptance-router")

    assert out["meta"]["reason"] == "voice_acceptance_session"
    assert out["meta"]["tool_loop"] is False
    assert "Friday，早安" in out["friendly_message"]
    assert "還缺 18 筆" in out["friendly_message"]
    assert out["context_update"]["voice_acceptance"]["next_prompt"] == "Friday，早安"
