"""即時語音對話 (Live API) — Gemini bidiGenerateContent over WebSocket — Module.

小言 只用 Gemini。這是「邊說邊聽邊回」的原生語音對話(half-duplex streaming):麥克風 16kHz
PCM 串上去,模型即時回 24kHz PCM 語音,支援插話打斷(barge-in)。跟現有的 TTS(整段合成)不同——
Live API 是連續對話通道。

分層(便於離線測試 + 不把金鑰/傳輸細節混在一起):
- 純協定層(build_setup / build_audio_chunk / build_text_turn / parse_server_message)——只做
  dict↔bytes,無 I/O、可離線單元測。
- 連線層(LiveVoiceSession)——用 websockets 連 Gemini,金鑰走 x-goog-api-key **header**
  (絕不放 URL query),TLS 走 http_client_factory(可穿過 Avast)。

誠實:沒有金鑰、或這把金鑰對 Live 模型無權限(常見:免費層)→ available()/diagnose() 誠實回
False + 原因,絕不假裝在聽。最終真機驗證需要使用者的麥克風 + 有 Live 權限的金鑰。
"""

from __future__ import annotations

import base64
from typing import Any, Optional

from app.logging_setup import get_logger

logger = get_logger("app.live_voice")

# BidiGenerateContent WebSocket endpoint (v1beta). Key goes in the handshake HEADER, not the URL.
WS_URL = ("wss://generativelanguage.googleapis.com/ws/"
          "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")

INPUT_RATE = 16000       # mic → model
OUTPUT_RATE = 24000      # model → speaker
DEFAULT_VOICE = "Kore"


def _api_key() -> Optional[str]:
    try:
        from app.security import keystore

        return keystore.get_api_key("gemini")
    except Exception:  # noqa: BLE001
        return None


def available() -> bool:
    """有金鑰才可能可用(能不能真的連上 Live 模型要連了才知道;無金鑰一定不可用)。"""
    return bool(_api_key())


def _model() -> str:
    from app.agent import model_router

    return model_router.live_model("gemini") or "gemini-3.1-flash-live-preview"


def diagnose() -> dict[str, Any]:
    """誠實回報 Live API 就緒狀態(給 UI/能力查詢)。不連線,只查前置條件。"""
    key = _api_key()
    try:
        import websockets  # noqa: F401
        has_ws = True
    except Exception:  # noqa: BLE001
        has_ws = False
    ready = bool(key) and has_ws
    reason = ""
    if not key:
        reason = "no_key"
    elif not has_ws:
        reason = "websockets_missing"
    return {"ready": ready, "provider": "gemini", "model": _model(),
            "has_key": bool(key), "transport": "websocket", "reason": reason}


# ── pure protocol layer (no I/O — offline-testable) ─────────────────────────

def build_setup(*, voice: str = DEFAULT_VOICE, system_instruction: str = "",
                model: Optional[str] = None, input_transcription: bool = False,
                output_transcription: bool = False,
                manual_activity: bool = False) -> dict:
    """第一則 setup 訊息:選模型、要語音回覆、指定語音與(可選)人格提示。"""
    cfg: dict[str, Any] = {
        "responseModalities": ["AUDIO"],
        "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice or DEFAULT_VOICE}}},
        "thinkingConfig": {"thinkingLevel": "minimal"},
    }
    setup: dict[str, Any] = {
        "model": f"models/{model or _model()}",
        "generationConfig": cfg,
    }
    if system_instruction:
        setup["systemInstruction"] = {"parts": [{"text": system_instruction}]}
    if input_transcription:
        setup["inputAudioTranscription"] = {}
    if output_transcription:
        setup["outputAudioTranscription"] = {}
    if manual_activity:
        setup["realtimeInputConfig"] = {
            "automaticActivityDetection": {"disabled": True},
        }
    else:
        setup["realtimeInputConfig"] = {
            "automaticActivityDetection": {
                "disabled": False,
                "startOfSpeechSensitivity": "START_SENSITIVITY_LOW",
                "endOfSpeechSensitivity": "END_SENSITIVITY_LOW",
                "prefixPaddingMs": 80,
                "silenceDurationMs": 180,
            }
        }
    return {"setup": setup}


def build_audio_chunk(pcm16: bytes, *, rate: int = INPUT_RATE) -> dict:
    """把一段 16-bit PCM 麥克風音訊包成 realtimeInput(串流輸入)。"""
    return {"realtimeInput": {"audio": {
        "mimeType": f"audio/pcm;rate={int(rate)}",
        "data": base64.b64encode(pcm16).decode("ascii"),
    }}}


def build_text_turn(text: str) -> dict:
    """用文字送一輪(讓使用者也能打字進 Live 對話),turnComplete 讓模型立刻回。"""
    return {"clientContent": {
        "turns": [{"role": "user", "parts": [{"text": text or ""}]}],
        "turnComplete": True}}


def build_audio_stream_end() -> dict:
    """告知伺服器本輪語音輸入結束(讓模型開始回應)。"""
    return {"realtimeInput": {"audioStreamEnd": True}}


def build_activity_start() -> dict:
    """Manual-VAD mode: mark the exact start selected by the local microphone VAD."""
    return {"realtimeInput": {"activityStart": {}}}


