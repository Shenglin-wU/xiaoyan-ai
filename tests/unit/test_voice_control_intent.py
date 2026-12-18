from __future__ import annotations

from app.agent import router, voice_control_intent


def test_disable_microphone_phrases_are_local_control():
    for text in (
        "不要再聽我說話", "關閉麥克風", "停止收音", "關閉語音常駐",
    ):
        assert voice_control_intent.classify(text) == voice_control_intent.DISABLE


def test_enable_microphone_phrases_are_local_control():
    for text in ("開啟麥克風", "開始聽我說話", "開啟語音常駐"):
        assert voice_control_intent.classify(text) == voice_control_intent.ENABLE


def test_router_returns_real_microphone_control_without_agent_loop(monkeypatch):
    monkeypatch.setattr(
        router.loop,
        "run_tool_loop",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("voice control must not enter the agent loop")
        ),
    )
    env = router.handle_chat("關閉麥克風", conversation_id="voice-control-test")
    assert env["meta"]["voice_input_action"] == "disable"
    assert env["meta"]["tool_loop"] is False


def test_web_frontend_really_stops_its_own_microphone():
    """The web UI owns a Web-Speech recognizer, so it must honour the action too.

    Rendering 「麥克風已關閉」 while the browser keeps listening would be a fake
    success on the web path — the same gap the desktop orb had.
    """
    from pathlib import Path

    source = Path("app/static/app.js").read_text(encoding="utf-8")

    assert "applyVoiceControlAction(res)" in source
    assert 'if (action === "disable") { if (voice.on) setVoiceStandby(false); return; }' in source
