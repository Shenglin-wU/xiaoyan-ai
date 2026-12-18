"""Cloud speech-to-text for the desktop orb.

Local Whisper remains the offline fallback, but ordinary laptops often produce
slow or inaccurate Taiwanese Mandarin STT. When a Gemini key is configured,
cloud STT gets the first short attempt and falls back locally on any failure.
"""

from __future__ import annotations

import base64
import io
import os
import re
import threading
import wave

from app.agent import model_router
from app.agent.providers import gemini as gemini_provider
from app.agent.providers import gemini_errors
from app.providers import http_client_factory
from app.security import keystore
from app.voice import voice_lexicon

_MODELS_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
# Real-machine telemetry on ordinary Taiwan broadband shows a healthy cloud STT
# response commonly arrives at 1.27-1.35s.  The old 1.25s deadline cut those
# successful responses off at the socket boundary and turned correct subtitles
# into an "unclear" retry.  Keep the request bounded, but leave enough margin for
# the observed healthy path.
_TIMEOUT_S = float(os.environ.get("XIAOYAN_CLOUD_STT_TIMEOUT_S", "2.10"))
_PREFER_GENERATE_CONTENT = os.environ.get(
    "XIAOYAN_STT_PREFER_INTERACTIONS", "").strip().lower() not in {"1", "true", "yes"}
_INTERACTIONS_DISABLED_UNTIL = 0.0
_INTERACTIONS_DISABLE_S = 3600.0
_CLIENT = None
_CLIENT_FACTORY = None
_CLIENT_LOCK = threading.Lock()


def _http_client():
    """Reuse a verified HTTPS connection so every utterance avoids a new TLS handshake."""
    global _CLIENT, _CLIENT_FACTORY
    factory = http_client_factory.make_httpx_client
    with _CLIENT_LOCK:
        if _CLIENT is not None and _CLIENT_FACTORY is factory:
            return _CLIENT
        old, _CLIENT = _CLIENT, None
        if old is not None:
            try:
                old.close()
            except Exception:  # noqa: BLE001
                pass
        _CLIENT = factory(timeout=_TIMEOUT_S)
        _CLIENT_FACTORY = factory
        return _CLIENT


def _discard_http_client(failed=None) -> None:
    """`failed`: the client the broken request went out on - only that one is dropped. Both
    ears and an early request may be on the client at once, and a retry may already be
    working on a newer one (review, 2026-11-11)."""
    global _CLIENT, _CLIENT_FACTORY
    with _CLIENT_LOCK:
        if failed is not None and _CLIENT is not failed:
            return
        old, _CLIENT, _CLIENT_FACTORY = _CLIENT, None, None
    if old is not None:
        try:
            old.close()
        except Exception:  # noqa: BLE001
            pass


def reset_connection() -> None:
    """Drop pooled transport after sleep/network changes; the next call reconnects."""
    _discard_http_client()


def enabled() -> bool:
    mode = os.environ.get("XIAOYAN_STT_MODE", "cloud").strip().lower()
    return mode not in {"local", "offline", "0", "false", "no", "off"}


def available() -> bool:
    if not enabled():
        return False
    try:
        return bool(keystore.get_api_key("gemini"))
    except Exception:  # noqa: BLE001
        return False


# A microphone a little way off gives speech that peaks at 0.03-0.05 of full scale (the
# owner's installed log: 0.028-0.09). Sent like that, the short commands were the ones
# heard wrong or not at all (「停」 → nothing, 「待機休息」 → 「待機收訊」). Measured on 121
# short sentences at those levels over a room's noise floor: exact 79 % → 85 % from the
# level alone. The orb's own levelling only lifts a peak under 0.04 to 0.06 - enough for
# its own thresholds and the voiceprint, far below what a recogniser is trained on.
SPEECH_PEAK = 0.5
QUIET_BELOW = 0.25
MAX_GAIN = 40.0


def loud_enough(audio):
    """Mono float audio with its offset removed and, when quiet, brought up to a speaking
    level. Encoded audio (bytes) is returned as it is."""
    if isinstance(audio, (bytes, bytearray, memoryview)):
        return audio
    import numpy as np

    arr = np.asarray(audio, dtype=np.float32).reshape(-1)
    if not arr.size:
        return arr
    arr = arr - float(arr.mean())
    peak = float(np.abs(arr).max())
    if peak <= 0.0 or peak >= QUIET_BELOW:
        return arr
    return arr * min(MAX_GAIN, SPEECH_PEAK / peak)


def _wav_bytes(audio, sample_rate: int) -> bytes:
    """Convert mono float audio in [-1, 1] to PCM16 WAV bytes.

    Also accepts a WAV file that is already encoded. The microphone path hands in
    float samples, and /api/voice/transcribe hands in an uploaded .wav - the same
    function, two shapes of caller. Only the first was handled, so every upload
    raised ValueError inside numpy and the endpoint reported
    all_stt_backends_failed: server-side transcription from a file had never worked
    while the diagnostics called the provider available.
    """
    import numpy as np

    if isinstance(audio, (bytes, bytearray, memoryview)):
        raw = bytes(audio)
        if raw[:4] == b"RIFF":
            return raw
        # Bare PCM16 with no header: wrap it rather than reinterpreting the bytes
        # as floats, which is what silently produced noise-shaped garbage.
        arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32767.0
    else:
        arr = np.asarray(audio, dtype=np.float32)
    arr = arr.reshape(-1)
    arr = np.clip(arr, -1.0, 1.0)
    pcm = (arr * 32767.0).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sample_rate))
        w.writeframes(pcm)
    return buf.getvalue()


