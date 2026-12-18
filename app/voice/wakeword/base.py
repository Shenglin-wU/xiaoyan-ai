"""Wake-word detector contract for the user's configured assistant name."""

from __future__ import annotations

from abc import ABC, abstractmethod


class WakeWordDetector(ABC):
    name = "wakeword"
    wake_words: tuple[str, ...] | list[str] = ()

    @abstractmethod
    def capabilities(self) -> dict:
        ...
