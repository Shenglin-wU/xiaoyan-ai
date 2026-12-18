"""TTS Manager (任務-FB §十) — the speak pipeline.

    display_text → speakable_text (short, persona voice)
                 → sentence chunks (full clauses, never word-by-word)
                 → SAPI at the user's rate
                 → ordered wav queue the frontend plays back-to-back

It NEVER feeds the full article / markdown / URLs / hashtags / source lists into
TTS, and never synthesizes a token at a time. plan() is pure (no audio) so it is
testable offline; synthesize_queue() actually produces the wavs (Windows only).
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from app.agent import voice_response_planner as vrp
from app.voice import prosody, speech_chunker
from app.voice import voice_settings as vs


def plan_emotion(*, status: str = "", emotion: str = "", tone_metadata: Any = None) -> str:
    """Pick a spoken emotion (§六): natural/lively when the task succeeded and the
    context is light; calm/serious for failures, confirmations, or risky/heavy
    contexts (humour & liveliness automatically suppressed). Returns one of
    neutral | friendly | happy | serious | urgent."""
    if emotion:
        return emotion
    tone = tone_metadata or {}
    if tone.get("user_mood") == "urgent":
        return "urgent"
    if tone.get("risk_level") == "high" or status in ("失敗", "failed", "等待確認",
                                                       "waiting_confirmation", "partial"):
        return "serious"
    if status in ("完成", "done", "completed"):
        return "happy" if tone.get("humor_suitable") else "friendly"
    return "neutral"


def plan(display_text: str, *, speakable_text: str = "", settings: Any = None,
         max_sentences: int = 3, status: str = "", emotion: str = "",
         tone_metadata: Any = None, verbatim: bool = False) -> dict[str, Any]:
    """Build the spoken plan WITHOUT synthesizing audio. Returns
    {speakable_text, chunks, sapi_rate, rate, speed, emotion, read_article}.

    verbatim=True (朗讀「全念」): the caller already prepared the full, speech-cleaned text
    (read_aloud.speak_text) — synthesize it AS-IS, only split into clauses for smooth
    streaming; NEVER cap the length (no to_speakable truncation). This is what makes a long
    reply read from start to finish instead of stopping after 2–3 sentences.

    verbatim=False (legacy short speakable): derive a 1–3 sentence speakable from the reply.
    Default rate is ~1.1–1.2 (§六)."""
    s = vs.load(settings)
    if verbatim:
        spoken = (speakable_text or display_text or "").strip()
    else:
        max_s = 2 if s.get("response_length") == "brief" else max_sentences
        spoken = (speakable_text or "").strip() or vrp.to_speakable(display_text or "", max_sentences=max_s)
        spoken = vrp.to_speakable(spoken, max_sentences=max_s)
    chunks = speech_chunker.chunk(spoken)
    return {
        "speakable_text": spoken,
        "chunks": chunks,
        "rate": s["speech_rate"],
        "speed": s["speech_rate"],
        "sapi_rate": prosody.rate_to_sapi(s["speech_rate"]),
        "emotion": plan_emotion(status=status, emotion=emotion, tone_metadata=tone_metadata),
        "read_article": bool(s.get("read_article_aloud")),
    }


def prewarm() -> dict[str, Any]:
    """Run ONE real synthesis so the FIRST user reply isn't hit by the ~18s cold start
    (the model's first inference JITs/initialises the synth path — loading the model alone
    doesn't). Warms the SAME path the speak endpoints use: the MeloTTS daemon for melotts,
    else the provider one-shot. Best-effort; honest no-op when no provider. Run in a thread."""
    try:
        from app import voice as voicemod

        provider = voicemod.select_tts()
        if provider is None:
            return {"ok": False, "reason": "no_tts_provider"}
        name = getattr(provider, "name", "")
        # melotts goes through the persistent daemon (what /voice/speak/stream uses) — warm
        # THAT, not the provider one-shot, or the daemon stays cold and the first reply lags.
        if name == "melotts":
            from app import paths
            from app.voice.tts import melo_daemon_client

            if melo_daemon_client.available():
                paths.ensure_dirs()
                res = melo_daemon_client.synthesize(
                    "你好。", str(paths.ARTIFACTS_PATH / "tts_prewarm.wav"), speed=1.0)
                return {"ok": bool(res.get("ok")), "provider": "melotts",
                        "bytes": res.get("bytes", 0)}
        try:
            res = provider.synthesize("你好。", speed=1.0)
        except TypeError:
            res = provider.synthesize("你好。")
        return {"ok": True, "provider": name, "bytes": res.get("bytes", 0)}
    except Exception as e:  # noqa: BLE001 — prewarm must never break startup
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def diagnose() -> dict[str, Any]:
    """Return the one registry's honest provider state without synthesizing audio."""
    from app.voice import tts_provider_registry

    status = tts_provider_registry.status()
    selected = status.get("selected")
    return {
        "available": bool(selected),
        "selected": selected,
        "providers": status.get("providers") or [],
        "priority": status.get("priority") or [],
        "reason": "ok" if selected else "no_tts_provider",
    }


def synthesize_clause(provider: Any, text: str, plan: dict[str, Any], *,
                      suffix: str = "") -> dict[str, Any]:
    """Synthesize one full clause with whatever hints the provider understands.

    The ONE place that knows how to call a TTS provider. There were two: this one,
    which passes rate/emotion/speed and falls back on TypeError, and a copy in the
    voice API that passed only `speed` - a name no provider in the tree accepts -
    and logged the resulting TypeError as 「TTS synthesis failed」. Windows SAPI is
    the only installed provider, so every spoken reply in the product failed, while
    the startup prewarm (which does fall back) reported the voice as working.
    """
    from app import paths
    from app.voice.tts import melo_daemon_client

    paths.ensure_dirs()
    if getattr(provider, "name", "") == "melotts" and melo_daemon_client.available():
        import datetime

        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        out = str(paths.ARTIFACTS_PATH / f"speak_{stamp}{suffix}.wav")
        res = melo_daemon_client.synthesize(text, out, speed=plan.get("speed", 1.0))
        if res.get("ok"):
            return {"text": text, "artifact_path": res["out"],
                    "bytes": res.get("bytes", 0), "provider": "melotts"}
        # fall through to the ordinary provider call rather than failing outright
    rate = plan.get("sapi_rate", 0)
    try:
        res = provider.synthesize(text, rate=rate, emotion=plan.get("emotion", "neutral"),
                                  speed=plan.get("speed"))
    except TypeError:
        res = provider.synthesize(text, rate=rate)
    return {"text": text, "artifact_path": res.get("artifact_path"),
            "bytes": res.get("bytes", 0),
            "provider": res.get("provider", getattr(provider, "name", ""))}


def _synth_one(provider: Any, text: str, p: dict[str, Any]) -> dict[str, Any]:
    return synthesize_clause(provider, text, p)


def synthesize_queue(display_text: str, *, speakable_text: str = "", settings: Any = None,
                     provider: Any = None, max_sentences: int = 3, status: str = "",
                     emotion: str = "", tone_metadata: Any = None) -> dict[str, Any]:
    """Produce an ordered list of wav artifacts, one per clause, at the user's rate.

    Each chunk is a full clause synthesized in one call (no re-init per word).
    Returns {available, speakable_text, rate, sapi_rate, emotion,
    segments:[{text,artifact_path,bytes}], reason}. Honest when no provider is
    available — never a fake/empty success."""
    if provider is None:
        from app import voice

        provider = voice.select_tts()
    p = plan(display_text, speakable_text=speakable_text, settings=settings,
             max_sentences=max_sentences, status=status, emotion=emotion,
             tone_metadata=tone_metadata)
    if provider is None:
        return {"available": False, "reason": "no_tts_provider",
                "speakable_text": p["speakable_text"], "rate": p["rate"],
                "sapi_rate": p["sapi_rate"], "emotion": p["emotion"], "segments": []}
    segments = [_synth_one(provider, text, p) for text in p["chunks"]]
    return {"available": True, "reason": "ok", "provider": getattr(provider, "name", ""),
            "speakable_text": p["speakable_text"], "rate": p["rate"],
            "sapi_rate": p["sapi_rate"], "emotion": p["emotion"], "segments": segments}


def iter_segments(display_text: str, *, speakable_text: str = "", settings: Any = None,
                  provider: Any = None, max_sentences: int = 3, status: str = "",
                  emotion: str = "", tone_metadata: Any = None):
    """Streaming pipeline (§六): yield each clause's wav AS SOON AS it is synthesized
    so the frontend can start playing the first clause while the rest are still
    being produced (buffer queue → continuous playback, no per-word stutter).

    Yields {index, total, text, artifact_path, bytes, provider}. If no provider is
    available it yields nothing (the caller checks and stays silent honestly)."""
    if provider is None:
        from app import voice

        provider = voice.select_tts()
    p = plan(display_text, speakable_text=speakable_text, settings=settings,
             max_sentences=max_sentences, status=status, emotion=emotion,
             tone_metadata=tone_metadata)
    if provider is None:
        return
    total = len(p["chunks"])
    for i, text in enumerate(p["chunks"]):
        seg = _synth_one(provider, text, p)
        seg.update({"index": i, "total": total})
        yield seg