def _strip_wrappers(text: str) -> str:
    out = (text or "").strip()
    for prefix in ("逐字稿：", "逐字稿:", "Transcript:", "transcript:"):
        if out.startswith(prefix):
            out = out[len(prefix):].strip()
    return out.strip(" \n\r\t`\"'。")


def _extract_text(data: dict) -> str:
    parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
    text = "".join(str(p.get("text") or "") for p in parts)
    return _strip_wrappers(text)


def _extract_interaction_text(data: dict) -> str:
    """Best-effort parser for Interactions API text output."""
    text = str(data.get("output_text") or data.get("text") or "")
    if not text:
        output = data.get("output")
        if isinstance(output, list):
            chunks = []
            for item in output:
                if isinstance(item, dict):
                    chunks.append(str(item.get("text") or item.get("content") or ""))
            text = "".join(chunks)
    if not text:
        # The live shape: {"steps": [thinking, {"content": [{"text": "zh-TW|…"}]}]}.
        # Only output_text/output/candidates were read, so every transcription through
        # this endpoint returned an empty string while the transcript sat in steps[1]
        # - and the caller reported ok, so nothing looked wrong.
        text = _first_step_text(data)
    if not text:
        text = _extract_text(data)
    return _strip_wrappers(text)


def _first_step_text(data: dict) -> str:
    """The last non-empty text across the response's steps.

    Later steps carry the answer; earlier ones carry reasoning, which must never be
    mistaken for what the person said.
    """
    steps = data.get("steps")
    if not isinstance(steps, list):
        return ""
    found = ""
    for step in steps:
        if not isinstance(step, dict):
            continue
        content = step.get("content")
        if isinstance(content, str) and content.strip():
            found = content.strip()
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and str(part.get("text") or "").strip():
                    found = str(part["text"]).strip()
    return found


# What 小言 said last, for a short while: 「明天晚上七點要提醒您做什麼？」 was answered
# 「去客戶家」, said fast, and heard as 「電腦去五大個家」 (owner's log, 2026-11-05). A
# person listening knows the question; the recogniser is told it as a spelling hint.
_LAST_REPLY = {"text": "", "at": 0.0}
CONTEXT_FOR_S = 120.0


def note_reply(text: str) -> None:
    import time

    t = " ".join(str(text or "").split())
    _LAST_REPLY.update(text=t[-160:], at=time.time() if t else 0.0)


def _context_hint() -> str:
    import time

    t = _LAST_REPLY.get("text") or ""
    if not t or time.time() - float(_LAST_REPLY.get("at") or 0) > CONTEXT_FOR_S:
        return ""
    return (f" 小言剛剛對使用者說：「{t}」。使用者接下來的話常是在回答它，可以用來拼對聽到的字；"
            "但只寫音檔裡真的聽到的，沒聽到就不要寫，也不要把這句抄進逐字稿。")


# One or two syllables carry no context to spell them by: 「待機」 came back 「帶機」
# 「再機」 「開機」, 「是待機」 「世代機」 (the owner's log, and the same on synthetic
# speech). Naming the short things people say to it lifted exact transcripts 79 % → 87 %
# on 121 short sentences, and 89 % together with the louder audio - and 24 of 24 clips
# with nobody speaking still came back 「none」 (the 「先判斷有沒有人聲」 above is what
# keeps a word list from being read out over noise).
SHORT_COMMANDS = ("使用者常對小言說的短指令（只用來拼對聽到的字，沒聽到就不要寫）：待機、休息、暫停、繼續、停、"
                  "換一首、下一首、播放音樂、放音樂、關掉、關閉分頁、大聲一點、小聲一點、起床、檢查更新、先不要發、不用了、再說一次、念給我聽。")


def _prompt(wake_name: str = "") -> str:
    # Pure noise came back as 「FRIDAY 幫我查一下桃園市楊梅區的實價登錄」 10 times out
    # of 10 (measured, 2026-09-18): asked for a transcript with a word list and a wake
    # name, the model composed the likeliest command out of them. Asking FIRST whether
    # anyone is speaking, with 「none」 as the answer for noise, took that to 0 of 10
    # at the same accuracy on real sentences (CER 1.4 %, keyword recall 95 %).
    prompt = (
        "請判斷這段語音是台灣中文或英文，並輸出逐字稿。"
        "只輸出使用者實際說的文字，不要解釋，不要加入使用者沒有說的詞。"
        "中文必須輸出台灣繁體中文，英文必須保留英文原句；不可互相翻譯。"
        "絕對不要輸出日文或韓文。只有 LINE、YouTube、Chrome、PDF 等產品名稱可保留原文。"
        "先判斷音檔裡有沒有清楚的人聲說話。只有雜音、音樂、按鍵聲、風扇聲或聽不出字，就只輸出 none。"
        "有人聲時，輸出格式只能是 zh-TW|逐字稿 或 en|transcript。"
        "下面名詞只用來拼對聽到的字，不代表使用者會說，聽不到就不要寫："
        + voice_lexicon.stt_entity_prompt_snippet()
    )
    if wake_name:
        prompt += f" 使用者叫喚醒名時是「{wake_name}」；只有真的聽到才寫。"
    return prompt + " " + SHORT_COMMANDS + _context_hint()


_NO_SPEECH_ANSWERS = {"none", "無", "沒有", "（無）", "(none)", "no speech"}


