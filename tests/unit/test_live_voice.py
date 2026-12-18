"""即時語音對話 (Live API) 純協定層:setup/audio/text 訊息建構 + 伺服器訊息解析(離線)。"""
from __future__ import annotations

import base64
import json

from app.agent.providers import live_voice as L
from app.agent import model_router


def test_setup_requests_audio_and_voice():
    m = L.build_setup(voice="Puck", system_instruction="你是小言", input_transcription=True)
    s = m["setup"]
    assert s["model"].startswith("models/")
    assert s["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert s["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Puck"
    assert s["systemInstruction"]["parts"][0]["text"] == "你是小言"
    assert s["inputAudioTranscription"] == {}
    assert s["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "minimal"
    assert s["realtimeInputConfig"]["automaticActivityDetection"]["silenceDurationMs"] == 180


def test_audio_chunk_base64_and_rate():
    pcm = b"\x01\x02\x03\x04"
    m = L.build_audio_chunk(pcm, rate=16000)
    chunk = m["realtimeInput"]["audio"]
    assert chunk["mimeType"] == "audio/pcm;rate=16000"
    assert base64.b64decode(chunk["data"]) == pcm


def test_manual_activity_disables_provider_vad_and_builds_boundaries():
    setup = L.build_setup(input_transcription=True, manual_activity=True)["setup"]
    assert setup["realtimeInputConfig"]["automaticActivityDetection"] == {"disabled": True}
    assert L.build_activity_start() == {"realtimeInput": {"activityStart": {}}}
    assert L.build_activity_end() == {"realtimeInput": {"activityEnd": {}}}


def test_text_turn_completes():
    m = L.build_text_turn("你好")
    assert m["clientContent"]["turnComplete"] is True
    assert m["clientContent"]["turns"][0]["parts"][0]["text"] == "你好"


def test_parse_setup_complete():
    assert L.parse_server_message({"setupComplete": {}})["type"] == "setup_complete"


def test_parse_audio_content():
    pcm = b"hello-pcm-bytes"
    msg = {"serverContent": {"modelTurn": {"parts": [
        {"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": base64.b64encode(pcm).decode()}}]}}}
    out = L.parse_server_message(msg)
    assert out["type"] == "content"
    assert out["audio"] == pcm


def test_parse_turn_complete_and_interrupted():
    assert L.parse_server_message({"serverContent": {"turnComplete": True}})["turn_complete"] is True
    assert L.parse_server_message({"serverContent": {"interrupted": True}})["interrupted"] is True


def test_parse_input_transcription():
    out = L.parse_server_message({"serverContent": {
        "inputTranscription": {"text": "幫我開啟 LINE"},
    }})
    assert out["input_transcript"] == "幫我開啟 LINE"


def test_parse_accepts_raw_bytes_json():
    raw = json.dumps({"setupComplete": {}}).encode("utf-8")
    assert L.parse_server_message(raw)["type"] == "setup_complete"


def test_parse_garbage_is_unknown_not_crash():
    assert L.parse_server_message(b"\xff\xfe not json")["type"] == "unknown"
    assert L.parse_server_message(12345)["type"] == "unknown"


def test_live_model_in_router():
    assert model_router.live_model("gemini") == "gemini-3.1-flash-live-preview"
    assert model_router.live_model("unknown") is None


def test_diagnose_honest_without_key(monkeypatch):
    monkeypatch.setattr(L, "_api_key", lambda: None)
    d = L.diagnose()
    assert d["ready"] is False and d["reason"] == "no_key" and d["has_key"] is False
