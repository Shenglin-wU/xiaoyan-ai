"""Voice input adapter.

The backend accepts client-provided transcripts and routes them through the same
chat/interrupt paths as typed text. Server-side STT is reported honestly and is
not faked when no backend is available.
"""

from __future__ import annotations

from concurrent import futures
from typing import Any

from app.agent import interrupt_intent
from app.interfaces.input.base import InboundMessage, InputAdapter
from app.voice import acceptance

INTERRUPT_KEYWORDS = (
    "停", "停止", "取消", "先不要", "先不要發", "不要發", "不要送出",
    "等一下", "暫停",
)


def _wake_name() -> str:
    from app.voice import wake_names

    return wake_names.configured_name()


def stt_status() -> dict:
    """Honest server-side STT availability."""
    from app.voice.stt import registry as stt_registry
    from app.voice.wakeword import default_detector

    status = stt_registry.status()
    providers = list(status.get("providers") or [])
    server_available = any(p.get("available") for p in providers)
    return {
        "server_stt_available": server_available,
        "server_stt_enabled": server_available,
        "providers": providers,
        "runtime": status.get("runtime") or {},
        "local_model": status.get("local_model") or {},
        "decision_owner": status.get("decision_owner"),
        "wakeword": default_detector().capabilities(),
        "client_speech_supported_hint": "use_browser_web_speech_api",
        "interrupt_keywords": list(INTERRUPT_KEYWORDS),
        "honest_note": "伺服器不會假裝聽到聲音；沒有 STT 後端時只接受客戶端逐字稿。",
    }


# A local transcription is worth waiting for when the alternative is no transcript
# at all. Kept well under the caller's own patience.
LOCAL_STT_BUDGET_S = 20.0


def transcribe_audio(audio: bytes, *, language: str = "zh-TW", filename: str = "audio.webm",
                     content_type: str = "audio/webm") -> dict:
    from app.agent import language as language_guard
    from app.voice.stt import registry as stt_registry
    from app.voice import candidate_ranker

    language = stt_registry.normalize_language(language)
    providers = stt_registry.available_providers()
    if not providers:
        return {"ok": False, "reason": "no_stt_backend",
                "message": "目前沒有可用的伺服器 STT 後端。"}

    def invoke(prov):
        try:
            res = prov.transcribe(audio, language=language, filename=filename,
                                  content_type=content_type)
        except TypeError:
            res = prov.transcribe(audio, language=language)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "text": "", "reason": type(e).__name__,
                    "provider": prov.name, "candidates": []}
        result = dict(res or {})
        # Whisper transcribes Mandarin into SIMPLIFIED characters, and every rule that
        # then reads the transcript — 停, wake names, skills, task classification — is
        # written in Traditional. 「帮我」 simply never matches 「幫我」. Converting once
        # here covers every provider, using the single definition in agent.language;
        # a provider-by-provider fix would have been four copies that drift.
        text = str(result.get("text") or result.get("content") or "").strip()
        if text:
            text = language_guard.to_zh_hant(text)
            result["text"] = text
            if result.get("content"):
                result["content"] = text
        candidates = [dict(c, text=language_guard.to_zh_hant(str(c.get("text") or "")))
                      for c in (result.get("candidates") or [])]
        if text and not candidates:
            candidates = [{"text": text,
                           "confidence": float(result.get("confidence") or 0.5),
                           "language": result.get("language") or language,
                           "source": result.get("source") or result.get("provider") or prov.name}]
        return {**result, "ok": bool(result.get("ok", bool(text))), "text": text,
                "provider": result.get("provider") or prov.name,
                "source": result.get("source") or result.get("provider") or prov.name,
                "candidates": candidates}

    def race(pool_providers, budget: float) -> list[dict]:
        out: list[dict] = []
        if not pool_providers:
            return out
        pool = futures.ThreadPoolExecutor(max_workers=len(pool_providers),
                                          thread_name_prefix="voice-api-stt")
        try:
            submitted = {pool.submit(invoke, provider): provider
                         for provider in pool_providers}
            try:
                for future in futures.as_completed(submitted, timeout=budget):
                    out.append(future.result())
            except futures.TimeoutError:
                for future, provider in submitted.items():
                    if not future.done():
                        future.cancel()
                        out.append({"ok": False, "text": "", "candidates": [],
                                    "provider": provider.name, "source": provider.name,
                                    "reason": "timeout"})
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        return out

    def usable(items: list[dict]) -> list[dict]:
        return [dict(candidate)
                for result in items
                for candidate in (result.get("candidates") or [])
                if str((candidate or {}).get("text") or "").strip()]

    # Local Whisper is the OFFLINE path, not a competitor in the fast race. It reloads
    # the model per call — measured at 5.3s for a short clip on this machine — so it can
    # never win a 3.5s race, and racing it would burn a full model load on every single
    # utterance for a result that is always discarded. Cloud first, unchanged; local only
    # when nothing else produced a transcript, and then with room to actually finish.
    remote = [p for p in providers if p.name != "local_stt"]
    local = [p for p in providers if p.name == "local_stt"]
    results = race(remote, 3.5) if remote else []
    candidates = usable(results)
    if not candidates and local:
        results += race(local, LOCAL_STT_BUDGET_S)
        candidates = usable(results)
    ranked = candidate_ranker.rank_candidates(candidates) if candidates else None
    if ranked is None:
        reasons = [str(item.get("reason") or "failed") for item in results]
        return {"ok": False, "reason": "all_stt_backends_failed",
                "provider_results": results, "fallback_reason": ",".join(reasons[:4])}
    return {
        "ok": True,
        "transcript": ranked.normalized_transcript,
        "text": ranked.normalized_transcript,
        "confidence": ranked.confidence,
        "language": ranked.language,
        "provider": ranked.source,
        "candidates": candidates,
        "provider_results": results,
    }