def _tagged_transcript(value: str) -> tuple[str, str]:
    text = _strip_wrappers(value)
    if text.strip().strip("。.").lower() in _NO_SPEECH_ANSWERS:
        return "", ""          # the model's own 「nobody is speaking」
    match = re.match(r"^(zh(?:-tw)?|en)\s*[|:：]\s*(.*)$", text, re.IGNORECASE | re.DOTALL)
    if match:
        language = "en" if match.group(1).lower() == "en" else "zh-TW"
        return language, _strip_wrappers(match.group(2))
    return "", text


def _models() -> list[str]:
    """Transcription models to try, best first: the measured STT models that are not
    known to be spent / busy / uncallable, then the FAST tier as the last word. EMPTY
    when every one of them is resting: asked anyway, each sentence paid two refused
    requests before the local recogniser got it (free key, measured 2026-11-10)."""
    env = os.environ.get("XIAOYAN_STT_MODEL", "").strip()
    if env:
        return [env]
    listed = list(model_router.stt_models("gemini"))
    try:
        from app.agent import model_availability

        # Spent for the day, not callable - and out of this MINUTE's requests, which is
        # also where speech keeps its own short rest for a busy model (_BUSY_REST_S). The
        # brain's quarter-hour busy mark is not read here.
        dead = (set(model_availability.unusable("gemini", include_busy=False))
                | gemini_provider.minute_used_up())
    except Exception:  # noqa: BLE001 - not knowing keeps the measured order
        return listed
    out = [m for m in listed if m not in dead]
    fast = model_router.select_model("gemini", model_router.FAST)
    if fast and fast not in out and fast not in dead:
        out.append(fast)
    return out


def _model() -> str:
    return (_models() or [""])[0]


# The socket deadline for one utterance is ~2.1 s, which is right for a streaming
# transcript and far too short for a multipart upload to a second provider. The
# fallback is already the slow path; cutting it off at 2.1 s would mean it never
# once answered on the exact case it exists for.
SECOND_EAR_TIMEOUT_S = 8.0


def _second_ear(wav: bytes, wake_name: str, timeout_s: float, reason: str,
                source: str, latency_s: float) -> dict:
    """Gemini could not transcribe this: ask the other cloud ear before giving up."""
    if openai_available():
        second = _openai_transcribe(wav, wake_name=wake_name,
                                    timeout_s=max(SECOND_EAR_TIMEOUT_S, timeout_s))
        # An empty transcript is not an answer: it is the noise scrub, and reporting
        # it as ok would hide why Gemini failed.
        if second.get("ok") and str(second.get("text") or "").strip():
            second["gemini_reason"] = reason
            return second
    return {"ok": False, "text": "", "reason": reason, "source": source,
            "latency_s": latency_s}


def _post_interactions(
    client,
    *,
    key: str,
    model: str,
    audio_b64: str,
    wake_name: str,
    timeout_s: float = 0.0,
) -> object:
    body = {
        "model": model,
        "input": [
            {"type": "text", "text": _prompt(wake_name)},
            {"type": "audio", "data": audio_b64, "mime_type": "audio/wav"},
        ],
    }
    return client.post(
        _INTERACTIONS_URL,
        json=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
    )


_SECONDS_PER_SECOND_OF_AUDIO = 0.35


def _timeout_for(wav: bytes) -> float:
    """Deadline scaled to how much audio was sent.

    2.10s was measured for the orb's short microphone utterances, where a healthy
    reply lands at ~1.3s and latency is the whole point. /api/voice/transcribe
    uploads a file, which can be a paragraph: a twelve-second clip timed out at the
    socket every time. One constant was serving two very different callers.
    """
    import contextlib

    seconds = 0.0
    with contextlib.suppress(Exception):
        with wave.open(io.BytesIO(wav), "rb") as w:
            frames, rate = w.getnframes(), w.getframerate()
            seconds = frames / float(rate or 1)
    if seconds <= 3.0:
        return _TIMEOUT_S
    return round(_TIMEOUT_S + (seconds - 3.0) * _SECONDS_PER_SECOND_OF_AUDIO, 2)


def _post_generate_content(
    client,
    *,
    key: str,
    model: str,
    audio_b64: str,
    wake_name: str,
    timeout_s: float = 0.0,
) -> object:
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"text": _prompt(wake_name)},
                    {"inline_data": {"mime_type": "audio/wav", "data": audio_b64}},
                ],
            }
        ],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 256},
    }
    # Transcription is mechanical: there is nothing to reason about, and on a
    # thinking model the thought tokens ate the whole 96-token budget - the reply
    # came back as 「 Traditional Chinese (」, cut off mid-sentence, and every
    # server-side transcription returned empty text while reporting ok. So: the least
    # thinking THIS model takes. It was a budget of 0 written here for every model; a
    # model that refuses a budget (400) then failed every utterance over to the slow
    # endpoint. What a model accepts is the one decision the brain and helpers share.
    thinking = gemini_provider.thinking_config(model, deep_budget=0)
    if thinking:
        body["generationConfig"]["thinkingConfig"] = thinking
    endpoint = f"{_MODELS_BASE}/{model}:generateContent"
    kwargs = {"json": body,
              "headers": {"Content-Type": "application/json", "x-goog-api-key": key}}
    if timeout_s:
        kwargs["timeout"] = timeout_s
    return client.post(endpoint, **kwargs)


# A refusal that says the same on either endpoint of the same key: no second request.
_SAME_ON_ANY_ENDPOINT = {gemini_errors.SPEND_CAP, gemini_errors.SPENT_TODAY, gemini_errors.MINUTE_USED,
                         gemini_errors.BAD_KEY}
