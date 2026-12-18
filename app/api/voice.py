"""Voice input, voice reply, and voice-interrupt API."""

from __future__ import annotations

import datetime
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from app.api import quality as api_quality
from app.agent import confirmation, interrupt_controller
from app.interfaces.input import voice_input
from app.logging_setup import get_logger
from app.voice import runtime as voice_runtime

logger = get_logger("app.api.voice")
api = APIRouter(prefix="/api")


class VoiceSubmitCheckRequest(BaseModel):
    transcript: str = ""
    conversation_id: str = ""
    confidence: float = 0.0
    needs_wakeword: bool = False


class VoiceInterruptRequest(BaseModel):
    transcript: str
    conversation_id: str
    confidence: float = 1.0


class VoiceConfigRequest(BaseModel):
    standby: bool | None = None
    continuous: bool | None = None
    voice_reply: bool | None = None
    night_mute: bool | None = None
    save_recording: bool | None = None
    allow_background_wakeword: bool | None = None
    voice_auto_submit: bool | None = None
    wakeword: str | None = None


class VoiceActivityRequest(BaseModel):
    kind: str                     # recording / speaking
    active: bool
    source: str = ""              # orb / web / server


class EchoCheckRequest(BaseModel):
    text: str


class MicAuthRequest(BaseModel):
    authorized: bool = True


class SpeakRequest(BaseModel):
    text: str
    conversation_id: str | None = None
    capture_mode: str | None = None


class VoiceUtteranceRequest(BaseModel):
    transcript: str
    conversation_id: str
    confidence: float = 1.0
    utterance_id: str = ""


class VoiceTtsSelfTestRequest(BaseModel):
    text: str = "小言語音測試。"


class VoiceCalibrationRequest(BaseModel):
    noise_rms: list[float] = []
    speech_rms: list[float] = []


class AzureSttByokRequest(BaseModel):
    key: str
    region: str


_PENDING_CONFIRM_WORDS = {"ok", "yes", "好", "好的", "可以", "確認", "確定", "繼續",
                          "繼續吧", "就用這個", "用這個", "對", "是"}
_PENDING_CANCEL_WORDS = {"取消", "不要", "先不要", "不用", "不用了", "不要執行"}


def _compact_reply(text: str) -> str:
    return "".join((text or "").strip().strip("。！!？?，,、. ").split()).lower()


def _pending_confirmation_voice_reply(transcript: str, *, needs_wakeword: bool) -> str:
    """Return a safe pending-confirmation reply extracted from a voice transcript.

    Short confirmation words are easy for STT to mark low-confidence. If a real
    pending confirmation exists, an exact short reply should still reach the
    router. This does not apply to general commands.
    """
    from app.voice.wakeword.transcript_detector import detect

    t = (transcript or "").strip()
    if not t:
        return ""
    configured_wake = str(voice_runtime.settings().get("wakeword") or "").strip()
    wake_words = [configured_wake] if configured_wake else None
    wake = detect(t, wake_words=wake_words)
    if needs_wakeword and not wake.get("triggered"):
        return ""
    command = (wake.get("command") if wake.get("triggered") else t) or ""
    compact = _compact_reply(command)
    if compact in _PENDING_CONFIRM_WORDS:
        return "確認"
    if compact in _PENDING_CANCEL_WORDS:
        return "取消"
    # Then the one reader of a short yes / no (「好喔」, 「算了」 were not in the two sets).
    from app.agent import confirmation_resolver

    said = confirmation_resolver.short_answer(command)
    return "確認" if said == "yes" else "取消" if said == "no" else ""


@api.get("/voice/runtime")
def voice_runtime_status() -> dict:
    return {"ok": True, **voice_runtime.status()}


