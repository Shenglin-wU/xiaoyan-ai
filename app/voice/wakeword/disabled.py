"""Disabled wake-word detector — honest about having no background listening.

There is no always-on microphone capture. supported/available/enabled are all
False; the contract is reserved so 「小言」/「小言，幫我…」 can be wired later
without changing the Agent Core. We never pretend to be listening in the
background.
"""

from __future__ import annotations

from app.voice.wakeword.base import WakeWordDetector


class DisabledWakeWord(WakeWordDetector):
    name = "disabled_wakeword"

    def capabilities(self) -> dict:
        return {"provider": self.name, "supported": False, "available": False,
                "enabled": False, "wake_words": list(self.wake_words),
                "reason": "no background listening wired (staged)"}