_OVERLOADED_STATUS = (503, 529)          # the model itself is busy (a plain 500 may be the endpoint's)
_BUSY_REST_S = 20.0
# A refusal about THIS model: the next transcription model hears the same audio.
_NEXT_MODEL_MAY_ANSWER = {gemini_errors.SPENT_TODAY, gemini_errors.MINUTE_USED,
                          gemini_errors.NOT_CALLABLE, gemini_errors.BUSY}
# The project's monthly cap: no Gemini model answers until someone raises it. Each
# sentence paid one refused request before the second ear was asked.
_KEY_PAUSED_UNTIL = 0.0
_KEY_PAUSE_S = 600.0


def _refusal(resp) -> gemini_errors.Refusal:
    import json

    try:
        said = json.dumps(resp.json(), ensure_ascii=False)
    except Exception:  # noqa: BLE001 - a body that is not JSON
        said = str(getattr(resp, "text", "") or "")
    return gemini_errors.read(int(getattr(resp, "status_code", 0) or 0), said)


def _note_refusal(model: str, refusal: gemini_errors.Refusal) -> None:
    """Remember what a refusal says about this model - for the next sentence and for the
    brain, which keeps the same marks. Speech asked a spent model first on every
    sentence: nothing here wrote down that it was spent."""
    global _KEY_PAUSED_UNTIL
    import logging
    import time

    kind = refusal.kind
    logging.getLogger(__name__).info("stt model refused model=%s status=%s kind=%s",
                                     model, refusal.status, kind)
    try:
        from app.agent import model_availability

        if refusal.status == 429 and refusal.free_tier:
            model_availability.mark_free_key("gemini")
        if kind == gemini_errors.SPEND_CAP:
            _KEY_PAUSED_UNTIL = time.time() + _KEY_PAUSE_S
        elif kind == gemini_errors.SPENT_TODAY:
            model_availability.mark_spent_today("gemini", model)
        elif kind == gemini_errors.NOT_CALLABLE:
            model_availability.mark_unusable("gemini", model, "not_callable_with_this_key")
        elif kind == gemini_errors.MINUTE_USED:
            gemini_provider.note_minute_used_up(
                model, time.time() + min(60.0, refusal.retry_after_s or 60.0))
        elif kind == gemini_errors.BUSY and refusal.status in _OVERLOADED_STATUS:
            # A short rest in this process only - NOT the brain's 15-minute busy mark:
            # speech has two or three models, and one 「high demand」 on the first took
            # cloud recognition away for a quarter of an hour (free key, measured
            # 2026-11-10) when the next sentence would have been answered.
            gemini_provider.note_minute_used_up(model, time.time() + _BUSY_REST_S)
    except Exception:  # noqa: BLE001 - bookkeeping never costs the sentence
        pass


# A model that ran past the deadline twice in a row steps aside for a while, so the next
# sentence goes to the next model instead of waiting the whole deadline on it again
# (free key, 2026-11-10: 22 of 30 sentences in a row timed out on the first model).
_SLOW_IN_A_ROW: dict[str, int] = {}
_SLOW_LIMIT = 2
_SLOW_REST_S = 45.0


def _note_timeout(model: str) -> None:
    import time

    _SLOW_IN_A_ROW[model] = _SLOW_IN_A_ROW.get(model, 0) + 1
    if _SLOW_IN_A_ROW[model] >= _SLOW_LIMIT:
        _SLOW_IN_A_ROW.pop(model, None)
        gemini_provider.note_minute_used_up(model, time.time() + _SLOW_REST_S)


def _hear(client, *, key: str, audio_b64: str, wake_name: str, timeout_s: float, started: float,
          count_slow: bool = True):
    """generateContent on the transcription models in turn. Returns (response, model asked
    last, kind of its refusal or "")."""
    import time

    resp, asked, kind = None, "", ""
    for model in _models()[:3]:
        if resp is not None and time.time() - started > timeout_s:
            break
        asked = model
        try:
            resp = _post_generate_content(client, key=key, model=model, audio_b64=audio_b64,
                                          wake_name=wake_name, timeout_s=timeout_s)
        except Exception as exc:
            if count_slow and "timeout" in type(exc).__name__.lower():
                _note_timeout(model)
            raise
        _SLOW_IN_A_ROW.pop(model, None)
        if resp.status_code == 400 and model not in gemini_provider._NO_THINKING_BUDGET \
                and _refusal(resp).kind == gemini_errors.NO_THINKING_BUDGET:
            # It refuses a thinking budget: the same model is asked once more without
            # one, and that is kept (for every process) only when it then answers.
            gemini_provider.try_without_budget(model)
            resp = _post_generate_content(client, key=key, model=model, audio_b64=audio_b64,
                                          wake_name=wake_name, timeout_s=timeout_s)
            if resp.status_code == 400:
                gemini_provider._NO_THINKING_BUDGET.discard(model)      # not the reason
            elif resp.status_code == 200:
                gemini_provider.budget_refusal_proved(model)
        if resp.status_code == 200:
            return resp, model, ""
        refusal = _refusal(resp)
        kind = refusal.kind
        _note_refusal(model, refusal)
        if kind not in _NEXT_MODEL_MAY_ANSWER:
            break
    return resp, asked, kind


_OPENAI_TRANSCRIBE_URL = "https://api.openai.com/v1/audio/transcriptions"
_NOISE_TRANSCRIPTS = frozenset({
    "謝謝觀看", "謝謝大家", "請不吝點贊訂閱轉發打賞支持明鏡與點點欄目", "字幕由amaraorg社群提供",
    "字幕製作", "下次再見", "謝謝收看", "thankyouforwatching", "thanksforwatching",
    "pleasesubscribe", "you", "小編", "中文字幕志願者李宗盛",
    # Measured on 2 s of room-level noise, 2026-09-23: this model answers the prompt
    # instead of transcribing when there is nothing to transcribe.
    "請問有什麼可以幫忙的嗎", "有什麼可以幫你的嗎", "我可以幫你什麼", "嗯", "好的",
})


