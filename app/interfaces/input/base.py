"""Common input contract (§14).

Every input source (keyboard, future STT, mobile) converts its raw signal into
an InboundMessage. The Agent Core only ever sees InboundMessage, so swapping in
local/cloud STT later changes nothing upstream.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class InboundMessage:
    content: str
    modality: str = "text"           # text | voice
    language: str = "zh-TW"
    confidence: float = 1.0          # STT confidence; 1.0 for typed text
    source_device: str = "desktop"   # desktop | mobile
    timestamp: str = ""              # ISO-8601, stamped by the caller (not here)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "content": self.content, "modality": self.modality,
            "language": self.language, "confidence": self.confidence,
            "source_device": self.source_device, "timestamp": self.timestamp,
            "meta": self.meta,
        }


class InputAdapter:
    """Base input adapter. modality + enabled describe capability honestly."""

    modality = "base"
    enabled = False

    def capabilities(self) -> dict:
        return {"modality": self.modality, "enabled": self.enabled}

    def to_inbound(self, raw: Any, **kw) -> InboundMessage:
        raise NotImplementedError
