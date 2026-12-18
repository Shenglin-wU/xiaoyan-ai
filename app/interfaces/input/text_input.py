"""Text input adapter (active). Wraps a typed string into an InboundMessage."""

from __future__ import annotations

from typing import Any

from app.interfaces.input.base import InboundMessage, InputAdapter


class TextInput(InputAdapter):
    modality = "text"
    enabled = True

    def to_inbound(self, raw: Any, *, source_device: str = "desktop",
                   timestamp: str = "", language: str = "zh-TW") -> InboundMessage:
        return InboundMessage(
            content=str(raw or ""), modality="text", language=language,
            confidence=1.0, source_device=source_device, timestamp=timestamp,
        )
