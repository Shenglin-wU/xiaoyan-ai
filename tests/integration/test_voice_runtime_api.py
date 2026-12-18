from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app.main import create_app
from app.voice.stt import registry as stt_registry

client = TestClient(create_app())


def test_start_logged_out_then_login_switches_to_relay_without_restart(monkeypatch):
    from app.orb import auth
    from app.voice.stt import relay_provider

    token = {"value": ""}
    monkeypatch.setattr(auth, "SITE", "https://twfzai.com")
    monkeypatch.setattr(auth, "stored_token", lambda: token["value"])
    monkeypatch.setattr(relay_provider._breaker, "allow", lambda: True)
    # The relay is off unless switched on (8f15383); this test is about the switch to it
    # once signed in, so it runs with the relay switched on.
    monkeypatch.setenv("XIAOYAN_STT_RELAY", "1")

    assert stt_registry.dedicated_provider().name == "azure_speech_stt"
    token["value"] = "session-token"
    assert stt_registry.dedicated_provider().name == "xiaoyan_stt_relay"


def test_voice_runtime_status_is_honest():
    r = client.get("/api/voice/runtime").json()
    cap = client.get("/api/voice/capabilities").json()
    assert r["ok"] is True
    assert r["server_stt_enabled"] == cap["server_stt_available"]
    assert r["client_layer"] == "web_speech_api"
    assert r["label"] in ("待命中", "正在聆聽", "正在回覆", "麥克風已關閉")


def test_voice_diagnostics_collects_runtime_and_keepalive():
    r = client.get("/api/voice/diagnostics").json()
    assert r["ok"] is True
    for key in ("runtime", "stt", "tts", "keepalive", "checks"):
        assert key in r
    assert r["checks"]["can_accept_transcripts"] is True
    assert "last_error" in r["keepalive"]
    assert isinstance(r["tts"]["providers"], list)
    assert r["tts"]["available"] == bool(r["tts"]["selected"])


def test_voice_tts_self_test_records_diagnostic_only_start(monkeypatch):
    calls = []

    monkeypatch.setattr("app.orb.voice_out.is_enabled", lambda: True)

    def fake_speak(text, on_started=None):
        calls.append(("speak", text))
        assert on_started is not None
        on_started()
        return True

    monkeypatch.setattr("app.orb.voice_out.speak", fake_speak)
    monkeypatch.setattr("app.voice.latency_metrics.record_response",
                        lambda **kw: calls.append(("metric", kw)))

    r = client.post("/api/voice/tts-self-test", json={"text": "小言測試"}).json()

    assert r["ok"] is True
    assert r["formal_evidence"] is False
    assert r["capture_mode"] == "desktop_tts_self_test"
    metric = next(item for item in calls if item[0] == "metric")[1]
    assert metric["capture_mode"] == "desktop_tts_self_test"
    assert metric["reason"] == "ok"


def test_voice_tts_self_test_reports_disabled_without_formal_sample(monkeypatch):
    calls = []

    monkeypatch.setattr("app.orb.voice_out.is_enabled", lambda: False)
    monkeypatch.setattr("app.orb.voice_out.speak",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not speak")))
    monkeypatch.setattr("app.voice.latency_metrics.record_response",
                        lambda **kw: calls.append(kw))

    r = client.post("/api/voice/tts-self-test", json={"text": "小言測試"}).json()

    assert r == {"ok": False, "reason": "voice_output_disabled"}
    assert calls == [{
        "success": False,
        "capture_mode": "desktop_tts_self_test",
        "reason": "voice_output_disabled",
    }]


def test_standby_requires_mic_auth_then_enables():
    client.post("/api/voice/runtime/mic-auth", json={"authorized": False})
    r1 = client.post("/api/voice/runtime/standby?enable=true").json()
    assert r1["state"] in ("idle", "always_ready")
    client.post("/api/voice/runtime/mic-auth", json={"authorized": True})
    r2 = client.post("/api/voice/runtime/standby?enable=true").json()
    assert r2["state"] == "always_listening"
    client.post("/api/voice/runtime/standby?enable=false")


def test_configure_voice_reply():
    r = client.post("/api/voice/runtime/configure", json={"voice_reply": False}).json()
    assert r["settings"]["voice_reply"] is False
    client.post("/api/voice/runtime/configure", json={"voice_reply": True})


def test_voice_calibration_endpoint():
    r = client.post("/api/voice/calibration", json={
        "noise_rms": [0.004, 0.005, 0.006],
        "speech_rms": [0.05, 0.055, 0.06],
    }).json()
    assert r["ok"] is True
    assert r["calibration"]["status"] == "good"


def test_voice_stop_still_routes_to_interrupt_channel():
    from app.agent import cancellation

    cid = "voice-rt-stop-1"
    cancellation.start(cid)
    r = client.post("/api/voice/interrupt",
                    json={"transcript": "停", "conversation_id": cid, "confidence": 0.9}).json()
    assert r["handled"] and r["type"] == "cancel"
    assert cancellation.is_cancelled(cid) is True


def test_voice_utterance_rejects_background_noise(monkeypatch):
    from app.agent import router
    from app.voice import runtime

    runtime.configure(wakeword="Friday", voice_auto_submit=True)
    runtime.get().open_window("voice-noise", now=time.time())
    monkeypatch.setattr(router, "handle_chat",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("agent called")))

    r = client.post("/api/voice/utterance", json={
        "transcript": "Friday 開啟 截圖 停止 取消 送出 複製 貼上 發文 搜尋 貼圖",
        "conversation_id": "voice-noise",
        "confidence": 0.9,
    }).json()

    assert r["route"] == "rejected_transcript"
    assert r["reason"] == "likely_background_noise"