def route_utterance(transcript: str, *, conversation_id: str, confidence: float = 1.0,
                    needs_wakeword: bool = True, wake_name: str | None = None) -> dict:
    """Route a spoken transcript as interrupt, command, needs_wakeword, or empty."""
    from app.voice.wakeword.transcript_detector import detect as wake_detect

    t = (transcript or "").strip()
    if not t:
        return {"route": "empty", "reason": "empty_transcript", "command": ""}

    compact = "".join(t.split())
    concise_interrupt = compact in {
        "停", "停止", "取消", "先不要", "先不要發", "不要發", "不要送出",
        "等一下", "暫停",
    }
    active_wake_name = (wake_name or _wake_name()).strip() or "小言"
    cls = classify_voice_interrupt(t, confidence=confidence) if concise_interrupt else {}
    if cls.get("is_interrupt"):
        return {"route": "interrupt", "command": t, "interrupt": cls,
                "conversation_id": conversation_id, "confidence": confidence}

    wake = wake_detect(t, wake_words=[active_wake_name])
    if needs_wakeword and not wake["triggered"]:
        nm = active_wake_name
        return {"route": "needs_wakeword", "command": "", "heard": t,
                "message": f"請先叫我「{nm}」，我才會開始處理指令。"}
    command = wake["command"] if wake["triggered"] else t
    if not command:
        return {"route": "wakeword_only", "command": "", "wake_matched": wake.get("matched")}
    decision = acceptance.decide(
        command,
        wake_name=active_wake_name,
        active_conversation=not needs_wakeword,
        wake_matched=bool(wake["triggered"]),
        avg_logprob=0.0,
        no_speech_prob=0.0,
        confidence=confidence,
    )
    base = {
        "command": decision.text,
        "heard": t,
        "wake_triggered": wake["triggered"],
        "conversation_id": conversation_id,
        "confidence": confidence,
        "voice_decision": {
            "status": decision.status,
            "reason": decision.reason,
            "text": decision.text,
            "confidence": decision.confidence,
        },
        "reason": decision.reason,
    }
    if decision.status == "accepted":
        cls = classify_voice_interrupt(command, confidence=confidence)
        if cls.get("is_interrupt"):
            return {"route": "interrupt", "command": command, "interrupt": cls,
                    "conversation_id": conversation_id, "confidence": confidence,
                    "voice_decision": base["voice_decision"]}
        return {"route": "command", **base}
    if decision.status == "needs_confirmation":
        return {"route": "needs_confirmation", **base}
    return {"route": "rejected_transcript", **base}


def classify_voice_interrupt(transcript: str, *, confidence: float = 1.0) -> dict:
    t = (transcript or "").strip()
    if not t:
        return {"is_interrupt": False, "kind": None, "reason": "empty_transcript",
                "modality": "voice", "confidence": confidence}
    res = dict(interrupt_intent.classify(t))
    res["modality"] = "voice"
    res["confidence"] = confidence
    res["content"] = t
    return res


class VoiceInput(InputAdapter):
    modality = "voice"

    @property
    def enabled(self) -> bool:  # type: ignore[override]
        from app.voice.stt import registry as stt_registry

        return bool(stt_registry.available_providers())

    def capabilities(self) -> dict:
        available = self.enabled
        wake_name = _wake_name()
        return {"modality": "voice", "enabled": available,
                "wake_words": [wake_name],
                "interrupt_keywords": list(INTERRUPT_KEYWORDS),
                "reason": (
                    "伺服器 STT 可用；仍需使用者授權麥克風。"
                    if available else
                    "伺服器 STT 尚未可用；可使用前端 Web Speech 逐字稿。"
                )}

    def to_inbound(self, raw: Any, *, language: str = "zh-TW", **kw) -> InboundMessage:
        res = transcribe_audio(raw, language=language) if isinstance(raw, (bytes, bytearray)) \
            else {"ok": False, "reason": "not_audio"}
        if not res.get("ok"):
            raise NotImplementedError(
                f"server voice input unavailable: {res.get('reason', 'no_stt_backend')}")
        return InboundMessage(modality="voice", content=res["transcript"],
                              confidence=res.get("confidence", 1.0))