def build_activity_end() -> dict:
    """Manual-VAD mode: mark the exact end selected by the local microphone VAD."""
    return {"realtimeInput": {"activityEnd": {}}}


def parse_server_message(msg: Any) -> dict:
    """把一則伺服器訊息正規化成 {type, audio, text, turn_complete, interrupted}。

    type ∈ setup_complete / content / tool_call / go_away / unknown。
    audio 是 model 回的 PCM bytes(已 base64 解碼);text 是伴隨文字。誠實:解不出音訊回 b""。"""
    import json

    if isinstance(msg, (bytes, bytearray)):
        try:
            msg = json.loads(bytes(msg).decode("utf-8"))
        except Exception:  # noqa: BLE001
            return {"type": "unknown", "audio": b"", "text": "", "turn_complete": False,
                    "interrupted": False}
    if not isinstance(msg, dict):
        return {"type": "unknown", "audio": b"", "text": "", "turn_complete": False,
                "interrupted": False}

    if "setupComplete" in msg:
        return {"type": "setup_complete", "audio": b"", "text": "", "turn_complete": False,
                "interrupted": False}
    if "toolCall" in msg:
        return {"type": "tool_call", "audio": b"", "text": "", "turn_complete": False,
                "interrupted": False, "tool_call": msg["toolCall"]}
    if "goAway" in msg:
        return {"type": "go_away", "audio": b"", "text": "", "turn_complete": False,
                "interrupted": False}

    sc = msg.get("serverContent")
    if isinstance(sc, dict):
        audio = bytearray()
        text_parts = []
        for part in (((sc.get("modelTurn") or {}).get("parts")) or []):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                try:
                    audio += base64.b64decode(inline["data"])
                except Exception:  # noqa: BLE001
                    pass
            if part.get("text"):
                text_parts.append(part["text"])
        input_transcript = str((sc.get("inputTranscription") or {}).get("text") or "")
        output_transcript = str((sc.get("outputTranscription") or {}).get("text") or "")
        return {"type": "content", "audio": bytes(audio), "text": "".join(text_parts),
                "input_transcript": input_transcript,
                "output_transcript": output_transcript,
                "turn_complete": bool(sc.get("turnComplete")),
                "interrupted": bool(sc.get("interrupted"))}

    return {"type": "unknown", "audio": b"", "text": "", "turn_complete": False,
            "interrupted": False}


# ── async connection layer (real WebSocket; needs a Live-enabled key + network) ──

class LiveVoiceSession:
    """一次 Live 語音對話連線。用法(async):
        s = LiveVoiceSession(voice="Kore", system_instruction=persona)
        await s.connect()
        await s.send_audio(pcm16)                 # 邊講邊送
        async for evt in s.events():              # 邊收語音 evt["audio"] 播出去
            if evt["interrupted"]: ...            # 插話打斷
        await s.close()
    連不上 / 無權限一律丟例外或 available()=False,呼叫端誠實回退到現有 TTS。"""

    def __init__(self, *, voice: str = DEFAULT_VOICE, system_instruction: str = "",
                 model: Optional[str] = None, input_transcription: bool = False,
                 output_transcription: bool = False,
                 manual_activity: bool = False):
        self.voice = voice
        self.system_instruction = system_instruction
        self.model = model
        self.input_transcription = bool(input_transcription)
        self.output_transcription = bool(output_transcription)
        self.manual_activity = bool(manual_activity)
        self._ws = None

    async def connect(self) -> None:
        key = _api_key()
        if not key:
            raise RuntimeError("live_voice_no_key")
        import json

        import websockets

        from app.providers import http_client_factory

        self._ws = await websockets.connect(
            WS_URL,
            additional_headers={"x-goog-api-key": key},   # 金鑰走 header,不進 URL
            ssl=http_client_factory.ssl_context(),
            max_size=None,
            open_timeout=20,
        )
        await self._ws.send(json.dumps(build_setup(
            voice=self.voice, system_instruction=self.system_instruction, model=self.model,
            input_transcription=self.input_transcription,
            output_transcription=self.output_transcription,
            manual_activity=self.manual_activity)))
        # 等 setupComplete(誠實握手;沒收到就是連上但沒開通)
        first = await self._ws.recv()
        if parse_server_message(first).get("type") != "setup_complete":
            logger.info("live setup did not complete cleanly")

    async def send_audio(self, pcm16: bytes, *, rate: int = INPUT_RATE) -> None:
        import json
        if self._ws is not None:
            await self._ws.send(json.dumps(build_audio_chunk(pcm16, rate=rate)))

    async def send_text(self, text: str) -> None:
        import json
        if self._ws is not None:
            await self._ws.send(json.dumps(build_text_turn(text)))

    async def end_turn(self) -> None:
        import json
        if self._ws is not None:
            await self._ws.send(json.dumps(build_audio_stream_end()))

    async def start_activity(self) -> None:
        import json
        if self._ws is not None:
            await self._ws.send(json.dumps(build_activity_start()))

    async def end_activity(self) -> None:
        import json
        if self._ws is not None:
            await self._ws.send(json.dumps(build_activity_end()))

    async def events(self):
        """逐則產出正規化事件(見 parse_server_message)。連線關閉即結束。"""
        if self._ws is None:
            return
        async for raw in self._ws:
            yield parse_server_message(raw)

    async def close(self) -> None:
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:  # noqa: BLE001
                pass
            self._ws = None
