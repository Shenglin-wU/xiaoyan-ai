"""Single final acceptance decision for a recognized voice utterance."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.voice import candidate_ranker, transcript_filter, wake_names

VoiceDecisionStatus = Literal["accepted", "rejected", "needs_confirmation"]


@dataclass(frozen=True)
class VoiceDecision:
    status: VoiceDecisionStatus
    reason: str
    text: str
    confidence: float

    @property
    def accepted(self) -> bool:
        return self.status == "accepted"


_ACOUSTIC_REASONS = {"low_confidence", "low_audio_confidence", "likely_silence"}


def _is_bare_wake_name(text: str, wake_name: str) -> bool:
    compact = "".join(ch for ch in (text or "").casefold() if ch.isalnum())
    if not compact:
        return False
    return any(
        compact == "".join(ch for ch in alias.casefold() if ch.isalnum())
        for alias in wake_names.variants([wake_name])
    )


def decide(
    text: str,
    *,
    wake_name: str,
    active_conversation: bool,
    wake_matched: bool,
    avg_logprob: float,
    no_speech_prob: float,
    language_hint: str = "",
    candidate_gate: dict | None = None,
    confidence: float = 0.0,
    audio_duration_s: float = 0.0,
    peak: float = 0.0,
    trusted_provider: bool = False,
    owner_voice: bool = False,
) -> VoiceDecision:
    """Return exactly one final verdict and make it reusable downstream."""
    clean = (text or "").strip("！。，、？!,.?～ ")
    wake_only = bool(wake_matched and (not clean or _is_bare_wake_name(clean, wake_name)))
    if wake_only:
        # A bare wake name has no semantic content that can distinguish a
        # person from a recognizer hallucination. Require independent acoustic
        # evidence before it is allowed to leave standby.
        duration = max(0.0, float(audio_duration_s or 0.0))
        audio_peak = max(0.0, float(peak or 0.0))
        reliable_local = (
            duration >= 0.45
            and audio_peak >= 0.035
            and float(avg_logprob) >= -0.90
            and float(no_speech_prob) <= 0.30
        )
        reliable_provider = (
            bool(trusted_provider)
            and duration >= 0.35
            and audio_peak >= 0.018
            and float(confidence) >= 0.80
        )
        # The voiceprint IS independent acoustic evidence. 2026-10-09: the owner
        # called 「Friday」 four to six times in fifteen seconds, the voiceprint said
        # 0.50-0.66 (the owner) every time, and the recogniser on this computer heard
        # 「Fry Day」 at avg_lp -1.0, so each call was dropped in silence. A name is
        # short; a long stretch heard as only the name is the recogniser failing.
        reliable_owner = bool(owner_voice) and 0.25 <= duration <= 3.0
        if not (reliable_local or reliable_provider or reliable_owner):
            return VoiceDecision("rejected", "weak_wakeword_only", "", confidence)
        return VoiceDecision("accepted", "wakeword_only", "", confidence)
    if not clean:
        if wake_matched:
            return VoiceDecision("accepted", "wakeword_only", "", confidence)
        return VoiceDecision("rejected", "empty_transcript", "", confidence)

    # The voiceprint vouching for the owner outranks the guesses about a room's noise.
    if transcript_filter.looks_like_noise(clean, wake_name=wake_name, trusted_voice=bool(owner_voice)):
        return VoiceDecision("rejected", "likely_background_noise", clean, confidence)

    language = transcript_filter.mandarin_compatibility(
        clean, wake_name=wake_name, language_hint=language_hint
    )
    if not language.get("ok"):
        return VoiceDecision(
            "rejected", str(language.get("reason") or "unsupported_stt_language"),
            clean, confidence,
        )

    text_gate = transcript_filter.assess(clean, confidence=1.0, wake_name=wake_name,
                                         trusted_voice=bool(owner_voice))
    if not text_gate.get("ok"):
        reason = str(text_gate.get("reason") or "transcript_rejected")
        status: VoiceDecisionStatus = (
            "needs_confirmation" if reason == "high_risk_incomplete" else "rejected"
        )
        return VoiceDecision(status, reason, clean, confidence)

    strong = bool(active_conversation or wake_matched)
    gate = candidate_gate
    if not isinstance(gate, dict):
        gate = transcript_filter.assess_stt_quality(
            clean,
            avg_logprob=avg_logprob,
            no_speech_prob=no_speech_prob,
            strong_signal=strong,
            wake_name=wake_name,
            language_hint=language_hint,
            trusted_voice=bool(owner_voice),
        )
    if gate.get("ok"):
        return VoiceDecision("accepted", "ok", clean, confidence)

    reason = str(gate.get("reason") or "quality_rejected")
    coherent = (
        transcript_filter.has_clear_intent(clean)
        or transcript_filter.has_coherent_mandarin_utterance(clean, wake_name=wake_name)
    )
    if strong and coherent and reason in _ACOUSTIC_REASONS:
        return VoiceDecision("accepted", "active_semantic_override", clean, confidence)
    if strong and coherent:
        return VoiceDecision("needs_confirmation", reason, clean, confidence)
    return VoiceDecision("rejected", reason, clean, confidence)


def decide_candidates(
    candidates: list[dict],
    *,
    fallback_text: str = "",
    context_entities: tuple[str, ...] = (),
    **decision_kwargs,
) -> VoiceDecision:
    """Rank provider output and issue the only accept/reject verdict.

    Providers and race code may score latency/acoustics, but they cannot discard
    non-empty text. Every available candidate reaches this function.
    """
    usable = [
        dict(item) for item in (candidates or [])
        if str((item or {}).get("text") or "").strip()
    ]
    ranked = candidate_ranker.rank_candidates(
        usable,
        context_entities=context_entities,
    ) if usable else None
    text = ranked.normalized_transcript if ranked is not None else str(fallback_text or "")
    provided_confidence = float(decision_kwargs.pop("confidence", 0.0) or 0.0)
    provided_language = str(decision_kwargs.pop("language_hint", "") or "")
    confidence = ranked.confidence if ranked is not None else provided_confidence
    language_hint = ranked.language if ranked is not None else provided_language
    return decide(
        text,
        confidence=confidence,
        language_hint=language_hint,
        **decision_kwargs,
    )
