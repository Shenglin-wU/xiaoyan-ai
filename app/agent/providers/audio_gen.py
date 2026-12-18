"""Native audio generation via the Gemini API (same key as the brain) — Module.

小言 只用 Gemini:
- ``synthesize_speech(text, voice)`` — Gemini TTS (generateContent, responseModalities
  AUDIO) 回 L16 PCM,包成可播放的 WAV。已真機驗證(HTTP 200, audio/l16;rate=24000)。
- ``generate_music(prompt)`` — Lyria (generateContent) 回音訊。模型對這把金鑰可見,但免費層
  常回 429(需付費方案/更高額度)——誠實回 ``(None, reason)``,不假裝成功。

走 truststore TLS(可穿過 Avast)。任何失敗都回 ``None`` + 分類原因,呼叫端誠實處理。
"""

from __future__ import annotations

import base64
import io
import re
import wave
from typing import Optional

from app.logging_setup import get_logger

logger = get_logger("app.audio_gen")

_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

# Gemini prebuilt TTS voices (a safe default set); the model accepts these voiceName ids.
DEFAULT_VOICE = "Kore"
VOICES = ("Kore", "Puck", "Charon", "Fenrir", "Aoede", "Leda", "Orus", "Zephyr")


def _api_key() -> Optional[str]:
    try:
        from app.security import keystore

        return keystore.get_api_key("gemini")
    except Exception:  # noqa: BLE001
        return None


def available() -> bool:
    return bool(_api_key())


def _parse_pcm_params(mime: str) -> tuple[int, int, int]:
    """(rate, channels, sampwidth_bytes) from a mime like 'audio/l16; rate=24000; channels=1'."""
    rate = int(m.group(1)) if (m := re.search(r"rate=(\d+)", mime or "")) else 24000
    channels = int(m.group(1)) if (m := re.search(r"channels=(\d+)", mime or "")) else 1
    # L16 = linear 16-bit PCM → 2 bytes/sample. Default to 2 for any l16/pcm.
    sampwidth = 2
    return rate, channels, sampwidth


def _pcm_to_wav(pcm: bytes, mime: str) -> bytes:
    rate, channels, sampwidth = _parse_pcm_params(mime)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(sampwidth)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def _extract_audio(data: dict) -> tuple[Optional[bytes], str]:
    """Return (raw_audio_bytes, mime) from a generateContent response, or (None, '')."""
    for cand in data.get("candidates", []) or []:
        for part in (cand.get("content", {}) or {}).get("parts", []) or []:
            inl = part.get("inlineData") or part.get("inline_data")
            if inl and inl.get("data"):
                mime = inl.get("mimeType") or inl.get("mime_type") or ""
                try:
                    return base64.b64decode(inl["data"]), mime
                except Exception:  # noqa: BLE001
                    return None, ""
    return None, ""


def synthesize_speech(text: str, *, voice: str = DEFAULT_VOICE) -> tuple[Optional[bytes], str]:
    """Text → WAV bytes via Gemini TTS. Returns (wav_bytes, reason). reason is '' on
    success, else a classified failure ('no_key' / 'quota' / 'http_<code>' / 'no_audio'
    / 'error') so the caller narrates honestly. Never fabricates audio."""
    key = _api_key()
    if not key:
        return None, "no_key"
    text = (text or "").strip()
    if not text:
        return None, "empty_text"
    if voice not in VOICES:
        voice = DEFAULT_VOICE
    from app.agent import model_router

    model = model_router.tts_model("gemini") or "gemini-3.1-flash-tts-preview"
    # 金鑰走 x-goog-api-key header,絕不放 URL(避免例外訊息/日誌夾帶金鑰)。
    url = f"{_BASE}/{model}:generateContent"
    body = {"contents": [{"parts": [{"text": text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {
                                     "prebuiltVoiceConfig": {"voiceName": voice}}}}}
    try:
        from app.providers import http_client_factory

        with http_client_factory.make_httpx_client(timeout=120.0) as client:
            resp = client.post(url, json=body, headers={"Content-Type": "application/json",
                                                        "x-goog-api-key": key})
        if resp.status_code == 429:
            return None, "quota"
        if resp.status_code != 200:
            logger.info("gemini TTS HTTP %s", resp.status_code)
            return None, f"http_{resp.status_code}"
        pcm, mime = _extract_audio(resp.json())
        if not pcm:
            return None, "no_audio"
        # TTS returns raw PCM (l16) — wrap to WAV. If already a container, pass through.
        if "l16" in mime.lower() or "pcm" in mime.lower() or not mime:
            return _pcm_to_wav(pcm, mime), ""
        return pcm, ""  # already a playable container (e.g. audio/wav)
    except Exception as e:  # noqa: BLE001
        logger.info("gemini TTS failed: %s", e)
        return None, "error"


def generate_music(prompt: str) -> tuple[Optional[bytes], str]:
    """Prompt → music audio bytes via Lyria. Same honest (bytes, reason) contract.
    Free tier commonly returns 'quota' (needs a paid plan) — reported honestly."""
    key = _api_key()
    if not key:
        return None, "no_key"
    prompt = (prompt or "").strip()
    if not prompt:
        return None, "empty_prompt"
    from app.agent import model_router

    model = model_router.music_model("gemini") or "lyria-3-clip-preview"
    url = f"{_BASE}/{model}:generateContent"
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["AUDIO"]}}
    try:
        from app.providers import http_client_factory

        with http_client_factory.make_httpx_client(timeout=180.0) as client:
            resp = client.post(url, json=body, headers={"Content-Type": "application/json",
                                                        "x-goog-api-key": key})
        if resp.status_code == 429:
            return None, "quota"
        if resp.status_code != 200:
            return None, f"http_{resp.status_code}"
        audio, mime = _extract_audio(resp.json())
        if not audio:
            return None, "no_audio"
        if "l16" in mime.lower() or "pcm" in mime.lower():
            return _pcm_to_wav(audio, mime), ""
        return audio, ""
    except Exception as e:  # noqa: BLE001
        logger.info("gemini music failed: %s", e)
        return None, "error"
