"""Voice acceptance collection plan for real desktop-orb testing.

The formal gate needs physical microphone samples.  This module turns the
privacy-safe release status into a small user-facing checklist and prompt list;
it never creates evidence by itself.
"""

from __future__ import annotations

from typing import Any

from app.runtime import release_status


DEFAULT_ASSISTANT_NAME = "小言"


def _missing(current: int, required: int) -> int:
    return max(0, int(required or 0) - int(current or 0))


def _prompt_list(assistant_name: str, *, limit: int = 8) -> list[str]:
    name = (assistant_name or DEFAULT_ASSISTANT_NAME).strip() or DEFAULT_ASSISTANT_NAME
    prompts = [
        f"{name}，早安",
        f"{name}，回我話，今天有什麼事需要我幫忙？",
        "現在幾點？",
        "今天是幾月幾號？",
        "明天台北會下雨嗎？",
        "桃園明天幾度？",
        "幫我開啟 YouTube 播放熱血音樂",
        "打開 LINE 軟體",
        "打開下載資料夾",
        "幫我讀 LINE 訊息",
        "幫我截圖",
        "幫我匯出小言診斷包",
    ]
    return prompts[:max(1, min(int(limit or 8), len(prompts)))]


def plan(*, assistant_name: str = DEFAULT_ASSISTANT_NAME,
         status: dict[str, Any] | None = None,
         prompt_limit: int = 8) -> dict[str, Any]:
    status = status if isinstance(status, dict) else release_status.summary()
    voice = status.get("voice") if isinstance(status.get("voice"), dict) else {}
    recognition = voice.get("recognition") if isinstance(voice.get("recognition"), dict) else {}
    tts = voice.get("tts") if isinstance(voice.get("tts"), dict) else {}

    recognition_count = int(recognition.get("count") or 0)
    recognition_required = int(recognition.get("required") or 20)
    tts_count = int(tts.get("physical_start_samples") or 0)
    tts_required = int(tts.get("required") or 10)
    recognition_missing = _missing(recognition_count, recognition_required)
    tts_missing = _missing(tts_count, tts_required)
    prompts = _prompt_list(assistant_name, limit=prompt_limit)

    steps = [
        "用桌面對話球測，不要用文字輸入、API 測試或 TTS 自測。",
        "確認 Windows 麥克風權限已允許 Python / 小言使用。",
        "每一句說完後，等畫面出現你說的文字、小言回覆，並等她開始朗讀。",
        "如果辨識錯誤或沒有朗讀，先不要硬記通過，改匯出診斷包。",
        "測完後再問小言「正式上線狀態」，確認數字有增加。",
    ]
    blockers = []
    if recognition_missing:
        blockers.append("voice_recognitions_missing")
    if tts_missing:
        blockers.append("tts_start_latency_samples_missing")
    return {
        "schema_version": 1,
        "ready": not blockers,
        "assistant_name": (assistant_name or DEFAULT_ASSISTANT_NAME).strip() or DEFAULT_ASSISTANT_NAME,
        "progress": {
            "voice_recognitions": {
                "count": recognition_count,
                "required": recognition_required,
                "missing": recognition_missing,
            },
            "tts_start_latency_samples": {
                "count": tts_count,
                "required": tts_required,
                "missing": tts_missing,
            },
        },
        "blockers": blockers,
        "steps": steps,
        "prompts": prompts,
        "next_prompt": prompts[0] if prompts else "",
        "privacy": "counts_and_test_prompts_only_no_audio_no_transcripts_no_accounts_no_paths",
    }