@api.get("/voice/diagnostics")
def voice_diagnostics() -> dict:
    """One endpoint for field-testing voice readiness after long standby."""
    try:
        from app.interfaces.input import voice_input as vi

        stt = vi.stt_status()
    except Exception as e:  # noqa: BLE001
        stt = {"server_stt_available": False, "reason": f"{type(e).__name__}: {e}"}
    try:
        from app.voice import tts_manager

        tts = tts_manager.diagnose()
    except Exception as e:  # noqa: BLE001
        tts = {"available": False, "reason": f"{type(e).__name__}: {e}"}
    try:
        from app.voice import latency_metrics

        tts_latency = latency_metrics.response_summary()
    except Exception as e:  # noqa: BLE001
        tts_latency = {"response_count": 0, "reason": f"{type(e).__name__}: {e}"}
    try:
        from app.runtime import keepalive

        keep = keepalive.status()
    except Exception as e:  # noqa: BLE001
        keep = {"running": False, "last_error": f"{type(e).__name__}: {e}"}
    rt = voice_runtime.status()
    return {
        "ok": True,
        "runtime": rt,
        "stt": stt,
        "tts": tts,
        "tts_latency": tts_latency,
        "keepalive": keep,
        "checks": {
            "can_accept_transcripts": True,
            "server_stt_enabled": bool(rt.get("server_stt_enabled")),
            "voice_reply_enabled": bool(rt.get("settings", {}).get("voice_reply", True)),
            "keepalive_running": bool(keep.get("running")),
        },
    }


@api.get("/voice/stt/configuration")
def voice_stt_configuration() -> dict:
    from app.voice.stt import registry
    from app.voice.stt.credentials import status as credential_status

    return {"ok": True, "credential": credential_status(), **registry.status()}


@api.post("/voice/stt/internal-byok")
def voice_stt_internal_byok(req: AzureSttByokRequest) -> dict:
    """Internal-test-only Azure BYOK stored in Windows Credential Manager."""
    import re

    from app.voice.stt.credentials import save_key, save_region, status as credential_status

    region = str(req.region or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9-]{2,32}", region):
        return {"ok": False, "reason": "invalid_azure_region"}
    try:
        save_key(req.key)
        save_region(region)
    except (PermissionError, RuntimeError, ValueError) as exc:
        return {"ok": False, "reason": str(exc)}
    return {"ok": True, "credential": credential_status(), "region": region}


@api.delete("/voice/stt/internal-byok")
def voice_stt_internal_byok_delete() -> dict:
    from app.voice.stt.credentials import delete_key, internal_byok_enabled

    if not internal_byok_enabled():
        return {"ok": False, "reason": "internal_byok_disabled"}
    try:
        delete_key()
    except RuntimeError as exc:
        return {"ok": False, "reason": str(exc)}
    return {"ok": True}


@api.post("/voice/tts-self-test")
def voice_tts_self_test(req: VoiceTtsSelfTestRequest) -> dict:
    """Play one short desktop TTS sample and record diagnostic-only timing.

    This deliberately does not use ``physical_mic`` as the capture mode. Formal
    release evidence must come from a real microphone command; this endpoint is
    only for quickly proving whether the local speaker/TTS queue can start.
    """
    text = (req.text or "").strip() or "小言語音測試。"
    text = text[:80]
    started = time.perf_counter()
    try:
        from app.orb import voice_out
        from app.voice import latency_metrics
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "reason": "voice_stack_import_failed",
            "detail": f"{type(exc).__name__}: {str(exc)[:160]}",
        }

    started_flag = {"value": False}

    def on_started() -> None:
        started_flag["value"] = True
        latency_metrics.record_response(
            response_to_tts_ms=max(0.0, time.perf_counter() - started) * 1000,
            capture_mode="desktop_tts_self_test",
            reason="ok",
        )

    if not voice_out.is_enabled():
        latency_metrics.record_response(
            success=False,
            capture_mode="desktop_tts_self_test",
            reason="voice_output_disabled",
        )
        return {"ok": False, "reason": "voice_output_disabled"}

    queued = voice_out.speak(text, on_started=on_started)
    if not queued:
        latency_metrics.record_response(
            success=False,
            capture_mode="desktop_tts_self_test",
            reason="tts_not_queued",
        )
        return {"ok": False, "reason": "tts_not_queued"}

    deadline = time.perf_counter() + 8.0
    while time.perf_counter() < deadline:
        if started_flag["value"]:
            return {
                "ok": True,
                "reason": "started",
                "capture_mode": "desktop_tts_self_test",
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "formal_evidence": False,
            }
        time.sleep(0.05)

    latency_metrics.record_response(
        success=False,
        capture_mode="desktop_tts_self_test",
        reason="tts_start_timeout",
    )
    return {
        "ok": False,
        "reason": "tts_start_timeout",
        "capture_mode": "desktop_tts_self_test",
        "formal_evidence": False,
    }