def _compact(text: str) -> str:
    import re as _re

    return _re.sub(r"[^a-z0-9一-鿿]+", "", (text or "").lower())


def openai_available() -> bool:
    try:
        return bool(keystore.get_api_key("openai"))
    except Exception:  # noqa: BLE001
        return False


def _openai_transcribe(wav: bytes, *, wake_name: str, timeout_s: float) -> dict:
    """The second cloud ear. Gemini answered 429 「monthly spending cap」 all morning,
    every sentence fell back to the local recogniser, and 「音量調整成 25」 came through
    as 「炒飯爆條 25」. A capped key must not cost the owner speech recognition."""
    import time

    t0 = time.time()
    try:
        key = keystore.get_api_key("openai")
    except Exception:  # noqa: BLE001
        key = ""
    if not key:
        return {"ok": False, "text": "", "reason": "no_openai_key"}
    hint = ("台灣繁體中文。常見指令：換一首歌、音量調整成、待機、打開、查一下。"
            + (f"名字：{wake_name}。" if wake_name else "")
            + voice_lexicon.stt_entity_prompt_snippet())[:900]
    client = _http_client()
    status = 0
    for model in model_router.stt_models("openai"):
        resp = None
        # How sure it was of each piece comes back with the words (`logprobs`); a model
        # that does not offer that is asked again without it.
        for with_confidence in (True, False):
            data = {"model": model, "language": "zh", "temperature": "0", "prompt": hint}
            if with_confidence:
                data.update({"response_format": "json", "include[]": "logprobs"})
            try:
                resp = client.post(
                    _OPENAI_TRANSCRIBE_URL,
                    headers={"Authorization": f"Bearer {key}"},
                    files={"file": ("speech.wav", wav, "audio/wav")},
                    data=data,
                    timeout=timeout_s,
                )
            except Exception as exc:  # noqa: BLE001
                # The client is left alone: Gemini's request for the same sentence is in
                # flight on it, and the pool drops a broken connection by itself.
                return {"ok": False, "text": "", "reason": type(exc).__name__,
                        "latency_s": round(time.time() - t0, 2)}
            if resp.status_code != 400 or not with_confidence:
                break
        status = resp.status_code
        if status == 200:
            body = resp.json() or {}
            text = str(body.get("text") or "").strip()
            confidence = _mean_logprob(body.get("logprobs"))
            dropped = _not_heard(text, hint, confidence)
            return {"ok": True, "text": "" if dropped else text, "reason": "ok",
                    "source": f"openai:{model}", "model": model, "language": "zh-TW",
                    "confidence": confidence, **({"dropped": dropped} if dropped else {}),
                    "latency_s": round(time.time() - t0, 2)}
        if status not in {400, 404}:
            break
    return {"ok": False, "text": "", "reason": f"openai_{status}",
            "latency_s": round(time.time() - t0, 2)}


# Given a clip with nobody speaking, this model does not say so: it answers its own
# hint. Measured 2026-11-11 on 24 clips of room noise, key clicks, a thump, a fan: words
# came back for ALL of them - 「換一首歌」, 「打開LINE」, 「請問你想查詢哪個地區的房價資訊呢?」
# - each a sentence 小言 would have acted on, whenever Gemini was slow and this ear was
# asked instead. A list of its known answers (above) cannot keep up with that. What does
# tell them apart is how sure it was: mean token log-probability -0.36 at best on the
# noise (median -0.59), against a median of -0.01 on 121 spoken sentences (9 in 10 above
# -0.10). So words it was not sure of are not words anyone said.
UNSURE_BELOW = -0.30


def _mean_logprob(tokens) -> float | None:
    values = []
    for token in tokens or []:
        try:
            values.append(float(token.get("logprob")))
        except (AttributeError, TypeError, ValueError):
            continue
    return round(sum(values) / len(values), 4) if values else None


def _not_heard(text: str, hint: str, confidence: float | None) -> str:
    """Why this answer is not something the speaker said ("" when it may be)."""
    said = _compact(text)
    if not said:
        return ""
    if said in _NOISE_TRANSCRIPTS:
        return "known_noise_answer"
    # A long run of the hint itself, or its opening words: read out, not heard. (A short
    # command that is also in the hint - 「換一首歌」 - may really have been said: how
    # sure it was decides that below.)
    if (len(said) >= 12 and said in _compact(hint)) or said == _compact(hint[:7]):
        return "read_from_its_own_hint"
    if confidence is not None and confidence < UNSURE_BELOW:
        return "unsure"
    return ""


