"""Native video generation via the Gemini API (Veo) — same key as the brain.

「幫我生一支影片」→ 小言用 Veo(付費層)產生 MP4:
- submit(prompt) 送 predictLongRunning → operation name
- 輪詢 operation 直到 done(Veo 產片約 30~90 秒)
- 取 response.generateVideoResponse.generatedSamples[0].video.uri
- 跟隨轉址、帶金鑰下載 MP4 bytes

走 truststore TLS(可穿過 Avast)。任何失敗回 (None, reason);安全提醒:Veo 產片會計費,
呼叫端(工具)為 medium risk → 需確認,不悄悄花錢。真機驗證:提交→輪詢→下載 6.5MB MP4 成功。
"""

from __future__ import annotations

import time
from typing import Optional

from app.logging_setup import get_logger

logger = get_logger("app.video_gen")

_BASE = "https://generativelanguage.googleapis.com/v1beta"


def _api_key() -> Optional[str]:
    try:
        from app.security import keystore

        return keystore.get_api_key("gemini")
    except Exception:  # noqa: BLE001
        return None


def available() -> bool:
    return bool(_api_key())


def _model() -> str:
    from app.agent import model_router

    return (getattr(model_router, "video_model", lambda p="gemini": None)("gemini")
            or "veo-3.1-fast-generate-preview")


def generate_mp4(prompt: str, *, aspect_ratio: str = "16:9", seconds: int = 4,
                 max_wait_s: float = 240.0) -> tuple[Optional[bytes], str]:
    """Prompt → MP4 bytes via Veo. Returns (mp4_bytes, reason). reason '' on success,
    else classified ('no_key'/'empty_prompt'/'quota'/'submit_http_<code>'/'timeout'/
    'no_video'/'download_failed'/'error'). Never fabricates."""
    key = _api_key()
    if not key:
        return None, "no_key"
    from app.safety import spend_guard

    if not spend_guard.generation_allowed():
        return None, spend_guard.REFUSED     # never filmed unasked in a scheduled run
    prompt = (prompt or "").strip()
    if not prompt:
        return None, "empty_prompt"
    from app.providers import http_client_factory

    model = _model()
    headers = {"Content-Type": "application/json", "x-goog-api-key": key}
    body = {"instances": [{"prompt": prompt}],
            "parameters": {"aspectRatio": aspect_ratio,
                           "durationSeconds": max(2, min(int(seconds or 4), 8))}}
    try:
        with http_client_factory.make_httpx_client(timeout=90.0) as client:
            r = client.post(f"{_BASE}/models/{model}:predictLongRunning",
                            json=body, headers=headers)
        if r.status_code == 429:
            return None, "quota"
        if r.status_code != 200:
            logger.info("veo submit HTTP %s", r.status_code)
            return None, f"submit_http_{r.status_code}"
        op = (r.json() or {}).get("name")
        if not op:
            return None, "no_operation"
    except Exception as e:  # noqa: BLE001
        logger.info("veo submit failed: %s", e)
        return None, "error"

    # poll until done (bounded)
    deadline = time.time() + max_wait_s
    uri = ""
    try:
        while time.time() < deadline:
            with http_client_factory.make_httpx_client(timeout=30.0) as client:
                d = client.get(f"{_BASE}/{op}", headers=headers).json()
            if d.get("done"):
                samples = (((d.get("response") or {}).get("generateVideoResponse") or {})
                           .get("generatedSamples") or [])
                if samples:
                    uri = ((samples[0] or {}).get("video") or {}).get("uri", "")
                break
            time.sleep(10)
        if not uri:
            return None, ("no_video" if time.time() < deadline else "timeout")
    except Exception as e:  # noqa: BLE001
        logger.info("veo poll failed: %s", e)
        return None, "error"

    # download the MP4 (302 redirect to storage → must follow; key in header)
    try:
        with http_client_factory.make_httpx_client(timeout=180.0,
                                                   follow_redirects=True) as client:
            v = client.get(uri, headers={"x-goog-api-key": key})
        if v.status_code != 200 or len(v.content) < 10000:
            return None, "download_failed"
        return v.content, ""
    except Exception as e:  # noqa: BLE001
        logger.info("veo download failed: %s", e)
        return None, "download_failed"