@api.post("/voice/runtime/configure")
def voice_runtime_configure(req: VoiceConfigRequest) -> dict:
    changes = {k: v for k, v in req.model_dump().items() if v is not None}
    return {"ok": True, "settings": voice_runtime.configure(**changes)}


@api.post("/voice/calibration")
def voice_calibration(req: VoiceCalibrationRequest) -> dict:
    return {"ok": True, "calibration": voice_runtime.calibration_report(
        noise_rms=req.noise_rms, speech_rms=req.speech_rms)}


@api.post("/voice/runtime/mic-auth")
def voice_mic_auth(req: MicAuthRequest) -> dict:
    voice_runtime.get().authorize_mic(req.authorized)
    return {"ok": True, **voice_runtime.status()}


@api.post("/voice/runtime/activity")
def voice_activity(req: VoiceActivityRequest) -> dict:
    """A client reports that it started or stopped recording or speaking, so the
    voice state is the real one (正在聆聽 / 正在回覆), not just a label."""
    voice_runtime.mark_activity(req.kind, req.active, source=req.source[:16])
    snap = voice_runtime.get().snapshot()
    return {"ok": True, "state": snap["state"], "activity": snap["activity"]}


@api.post("/voice/runtime/echo")
def voice_echo_check(req: EchoCheckRequest) -> dict:
    """Whether a transcript is 小言's own recent speech from THIS process - a routine
    report spoken by the server reaches the orb's microphone, and the orb only knows
    what it said itself."""
    from app.orb import voice_out

    return {"ok": True, "echo": bool(voice_out.is_recent_echo(req.text or ""))}


@api.post("/voice/runtime/microphone/reselect")
def voice_microphone_reselect() -> dict:
    from app.orb.voice_native import NativeVoice

    instance = NativeVoice._instance
    if instance is None:
        return {"ok": False, "reason": "native_voice_not_running"}
    instance.reset_microphone_selection()
    return {"ok": True, "status": "microphone_reselection_requested"}


@api.post("/voice/runtime/standby")
def voice_standby(enable: bool = True) -> dict:
    sess = voice_runtime.get()
    res = sess.enable_standby() if enable else sess.disable_standby()
    return {"ok": res.get("ok", True), **voice_runtime.status()}


@api.get("/voice/capabilities")
def voice_capabilities() -> dict:
    return {"ok": True, **voice_input.stt_status()}


@api.get("/voice/standby-service/status")
def standby_service_status() -> dict:
    from app.voice import standby_runtime

    return {"ok": True, **standby_runtime.status()}


@api.post("/voice/standby-service/enable")
def standby_service_enable() -> dict:
    """Turn on local background standby voice when the local engine is available."""
    from app.voice import standby_runtime

    res = standby_runtime.enable()
    return {"ok": bool(res.get("started")), **res}


@api.post("/voice/standby-service/disable")
def standby_service_disable() -> dict:
    from app.voice import standby_runtime

    return {"ok": True, **standby_runtime.disable()}


def _synth_one(provider, text: str, plan: dict, *, suffix: str = ""):
    """Synthesize one clause. Returns (wav_path, provider_name) or (None, name).

    Delegates to the single caller in tts_manager. This used to be a second copy
    that passed `speed=` - a keyword no provider accepts - so every spoken reply
    raised TypeError and was logged as a synthesis failure.
    """
    from app.voice import tts_manager

    try:
        one = tts_manager.synthesize_clause(provider, text, plan, suffix=suffix)
        return one["artifact_path"], one.get("provider", provider.name)
    except Exception as e:  # noqa: BLE001
        logger.warning("TTS synthesis failed: %s", e)
        return None, provider.name


_API_TTS_CAPTURE_MODES = {
    "api_speak",
    "api_speak_stream",
    "web_tts",
    "desktop_tts",
    "remote_tts",
    "typed",
}


def _tts_capture_mode(req: SpeakRequest, *, default: str) -> str:
    """Return a bounded TTS metrics source label.

    `physical_mic` is intentionally recorded only by the native desktop voice
    path. The HTTP speak endpoints may be called by web, remote, or tests, so
    they keep diagnostic labels but cannot create formal physical evidence.
    """
    raw = str(req.capture_mode or "").strip().lower()
    if raw in _API_TTS_CAPTURE_MODES:
        return raw[:40]
    return default


