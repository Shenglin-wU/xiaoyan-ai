"""Wake-word detection for the user's configured assistant name.

Transcript-level detection is wired and active (``TranscriptWakeWord``): it spots
the wake word in a speech transcript and strips it. Always-on low-power acoustic
wake spotting is still not wired (``DisabledWakeWord`` documents that honestly).
"""

from __future__ import annotations

from app.voice.wakeword.disabled import DisabledWakeWord
from app.voice.wakeword.transcript_detector import TranscriptWakeWord, detect, strip_wake_word


def default_detector() -> TranscriptWakeWord:
    """The active wake-word detector (transcript-level)."""
    return TranscriptWakeWord()


__all__ = ["TranscriptWakeWord", "DisabledWakeWord", "default_detector",
           "detect", "strip_wake_word"]