# ---- two ears ------------------------------------------------------------------------
# Measured 2026-11-11 on synthetic speech at the owner's microphone levels (121 short
# sentences, 39 long ones, 24 clips with nobody speaking), each ear alone:
#   Gemini (the transcription model, louder audio + the command words): short 89 %,
#     「none」 for 24 of 24 no-speech clips, ~1.3 s.
#   OpenAI transcribe: short 94 %, the best on long sentences, ~0.7 s - and words for
#     every no-speech clip.
# Their mistakes are different ones, so with both keys on hand both hear the sentence at
# once: the words are the other ear's when it is sure of them, and whether anyone spoke
# at all is Gemini's to say. It costs no time - the other ear is the faster one - and a
# Gemini that is slow or refused no longer means waiting for it and THEN asking.
_EARS = None
_EARS_LOCK = threading.Lock()
OTHER_EAR_WAIT_S = 0.6            # after Gemini answered, how long the other ear is waited for
# ...and never past this long after the sentence was handed over: the orb's race gives up
# at 2.25 s, so a Gemini answer at 1.7 s that waited 0.6 s more was thrown away and
# everything asked again (review, 2026-11-11). Gemini's own limit is 2.1 s.
TWO_EARS_BY_S = 2.1
# The other ear not back in time twice running rests for a while: every sentence was
# paying the wait, and the call, for an answer that never arrived in time.
OTHER_EAR_REST_AFTER = 2
OTHER_EAR_REST_S = 60.0
_OTHER_EAR = {"late": 0, "rest_until": 0.0}


def _other_ear_resting() -> bool:
    import time

    return time.time() < float(_OTHER_EAR.get("rest_until") or 0.0)


def _note_other_ear(back_in_time: bool) -> None:
    import time

    if back_in_time:
        _OTHER_EAR["late"] = 0
        return
    _OTHER_EAR["late"] = int(_OTHER_EAR.get("late") or 0) + 1
    if _OTHER_EAR["late"] >= OTHER_EAR_REST_AFTER:
        _OTHER_EAR["late"] = 0
        _OTHER_EAR["rest_until"] = time.time() + OTHER_EAR_REST_S
# When the two differed on the test speech the other ear was right 16 times and Gemini 7;
# the other ear's right answers were nearly all surer than -0.10, four of Gemini's seven
# were cases where the other ear was less sure than that.
PREFER_OTHER_FROM = -0.10         # the two differ: the other ear's words from this confidence up
SURE = -0.05                      # Gemini heard nobody: the other ear's words only this sure


def _ears():
    global _EARS
    with _EARS_LOCK:
        if _EARS is None:
            import concurrent.futures

            _EARS = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="stt-ear")
        return _EARS


def _same_words(a: str, b: str) -> bool:
    return _compact(a) == _compact(b)


def _two_ears(first: dict, second: dict) -> dict:
    """One answer from Gemini's (`first`) and the other ear's (`second`)."""
    other = str(second.get("text") or "").strip() if second.get("ok") else ""
    sure = second.get("confidence")
    heard = {"gemini": str(first.get("text") or "") if first.get("ok") else None,
             "other": other if second.get("ok") else None, "other_confidence": sure}

    def take(result: dict, why: str) -> dict:
        # `confidence` here is a log-probability; callers read that key as 0..1.
        return {**{k: v for k, v in result.items() if k != "confidence"}, "ears": heard, "chosen": why}

    if not first.get("ok"):
        # Gemini could not answer: the other ear alone - its unsure words already dropped.
        if other:
            return take({**second, "gemini_reason": str(first.get("reason") or "")}, "other_only")
        return take(first, "gemini_failed")
    mine = str(first.get("text") or "").strip()
    if not mine:
        # 「Nobody spoke」 is Gemini's call. The other ear overrules it only when it is
        # very sure - a one-syllable 「停」 Gemini let go as noise.
        if other and sure is not None and sure >= SURE:
            return take(second, "other_sure_over_none")
        return take(first, "gemini_none")
    if not other or _same_words(mine, other):
        return take(first, "agree" if other else "gemini_only")
    # The other ear is told the speech is Chinese; what Gemini heard as English stays
    # Gemini's. And an answer that came without its confidence (an older model) is not
    # 「sure」: it won every disagreement (review, 2026-11-11).
    if str(first.get("language") or "").lower().startswith("en"):
        return take(first, "gemini_preferred")
    if sure is not None and sure >= PREFER_OTHER_FROM:
        return take(second, "other_preferred")
    return take(first, "gemini_preferred")


def _sure_by_itself(answer: dict) -> bool:
    """May the other ear's answer be taken without Gemini's? Sure of its words (`SURE`),
    and words in Chinese: it is told the speech is Chinese, and what Gemini hears as
    English stays Gemini's - that case still waits for Gemini."""
    text = str(answer.get("text") or "").strip() if answer.get("ok") else ""
    sure = answer.get("confidence")
    if not text or sure is None or sure < SURE:
        return False
    letters = [ch for ch in text if ch.isalnum()]
    chinese = sum(1 for ch in letters if "\u4e00" <= ch <= "\u9fff")
    return bool(letters) and chinese * 2 >= len(letters)


def other_ear_available() -> bool:
    """Is there a second ear to ask beside Gemini?"""
    try:
        return bool(enabled() and openai_available())
    except Exception:  # noqa: BLE001
        return False


def _answer_of(gemini_answer) -> dict:
    """Gemini's answer to an early request: a dict, or something to call for it."""
    try:
        got = gemini_answer() if callable(gemini_answer) else gemini_answer
    except Exception as exc:  # noqa: BLE001 - it never came: the other ear alone
        return {"ok": False, "text": "", "reason": type(exc).__name__}
    return got if isinstance(got, dict) else {"ok": False, "text": "", "reason": "no_early_answer"}