@api.post("/voice/speak")
def voice_speak(req: SpeakRequest):
    text = (req.text or "").strip()
    if not text:
        return JSONResponse({"ok": False, "reason": "empty_text"})
    if not voice_runtime.settings().get("voice_reply", True):
        return JSONResponse({"ok": False, "reason": "voice_reply_disabled"})

    started = time.perf_counter()
    from app import voice as voicemod
    from app.voice import latency_metrics, tts_manager
    capture_mode = _tts_capture_mode(req, default="api_speak")

    provider = voicemod.select_tts()
    if provider is None:
        latency_metrics.record_response(
            success=False, capture_mode=capture_mode, reason="no_tts_provider")
        return JSONResponse({"ok": False, "reason": "no_tts_provider"})
    plan = tts_manager.plan(text, speakable_text=text, verbatim=True)
    out_path, provider_name = _synth_one(provider, plan["speakable_text"], plan)
    if out_path is None:
        latency_metrics.record_response(
            success=False, capture_mode=capture_mode, reason="synthesis_failed")
        return JSONResponse({"ok": False, "reason": "synthesis_failed"})
    latency_metrics.record_response(
        response_to_tts_ms=max(0.0, time.perf_counter() - started) * 1000,
        success=True, capture_mode=capture_mode, reason="ok")
    try:
        data = Path(out_path).read_bytes()
    except Exception:  # noqa: BLE001
        latency_metrics.record_response(
            success=False, capture_mode=capture_mode, reason="audio_unreadable")
        return JSONResponse({"ok": False, "reason": "audio_unreadable"})
    return Response(content=data, media_type="audio/wav",
                    headers={"X-TTS-Provider": provider_name})


@api.post("/voice/speak/stream")
def voice_speak_stream(req: SpeakRequest):
    import base64
    import json as _json

    def _sse(obj: dict) -> str:
        return "data: " + _json.dumps(obj, ensure_ascii=False) + "\n\n"

    def gen():
        text = (req.text or "").strip()
        if not text:
            yield _sse({"event": "error", "reason": "empty_text"}); return
        if not voice_runtime.settings().get("voice_reply", True):
            yield _sse({"event": "error", "reason": "voice_reply_disabled"}); return
        started = time.perf_counter()
        from app import voice as voicemod
        from app.voice import latency_metrics, tts_manager
        capture_mode = _tts_capture_mode(req, default="api_speak_stream")

        provider = voicemod.select_tts()
        if provider is None:
            latency_metrics.record_response(
                success=False, capture_mode=capture_mode, reason="no_tts_provider")
            yield _sse({"event": "error", "reason": "no_tts_provider"}); return
        plan = tts_manager.plan(text, speakable_text=text, verbatim=True)
        clauses = [c for c in (plan["chunks"] or [plan["speakable_text"]]) if (c or "").strip()]
        total, sent = len(clauses), 0
        for i, clause in enumerate(clauses):
            path, pname = _synth_one(provider, clause, plan, suffix=f"_{i}")
            if not path:
                continue
            try:
                audio = base64.b64encode(Path(path).read_bytes()).decode("ascii")
            except Exception:  # noqa: BLE001
                continue
            sent += 1
            if sent == 1:
                latency_metrics.record_response(
                    response_to_tts_ms=max(0.0, time.perf_counter() - started) * 1000,
                    success=True, capture_mode=capture_mode, reason="ok")
            yield _sse({"event": "audio", "index": i, "total": total,
                        "provider": pname, "audio": audio})
        if sent == 0:
            latency_metrics.record_response(
                success=False, capture_mode=capture_mode, reason="no_audio_segments")
        yield _sse({"event": "end", "count": sent})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@api.post("/voice/speak/warmup")
def voice_speak_warmup() -> dict:
    from app.voice.tts import melo_daemon_client

    if not melo_daemon_client.available():
        return {"ok": False, "reason": "melotts_engine_not_installed"}
    res = melo_daemon_client.warm_up()
    return {"ok": bool(res.get("ok")), **res}