def test_voice_utterance_low_confidence_active_coherent_command_is_accepted(monkeypatch):
    from app.agent import router
    from app.voice import runtime

    runtime.get().open_window("voice-low", now=time.time())
    called = []
    monkeypatch.setattr(
        router, "handle_chat",
        lambda *a, **k: called.append((a, k)) or {
            "status": "done", "friendly_message": "已完成", "meta": {}
        },
    )

    r = client.post("/api/voice/utterance", json={
        "transcript": "幫我整理資料",
        "conversation_id": "voice-low",
        "confidence": 0.2,
    }).json()

    assert r["route"] == "command"
    assert len(called) == 1


def test_voice_utterance_clear_command_reaches_agent(monkeypatch):
    from app.agent import router
    from app.api import quality as api_quality
    from app.voice import runtime

    runtime.get().open_window("voice-ok", now=time.time())
    called = {}
    recorded = []

    def fake_chat(message, conversation_id, **kwargs):
        called["message"] = message
        called["conversation_id"] = conversation_id
        called["kwargs"] = kwargs
        return {"ok": True, "friendly_message": "完成",
                "meta": {"quality_intent": "voice_task"}}

    monkeypatch.setattr(router, "handle_chat", fake_chat)
    monkeypatch.setattr(api_quality.quality_metrics, "record_turn",
                        lambda result, understanding, **kwargs:
                        recorded.append((result, understanding, kwargs)))
    r = client.post("/api/voice/utterance", json={
        "transcript": "幫我整理資料轉成 PDF",
        "conversation_id": "voice-ok",
        "confidence": 0.95,
    }).json()

    assert r["route"] == "command"
    assert called == {"message": "幫我整理資料轉成 PDF", "conversation_id": "voice-ok",
                      "kwargs": {"source": "local", "client_mode": "voice_direct"}}
    assert recorded[0][1]["intent"] == "voice_task"
    assert recorded[0][2]["request_id"]
    assert recorded[0][1]["quality_source"] == "local"
    assert recorded[0][1]["quality_client_mode"] == "voice_direct"


def test_voice_pending_confirmation_accepts_low_confidence_continue(monkeypatch):
    from app.agent import router
    from app.voice import runtime

    class _Pending:
        risk = "medium"

    runtime.configure(wakeword="Friday", voice_auto_submit=True)
    monkeypatch.setattr("app.api.voice.confirmation.by_conversation",
                        lambda cid: _Pending())
    called = {}

    def fake_chat(message, conversation_id, **kwargs):
        called["message"] = message
        called["conversation_id"] = conversation_id
        called["kwargs"] = kwargs
        return {"ok": True, "friendly_message": "已確認"}

    monkeypatch.setattr(router, "handle_chat", fake_chat)
    r = client.post("/api/voice/utterance", json={
        "transcript": "Friday 繼續",
        "conversation_id": "voice-confirm",
        "confidence": 0.2,
    }).json()

    assert r["route"] == "pending_confirmation"
    assert called == {"message": "確認", "conversation_id": "voice-confirm",
                      "kwargs": {"source": "local", "client_mode": "voice_direct"}}


def test_voice_pending_confirmation_cancel_is_not_eaten_by_interrupt(monkeypatch):
    from app.agent import router
    from app.voice import runtime

    class _Pending:
        risk = "medium"

    runtime.configure(wakeword="Friday", voice_auto_submit=True)
    monkeypatch.setattr("app.api.voice.confirmation.by_conversation",
                        lambda cid: _Pending())
    called = {}

    def fake_chat(message, conversation_id, **kwargs):
        called["message"] = message
        called["conversation_id"] = conversation_id
        called["kwargs"] = kwargs
        return {"ok": True, "friendly_message": "已取消"}

    monkeypatch.setattr(router, "handle_chat", fake_chat)
    r = client.post("/api/voice/utterance", json={
        "transcript": "Friday 取消",
        "conversation_id": "voice-cancel-confirm",
        "confidence": 0.95,
    }).json()

    assert r["route"] == "pending_confirmation"
    assert called == {"message": "取消", "conversation_id": "voice-cancel-confirm",
                      "kwargs": {"source": "local", "client_mode": "voice_direct"}}


def test_voice_utterance_uses_runtime_wakeword_not_stale_db_name(monkeypatch):
    from app.agent import router
    from app.voice import runtime

    runtime.configure(wakeword="Friday", voice_auto_submit=True)
    called = {}

    def fake_chat(message, conversation_id, **kwargs):
        called["message"] = message
        called["conversation_id"] = conversation_id
        called["kwargs"] = kwargs
        return {"ok": True, "friendly_message": "收到"}

    monkeypatch.setattr(router, "handle_chat", fake_chat)
    r = client.post("/api/voice/utterance", json={
        "transcript": "Friday 幫我整理資料",
        "conversation_id": "voice-runtime-name",
        "confidence": 0.95,
    }).json()

    assert r["route"] == "command"
    assert called == {"message": "幫我整理資料", "conversation_id": "voice-runtime-name",
                      "kwargs": {"source": "local", "client_mode": "voice_direct"}}
