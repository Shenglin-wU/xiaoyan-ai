"""Single registry for speech-to-text providers.

Providers only produce transcript candidates. They never accept or reject an
utterance; the sole final decision remains ``app.voice.acceptance.VoiceDecision``.
"""

from __future__ import annotations

from collections.abc import Iterable

from app.voice.stt.base import STTProvider

ALLOWED_LANGUAGES = frozenset({"zh-TW", "zh", "en"})


def normalize_language(language: str) -> str:
    value = str(language or "zh-TW").strip().lower()
    if value.startswith("zh-tw"):
        return "zh-TW"
    if value.startswith("zh"):
        return "zh"
    if value.startswith("en"):
        return "en"
    return "zh-TW"


def dedicated_provider() -> STTProvider:
    """The remote recognizer that races local Whisper.

    The website relay answered 502 to every utterance for a whole session, and the
    only other candidate was Azure (not configured), so every sentence fell back
    to local Whisper - the owner's 「辨識語音不是很準確」. The owner's own Gemini
    key now takes the relay's place whenever the relay is unavailable or tripped.
    """
    from app.voice.stt.relay_provider import SpeechRelaySTT
    from app.voice.stt.azure_provider import AzureSpeechSTT

    relay = SpeechRelaySTT()
    azure = AzureSpeechSTT()
    gemini = GeminiDedicatedSTT()
    if relay.available():
        # A relay failure used to leave only local Whisper for THAT utterance; the
        # owner's key answers the same utterance instead.
        return WithBackup(relay, gemini) if gemini.available() else relay
    if azure.available():
        return WithBackup(azure, gemini) if gemini.available() else azure
    if gemini.available():
        return gemini
    return azure


class WithBackup(STTProvider):
    """Try the primary recognizer; on any failure, the backup hears the same audio."""

    enabled = True

    def __init__(self, primary: STTProvider, backup: STTProvider):
        self.primary, self.backup = primary, backup
        self.name = getattr(primary, "name", "primary")

    def available(self) -> bool:
        return self.primary.available() or self.backup.available()

    def transcribe(self, audio, **kwargs) -> dict:
        first = self.primary.transcribe(audio, **kwargs)
        if first.get("ok") and (first.get("candidates") or first.get("text")):
            return first
        cancel = kwargs.get("cancel_event")
        if first.get("reason") == "cancelled" or (cancel is not None and cancel.is_set()):
            return first
        if kwargs.get("early"):
            # A head start that may be thrown away asks once: the sentence itself
            # goes to the backup if it has to.
            return first
        second = self.backup.transcribe(audio, **kwargs)
        second.setdefault("fallback_reason", str(first.get("reason") or "primary_failed"))
        return second


class GeminiDedicatedSTT(STTProvider):
    """Gemini transcription shaped like a dedicated provider (n-best candidates)."""

    name = "gemini_cloud_stt"
    enabled = True
    # Measured on the synthetic zh-TW set: CER 0.5 %, keyword recall 98 % - better
    # than local Whisper, but it reports no calibrated confidence of its own.
    CONFIDENCE = 0.85

    def available(self) -> bool:
        from app.voice.stt.gemini_provider import available

        try:
            return bool(available())
        except Exception:  # noqa: BLE001
            return False

    def transcribe(self, audio, *, language: str = "zh-TW", sample_rate: int = 16000,
                   cancel_event=None, early: bool = False, gemini_answer=None, **_ignored) -> dict:
        from app.voice.stt.gemini_provider import _DEFAULT as gemini

        if cancel_event is not None and cancel_event.is_set():
            return {"ok": False, "text": "", "reason": "cancelled", "candidates": []}
        if gemini_answer is not None:
            # An early request already has Gemini's answer for this sentence: only the
            # other ear is asked, and one answer made of the two (cloud_stt).
            res = gemini.transcribe(audio, sample_rate=sample_rate, gemini_answer=gemini_answer)
        else:
            res = (gemini.transcribe(audio, sample_rate=sample_rate, early=True) if early
                   else gemini.transcribe(audio, sample_rate=sample_rate))
        text = str(res.get("text") or "").strip()
        if not res.get("ok") or not text:
            return {**res, "candidates": [], "source": self.name}
        return {**res, "source": self.name, "candidates": [{
            "text": text, "language": str(res.get("language") or "zh-TW"),
            "confidence": self.CONFIDENCE}]}


def relay_provider() -> STTProvider:
    from app.voice.stt.relay_provider import SpeechRelaySTT

    return SpeechRelaySTT()


# KEEP: azure_provider.py is real and complete. This is the constructor for the
# bring-your-own-key STT path, waiting on the credentials UI, not on code.
def byok_provider() -> STTProvider:
    from app.voice.stt.azure_provider import AzureSpeechSTT

    return AzureSpeechSTT()


def cloud_provider() -> STTProvider:
    from app.voice.stt.gemini_provider import GeminiCloudSTT

    return GeminiCloudSTT()


def local_provider() -> STTProvider:
    from app.voice.stt.local_provider import LocalSTT

    return LocalSTT()


def providers() -> tuple[STTProvider, ...]:
    # Dedicated STT is first. Gemini audio understanding and local Whisper are
    # compatibility/offline fallbacks and never own the final VoiceDecision.
    return (dedicated_provider(), local_provider(), cloud_provider())


def available_providers(items: Iterable[STTProvider] | None = None) -> tuple[STTProvider, ...]:
    return tuple(provider for provider in (items or providers()) if provider.available())


def status() -> dict:
    entries = []
    for provider in providers():
        try:
            entries.append(provider.capabilities())
        except Exception as exc:  # noqa: BLE001 - status must remain available
            entries.append({"provider": provider.name, "available": False,
                            "reason": type(exc).__name__})
    from app.voice.stt import runtime_state
    from app.voice.stt.model_selection import warmup_status

    return {
        "providers": entries,
        "allowed_languages": sorted(ALLOWED_LANGUAGES),
        "decision_owner": "app.voice.acceptance.VoiceDecision",
        "runtime": runtime_state.status(),
        "local_model": warmup_status(),
    }