@api.post("/voice/transcribe")
async def voice_transcribe(file: UploadFile = File(...),
                           language: str = Form("zh-TW")) -> dict:
    """Transcribe uploaded audio only after microphone authorization."""
    if not voice_runtime.get().mic_authorized:
        return {"ok": False, "reason": "mic_not_authorized",
                "message": "請先授權麥克風，小言才會處理語音。"}
    audio = await file.read()
    # Transcription is slow, blocking work; run on the event loop it would stall
    # every other request, the supervisor's health probe included.
    from starlette.concurrency import run_in_threadpool

    res = await run_in_threadpool(
        voice_input.transcribe_audio,
        audio, language=language, filename=file.filename or "audio.webm",
        content_type=file.content_type or "audio/webm")
    return {"ok": res.get("ok", False), **res}


@api.post("/voice/utterance")
def voice_utterance(req: VoiceUtteranceRequest) -> dict:
    """Route a spoken transcript through interrupt/wakeword/quality gates."""
    from app.api.chat import ChatRequest, chat

    utterance_id = (req.utterance_id or "").strip() or uuid.uuid4().hex

    def run_voice_chat(command: str) -> dict:
        response = chat(ChatRequest(
            message=command,
            conversation_id=req.conversation_id,
            client_mode="voice_direct",
            request_id=f"voice-{utterance_id}",
            source="local",
        ))
        return {key: value for key, value in response.items() if key != "ok"}

    sess = voice_runtime.get()
    needs_wake = sess.needs_wakeword()
    pending_reply = _pending_confirmation_voice_reply(req.transcript, needs_wakeword=needs_wake)
    if pending_reply and confirmation.by_conversation(req.conversation_id) is not None:
        sess.open_window(req.conversation_id)
        result = run_voice_chat(pending_reply)
        return {"ok": True, "route": "pending_confirmation", "command": pending_reply,
                "heard": req.transcript, "utterance_id": utterance_id, "result": result}

    routed = voice_input.route_utterance(
        req.transcript, conversation_id=req.conversation_id,
        confidence=req.confidence, needs_wakeword=needs_wake,
        wake_name=str(voice_runtime.settings().get("wakeword") or ""))
    route = routed.get("route")

    if route == "interrupt":
        intr = interrupt_controller.handle(req.conversation_id, req.transcript,
                                           modality="voice", confidence=req.confidence,
                                           allow_new_task=True)
        return {"ok": True, "route": "interrupt", "utterance_id": utterance_id, **intr}

    if route == "command":
        command = routed["command"]
        sess.open_window(req.conversation_id)
        logger.info("voice command conv=%s wake=%s", req.conversation_id,
                    routed.get("wake_triggered"))
        result = run_voice_chat(command)
        return {"ok": True, "route": "command", "command": command,
                "utterance_id": utterance_id, "result": result}

    return {"ok": True, "utterance_id": utterance_id, **routed}


@api.post("/voice/interrupt")
def voice_interrupt(req: VoiceInterruptRequest) -> dict:
    cls = voice_input.classify_voice_interrupt(req.transcript, confidence=req.confidence)
    if not cls.get("is_interrupt"):
        return {"ok": True, "is_interrupt": False, "reason": cls.get("reason"),
                "transcript": cls.get("content", "")}
    intr = interrupt_controller.handle(req.conversation_id, req.transcript,
                                       modality="voice", confidence=req.confidence,
                                       allow_new_task=True)
    logger.info("voice interrupt conv=%s type=%s confidence=%.2f",
                req.conversation_id, intr.get("type"), req.confidence)
    return {"ok": True, **intr}


@api.post("/voice/route")
def voice_route(req: VoiceSubmitCheckRequest) -> dict:
    """The canonical voice acceptance decision, for a client that runs the turn itself.

    The browser did its own wake-word handling and then submitted every transcript
    straight to /api/chat, so the acceptance decision the native path uses - which
    turns a half-heard 幫我把… into needs_confirmation rather than an instruction -
    never ran for web voice at all. This exposes that ONE decision; it does not make
    a second one, and it does not execute the turn (the web UI needs its own
    streaming and bubbles for that).
    """
    sess = voice_runtime.get()
    routed = voice_input.route_utterance(
        req.transcript, conversation_id=req.conversation_id,
        confidence=req.confidence, needs_wakeword=req.needs_wakeword,
        wake_name=str(voice_runtime.settings().get("wakeword") or ""))
    _ = sess
    return {"ok": True, **routed}
