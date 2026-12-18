"""語音 / 音樂生成工具 — 用小言同一把 Gemini 金鑰直接 API 調用(不開網頁、不登入)。

- ``create_speech``(TTS):把文字念成語音,輸出可播放 WAV。已真機驗證(Gemini TTS HTTP 200,
  audio/l16;rate=24000)→ STABLE、公開。
- ``create_music``(Lyria):把文字描述生成一段音樂。模型對這把金鑰可見,但免費層常回 429
  (需付費方案/更高額度)→ 目前 STAGED、不公開,誠實不假裝;付費/額度足夠且整合測試通過後再公開。

成品走可下載 Artifact(``data.local_path`` + mime),遵守「不把音訊 base64 丟回 LLM」。
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path

from app import paths
from app.tools import results
from app.tools.contracts import STABLE, STAGED, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    try:
        from app.agent.providers import audio_gen

        return audio_gen.available()
    except Exception:  # noqa: BLE001
        return False


def _out_dir() -> Path:
    d = paths.ARTIFACTS_PATH / "generated"
    d.mkdir(parents=True, exist_ok=True)
    return d


_REASON_MSG = {
    "no_key": "還沒設定 Gemini 金鑰，無法生成語音。",
    "quota": "Google 目前回覆額度已滿（可能需要付費方案或稍後再試），我沒有假裝完成。",
    "no_audio": "這次沒有拿到音訊資料。",
    "empty_text": "沒有要念的文字內容。",
    "empty_prompt": "沒有音樂描述內容。",
}


def _msg_for(reason: str, default: str) -> str:
    return _REASON_MSG.get(reason, default if not reason.startswith("http_")
                           else f"服務回覆錯誤（{reason}）。")


def _create_speech(payload: dict) -> ToolResult:
    from app.agent.providers import audio_gen

    text = str(payload.get("text") or "").strip()
    if not text:
        return results.fail("empty_text", "沒有要念的文字內容。")
    voice = str(payload.get("voice") or audio_gen.DEFAULT_VOICE).strip()
    wav, reason = audio_gen.synthesize_speech(text, voice=voice)
    if not wav:
        return results.fail(reason or "tts_failed", _msg_for(reason, "語音生成失敗。"))
    try:
        # 秒級時戳會在同秒併發時互相覆寫(A 任務拿到 B 的音檔)→ 加唯一亂數段。
        out = _out_dir() / f"speech_{int(time.time())}_{uuid.uuid4().hex[:8]}.wav"
        out.write_bytes(wav)
    except Exception as e:  # noqa: BLE001
        return results.fail("write_failed", f"存檔失敗：{type(e).__name__}")
    if not out.exists() or out.stat().st_size == 0:
        return results.fail("write_failed", "音訊檔未成功寫出。")
    return results.ok(
        f"已生成語音：{out.name}（{len(text)} 字，聲音 {voice}）。",
        {"local_path": str(out), "mime_type": "audio/wav", "artifact_type": "audio",
         "filename": out.name, "voice": voice, "chars": len(text)},
        executed=True, verified=True,
        verification_evidence=[f"wav_written:{out.stat().st_size}bytes"])


def _create_music(payload: dict) -> ToolResult:
    from app.agent.providers import audio_gen

    prompt = str(payload.get("prompt") or payload.get("description") or "").strip()
    if not prompt:
        return results.fail("empty_prompt", "沒有音樂描述內容。")
    audio, reason = audio_gen.generate_music(prompt)
    if not audio:
        return results.fail(reason or "music_failed", _msg_for(reason, "音樂生成失敗。"))
    try:
        out = _out_dir() / f"music_{int(time.time())}_{uuid.uuid4().hex[:8]}.wav"
        out.write_bytes(audio)
    except Exception as e:  # noqa: BLE001
        return results.fail("write_failed", f"存檔失敗：{type(e).__name__}")
    if not out.exists() or out.stat().st_size == 0:
        return results.fail("write_failed", "音訊檔未成功寫出。")
    return results.ok(
        f"已生成音樂：{out.name}。",
        {"local_path": str(out), "mime_type": "audio/wav", "artifact_type": "audio",
         "filename": out.name},
        executed=True, verified=True,
        verification_evidence=[f"wav_written:{out.stat().st_size}bytes"])


def _create_video(payload: dict) -> ToolResult:
    from app.agent.providers import video_gen

    prompt = str(payload.get("prompt") or payload.get("description") or "").strip()
    if not prompt:
        return results.fail("empty_prompt", "沒有影片描述內容。")
    seconds = int(payload.get("seconds") or 4)
    aspect = str(payload.get("aspect_ratio") or "16:9")
    mp4, reason = video_gen.generate_mp4(prompt, aspect_ratio=aspect, seconds=seconds)
    if not mp4:
        msg = {"quota": "Google 回覆額度已滿或需更高方案，我沒有假裝完成。",
               "timeout": "影片產生時間較久，這次超時了，可以再試一次。",
               "no_video": "這次沒有產生出影片（可能內容被過濾）。"}.get(reason, "影片生成失敗。")
        return results.fail(reason or "video_failed", msg)
    try:
        from app.media import video_home

        out = video_home() / f"AI影片_{int(time.time())}_{uuid.uuid4().hex[:6]}.mp4"
        out.write_bytes(mp4)
    except Exception as e:  # noqa: BLE001
        return results.fail("write_failed", f"存檔失敗：{type(e).__name__}")
    if not out.exists() or out.stat().st_size == 0:
        return results.fail("write_failed", "影片檔未成功寫出。")
    return results.ok(
        f"影片已生成：{out.name}（{seconds} 秒，{aspect}）。",
        {"local_path": str(out), "mime_type": "video/mp4", "artifact_type": "video",
         "filename": out.name},
        executed=True, verified=True,
        verification_evidence=[f"mp4_written:{out.stat().st_size}bytes"])


def _m_speech(args: dict) -> dict:
    return {"text": args.get("text", ""), "voice": args.get("voice")}


def _m_music(args: dict) -> dict:
    return {"prompt": args.get("prompt") or args.get("description", "")}


def _m_video(args: dict) -> dict:
    return {"prompt": args.get("prompt") or args.get("description", ""),
            "seconds": args.get("seconds"), "aspect_ratio": args.get("aspect_ratio")}


_SPECS = [
    ToolSpec(
        name="create_speech",
        description=("把一段文字做成可下載的語音檔（文字轉語音 TTS，WAV）。只在使用者要一個「檔案」時用："
                     "語音檔、音檔、配音、旁白、要存下來或傳給別人。使用者說「念給我聽／念出來／讀給我聽」"
                     "是要小言直接用說的，不要用這個工具、不要叫他下載來聽：把要念的內容放進回覆就好。"),
        parameters_schema={"type": "object", "required": ["text"], "properties": {
            "text": {"type": "string", "description": "要念出來的文字（繁體中文或其他語言皆可）"},
            "voice": {"type": "string",
                      "description": "聲音名稱，預設 Kore；可選 Puck/Charon/Fenrir/Aoede 等"}}},
        handler=_create_speech, capability=_available, payload_mapper=_m_speech,
        risk_level="low", state=STABLE, has_integration_test=True, domain="analysis",
    ),
    ToolSpec(
        name="create_music",
        description=("依文字描述生成一段音樂（Lyria），輸出 WAV。"),
        parameters_schema={"type": "object", "required": ["prompt"], "properties": {
            "prompt": {"type": "string", "description": "音樂風格／情境描述，例如：輕快的鋼琴 lofi"}}},
        handler=_create_music, capability=_available, payload_mapper=_m_music,
        # Staged, not exposed: the owner said music and video generation are not to be
        # used yet because they cost real money (「影片／音樂生成（會真的花錢）先不用」).
        # Exposed, it was reached for twice in one minute - 「換一首歌」 misheard as
        # 「換一手」 and 「歡迎首歌」 - and each call billed a Lyria clip, with no
        # confirmation (it was marked low risk). It is paid, so medium when it returns.
        risk_level="medium", state=STAGED, has_integration_test=True, domain="analysis",
    ),
    ToolSpec(
        name="create_video",
        description=("依文字描述生成一段短影片（Veo），輸出可下載的 MP4（約 4~8 秒）。"
                     "用於「幫我生一支影片」「做一段 AI 動畫」。產片約 30–90 秒，每支會計費，"
                     "一次要求只生一支；要剪接或加字幕再交給 video_edit。"),
        parameters_schema={"type": "object", "required": ["prompt"], "properties": {
            "prompt": {"type": "string", "description": "影片內容描述，例如：一隻橘貓在台灣公園散步、電影感"},
            "seconds": {"type": "integer", "description": "影片長度秒數（2~8，預設 4）"},
            "aspect_ratio": {"type": "string", "description": "畫面比例，16:9（預設）或 9:16"}}},
        handler=_create_video, capability=_available, payload_mapper=_m_video,
        # 2026-10-06 the owner turned paid video generation on and chose 「不用每次問」:
        # low risk, no confirmation. It is handed over only when the turn talks about
        # video (tool_selection's media family), so a misheard word does not bill a clip.
        risk_level="low", state=STABLE, has_integration_test=True, domain="analysis",
    ),
]

for _spec in _SPECS:
    register(_spec)