def transcribe(
    audio,
    *,
    sample_rate: int = 16000,
    wake_name: str = "",
    _retry_stale_connection: bool = True,
    early: bool = False,
    gemini_answer=None,
) -> dict:
    """Return {ok, text, latency_s, reason}. Never raises and never logs the key.

    The audio is first brought to a speaking level (`loud_enough`). With a Gemini key
    and an OpenAI key both ears hear it at once (`_two_ears`); with one, that one.

    `early`: a request sent before the sentence was closed (the listening loop's head
    start). It may be thrown away, so it asks Gemini once and stops there: no second
    ear (a paid call for audio nobody may want - on the owner's log three early requests
    in four were dropped), and a slow answer is not counted against the model.

    `gemini_answer`: the sentence is closed and an early request already has (or is
    getting) Gemini's answer for it - a dict, or a callable that returns it. Only the
    other ear is asked now, at once, and the one answer is made of the two."""
    import time

    started = time.time()
    try:
        audio = loud_enough(audio)
    except Exception:  # noqa: BLE001 - an odd buffer is sent as it came
        pass
    both = False
    try:
        both = bool(not early and enabled() and openai_available() and not _other_ear_resting()
                    and (gemini_answer is not None or available()))
    except Exception:  # noqa: BLE001
        both = False
    if not both:
        if gemini_answer is not None:
            return _answer_of(gemini_answer)
        return _gemini_first(audio, sample_rate=sample_rate, wake_name=wake_name,
                             _retry_stale_connection=_retry_stale_connection, early=early)
    try:
        wav = _wav_bytes(audio, sample_rate)
        other = _ears().submit(_openai_transcribe, wav, wake_name=wake_name,
                               timeout_s=SECOND_EAR_TIMEOUT_S)
    except Exception:  # noqa: BLE001 - the other ear could not be asked: Gemini as before
        if gemini_answer is not None:
            return _answer_of(gemini_answer)
        return _gemini_first(audio, sample_rate=sample_rate, wake_name=wake_name,
                             _retry_stale_connection=_retry_stale_connection, early=early)
    # Gemini is asked beside it, and whichever is back first is read. The other ear is
    # usually back first (about a second before Gemini), and when it is SURE its words are
    # the answer whatever Gemini says (`_two_ears`: sure words win a disagreement and
    # overrule 「nobody spoke」) - so there is nothing to wait for. On the lab's 160 spoken
    # clips it was sure on three in four, and taking it at once changed no answer; on the
    # 24 clips with nobody speaking it was never sure.
    try:
        if gemini_answer is not None:
            asked = _ears().submit(_answer_of, gemini_answer)
        else:
            asked = _ears().submit(_gemini_first, audio, sample_rate=sample_rate, wake_name=wake_name,
                                   _retry_stale_connection=_retry_stale_connection, early=early, backup=False)
    except Exception:  # noqa: BLE001 - no room to ask beside it: asked here, as before
        asked = None
    if asked is not None:
        import concurrent.futures

        concurrent.futures.wait([asked, other], timeout=SECOND_EAR_TIMEOUT_S,
                                return_when=concurrent.futures.FIRST_COMPLETED)
        if other.done() and not asked.done():
            try:
                quick = other.result(timeout=0)
            except Exception:  # noqa: BLE001
                quick = {"ok": False, "text": ""}
            if _sure_by_itself(quick):
                _note_other_ear(True)
                out = {**{k: v for k, v in quick.items() if k != "confidence"},
                       "ears": {"gemini": None, "other": str(quick.get("text") or ""),
                                "other_confidence": quick.get("confidence")},
                       "chosen": "other_sure_first"}
                out["latency_s"] = round(time.time() - started, 2)
                return out
        try:
            first = asked.result(timeout=SECOND_EAR_TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - Gemini never answered: the other ear alone
            first = {"ok": False, "text": "", "reason": type(exc).__name__}
    elif gemini_answer is not None:
        first = _answer_of(gemini_answer)
    else:
        first = _gemini_first(audio, sample_rate=sample_rate, wake_name=wake_name,
                              _retry_stale_connection=_retry_stale_connection, early=early, backup=False)
    if first.get("ok"):
        wait = max(0.0, min(OTHER_EAR_WAIT_S, TWO_EARS_BY_S - (time.time() - started)))
    else:
        wait = SECOND_EAR_TIMEOUT_S
    try:
        second = other.result(timeout=wait)
        _note_other_ear(True)
    except Exception:  # noqa: BLE001 - not back in time: Gemini's answer stands
        second = {"ok": False, "text": "", "reason": "other_ear_not_back"}
        other.cancel()                      # not started yet: it never needs to be
        _note_other_ear(False)
    out = _two_ears(first, second)
    out["latency_s"] = round(time.time() - started, 2)
    return out


def _gemini_first(
    audio,
    *,
    sample_rate: int = 16000,
    wake_name: str = "",
    _retry_stale_connection: bool = True,
    early: bool = False,
    backup: bool = True,
) -> dict:
    """Gemini's transcription; when it cannot answer, the other ear (`backup`) - unless
    the other ear is already listening (two ears), or this is an early request, which
    asks once and stops there: the sentence itself will ask again if it has to."""
    import time

    def second_ear(wav, wake, timeout_s, reason, source, latency_s):
        if early or not backup:
            return {"ok": False, "text": "", "reason": reason, "source": source,
                    "latency_s": latency_s}
        return _second_ear(wav, wake, timeout_s, reason, source, latency_s)

    request_started = time.time()
    if not available():
        if enabled() and openai_available() and not early:
            return _openai_transcribe(
                _wav_bytes(audio, sample_rate), wake_name=wake_name, timeout_s=8.0)
        return {"ok": False, "text": "", "reason": "cloud_stt_unavailable"}
    try:
        key = keystore.get_api_key("gemini")
        if not key:
            return {"ok": False, "text": "", "reason": "no_gemini_key"}

        global _INTERACTIONS_DISABLED_UNTIL

        t0 = time.time()
        wav = _wav_bytes(audio, sample_rate)
        request_timeout = _timeout_for(wav)
        if time.time() < _KEY_PAUSED_UNTIL:
            # The key's monthly cap was answered minutes ago: straight to the second ear.
            return second_ear(wav, wake_name, request_timeout, "gemini_spend_cap", "skipped", 0.0)
        model = _model()
        if not model:
            # Every transcription model is resting (this minute's or today's allowance,
            # busy): nothing is sent; the second ear or the local recogniser hears it.
            return second_ear(wav, wake_name, request_timeout, "gemini_models_resting", "skipped", 0.0)
        audio_b64 = base64.b64encode(wav).decode("ascii")
        client = _http_client()
        # generateContent first. Measured on the same 3.9s clip, three runs each:
        # generateContent 0.95-1.32s, interactions 4.87-5.07s, identical transcript.
        # The Interactions endpoint ignores thinkingConfig and burns ~665 thought
        # tokens on a task with nothing to reason about. It stays as the fallback.
        if _PREFER_GENERATE_CONTENT or time.time() < _INTERACTIONS_DISABLED_UNTIL:
            # A spent / busy / missing model: the next transcription model hears the
            # same audio (a free key's day on one model must not cost speech) - and what
            # the refusal said is remembered, so the next sentence does not ask it first.
            resp, model, kind = _hear(client, key=key, audio_b64=audio_b64, wake_name=wake_name,
                                      timeout_s=request_timeout, started=t0, count_slow=not early)
            source = "generateContent"
            if resp.status_code != 200 and (
                    kind in _SAME_ON_ANY_ENDPOINT or resp.status_code in _OVERLOADED_STATUS
                    or time.time() < _INTERACTIONS_DISABLED_UNTIL):
                # The other endpoint would say the same (the key's quota, a busy model),
                # or is known to be gone: a refusal is never read as an empty transcript.
                return second_ear(wav, wake_name, request_timeout,
                                   f"generate_{resp.status_code}_{kind or 'refused'}",
                                   source, round(time.time() - t0, 2))
            # Symmetric fallback: making generateContent primary must not remove the
            # second chance the interactions-first order used to provide.
            if resp.status_code != 200:
                first_status = resp.status_code
                resp = _post_interactions(
                    client,
                    key=key,
                    model=model,
                    audio_b64=audio_b64,
                    wake_name=wake_name,
                    timeout_s=request_timeout,
                )
                source = "interactions"
                if resp.status_code != 200:
                    if resp.status_code in {400, 404, 405}:
                        _INTERACTIONS_DISABLED_UNTIL = time.time() + _INTERACTIONS_DISABLE_S
                    return second_ear(
                        wav, wake_name, request_timeout,
                        f"generate_{first_status}_interactions_{resp.status_code}",
                        source, round(time.time() - t0, 2))
        else:
            resp = _post_interactions(
                client,
                key=key,
                model=model,
                audio_b64=audio_b64,
                wake_name=wake_name,
                timeout_s=request_timeout,
            )
            source = "interactions"
            if resp.status_code != 200:
                first_status = resp.status_code
                if first_status in {400, 404, 405}:
                    _INTERACTIONS_DISABLED_UNTIL = time.time() + _INTERACTIONS_DISABLE_S
                resp = _post_generate_content(
                    client,
                    key=key,
                    model=model,
                    audio_b64=audio_b64,
                    wake_name=wake_name,
                    timeout_s=request_timeout,
                )
                source = "generateContent"
                if resp.status_code != 200:
                    return second_ear(
                        wav, wake_name, request_timeout,
                        f"interactions_{first_status}_generate_{resp.status_code}",
                        source, round(time.time() - t0, 2))

        raw_text = _extract_interaction_text(resp.json()) if source == "interactions" else _extract_text(resp.json())
        language, text = _tagged_transcript(raw_text)
        return {
            "ok": True,
            "text": text,
            "reason": "ok",
            "source": source,
            "model": model,
            "language": language,
            "latency_s": round(time.time() - t0, 2),
        }
    except Exception as exc:  # noqa: BLE001
        # A request that only ran out of time leaves the shared client alone: closing it
        # also ended whatever else was in flight on it - an early request timing out took
        # the sentence's own request down with it (review, 2026-11-11). A broken
        # connection still gets a new client.
        used = locals().get("client")
        if used is not None and "timeout" not in type(exc).__name__.lower():
            _discard_http_client(used)
        # The class name alone ("ValueError") named nothing that could be acted on.
        detail = str(exc).strip().splitlines()[0][:120] if str(exc).strip() else ""
        kind = type(exc).__name__
        reason = f"{kind}: {detail}" if detail else kind
        # Match the class, not the formatted reason: adding the message to `reason`
        # silently stopped the stale-connection retry from ever firing.
        if _retry_stale_connection and kind in {
            "ConnectError", "ReadError", "WriteError", "RemoteProtocolError",
        }:
            retried = _gemini_first(
                audio,
                sample_rate=sample_rate,
                wake_name=wake_name,
                _retry_stale_connection=False,
                early=early,
                backup=backup,
            )
            retried["reconnected"] = True
            retried["latency_s"] = round(time.time() - request_started, 2)
            return retried
        # A timeout or a broken connection is the common shape of 「Gemini cannot
        # answer right now」, and it used to skip the second ear entirely because it
        # left through the exception path instead of a status code.
        return second_ear(_wav_bytes(audio, sample_rate), wake_name, 0.0, reason,
                           "exception", round(time.time() - request_started, 2))
